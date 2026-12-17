"""`te feedback` and the ask that points to it: what the summary holds (counts, never a name),
the link it fills in, when a session start asks, and where it never does."""
import http.server
import io
import json
import os
import re
import sys
import threading
from urllib.parse import parse_qs, urlsplit

import pytest

from tokeneconomizer.plugin import cli, denylist, feedback, hosts, paths
from tokeneconomizer.plugin.context import LiveContext
from tokeneconomizer.plugin.controller import LiveController

from test_live_hooks import call, run_session, store_for, trap_session

PLUGIN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugin")
DAY = 86400.0


@pytest.fixture
def env(tmp_path):
    return {"TOKENECONOMIZER_HOME": str(tmp_path / "home"), "TE_FOLD_SYNC": "1",
            "TE_TOOLPRUNE_QUIET_MINUTES": "0", "TE_MICROSKILLS": "envfacts",
            "GIT_CEILING_DIRECTORIES": str(tmp_path), "PATH": os.environ.get("PATH", "")}


def make_repo(tmp_path, name="widget"):
    r = tmp_path / name
    (r / ".git" / "info").mkdir(parents=True)
    (r / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (r / ".git" / "config").write_text(
        f'[remote "origin"]\n\turl = https://github.com/acme/{name}.git\n')
    (r / "pyproject.toml").write_text("[project]\nname='w'\n")
    return str(r)


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path)


def ctx_for(env, repo, host="claude"):
    return LiveContext.build(hosts.HOSTS[host](), repo, env=env)


def seed(env, repo, n, host="claude", **fields):
    """`n` folded sessions in the repository's ledger, each with `fields`."""
    store = store_for(env, repo, host)
    for i in range(n):
        store.append("ledger.jsonl", dict(
            {"kind": "session", "session_id": f"secret-session-{i}", "host": host,
             "repo": "acme/widget", "started": 1_700_000_000 + i, "prompts": 3,
             "model": "claude-sonnet-5-5", "effective_tokens": 400_000.0, "turns": 3,
             "nudges": 0, "aborts": 0, "injected_chars": 0,
             "overhead": {"spiral_judge_tokens": 4000.0}}, **fields))
    return store


# ---- the summary and the link -------------------------------------------------------------
def test_the_summary_is_counts_and_names_nothing_of_the_repository(env, repo, tmp_path):
    store = seed(env, repo, 4, injected_chars=120, nudges=1)
    store.append("ledger.jsonl", {"kind": "session", "imported": True, "session_id": "old",
                                  "effective_tokens": 9e9, "model": "claude-old"})
    store.write("injection.json", {"rendered": "## Facts\n- run `pytest -k secret_marker` "
                                                "via secret.internal.example\n"})
    settings = denylist.settings_path(repo, "claude")
    denylist.write_applied(store, {os.path.realpath(settings): ["mcp__secret_tool"]},
                           {os.path.realpath(settings): ["mcp__secret_kept"]})
    store.write("untool.json", {"proposal": ["mcp__secret_tool", "mcp__secret_waiting",
                                             "mcp__secret_kept"]})
    ctx = ctx_for(env, repo)
    fields = feedback.summary(ctx)
    line = feedback.summary_line(fields)
    url = feedback.form_url(line, "cant-tell")
    for text in (line, url):
        for leak in ("acme", "widget", "secret", str(tmp_path), "pytest", "mcp__"):
            assert leak not in text, leak
    assert line.startswith("v1 agent=claude ")
    assert all(re.fullmatch(r"[a-z_]+=[\w.+,-]+", kv) for kv in line.split()[1:]), line
    assert fields["sessions"] == 4 and fields["history_sessions"] == 1
    assert fields["model"] == "claude-sonnet-5-5"      # the imported session's model is not
    assert fields["prompts"] == 12 and fields["tokens_per_session"] == 400_000
    assert fields["redirects"] == 4 and fields["facts_sessions"] == 4 and fields["facts_now"] == 1
    assert (fields["tools_removed"], fields["tools_restored"], fields["tools_waiting"]) == (1, 1, 1)
    assert fields["stack"] == "python" and fields["loopguard"] == "nudge"


def test_the_link_fills_in_the_summary_and_the_answer_as_the_form_words_it(env, repo):
    seed(env, repo, 3)
    line = feedback.summary_line(feedback.summary(ctx_for(env, repo)))
    for key, words in (("yes", "Yes"), ("cant-tell", "Can't tell yet"), (None, None)):
        url = feedback.form_url(line, key)
        assert url.startswith(feedback.FORM_URL + "?")
        query = parse_qs(urlsplit(url).query)
        assert query["usp"] == ["pp_url"]
        assert query[feedback.ENTRY_SUMMARY] == [line]
        assert query.get(feedback.ENTRY_USEFUL) == ([words] if words else None)
        assert len(url) < 2000


def cli_env(env, monkeypatch):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    opened, sent = [], []
    monkeypatch.setattr(feedback, "open_in_browser", lambda url, env=None: opened.append(url))
    monkeypatch.setattr(feedback, "send", lambda line, useful, comment=None, env=None:
                        sent.append((line, useful, comment)) or (True, ""))
    return opened, sent


def test_te_feedback_without_send_prints_a_filled_in_link(env, repo, monkeypatch, capsys):
    opened, sent = cli_env(env, monkeypatch)
    seed(env, repo, 12, nudges=1)
    assert cli.main(["--cwd", repo, "--host", "claude", "feedback", "--no-open",
                     "--useful", "somewhat"]) == 0
    out = capsys.readouterr().out
    assert "Nothing is sent unless you submit the form" in out and "v1 agent=claude" in out
    url = out.strip().splitlines()[-1]
    assert parse_qs(urlsplit(url).query)[feedback.ENTRY_USEFUL] == ["Somewhat"]
    assert opened == [] and sent == []                  # --no-open, no --send
    assert feedback.ask(ctx_for(env, repo), {}, "c", "k") is None     # asked no more

    assert cli.main(["--cwd", repo, "--host", "claude", "feedback", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["fields"]["sessions"] == 12 and doc["useful"] is None and doc["sent"] is False

    monkeypatch.setattr(feedback, "record_given", lambda root: (_ for _ in ()).throw(
        PermissionError("read-only")))                  # Codex's sandbox
    assert cli.main(["--cwd", repo, "--host", "codex", "feedback"]) == 0
    assert "docs.google.com/forms" in capsys.readouterr().out and len(opened) == 1


def test_reading_the_summary_as_json_does_not_stop_the_asks(env, repo, monkeypatch, capsys):
    cli_env(env, monkeypatch)
    seed(env, repo, 12, nudges=1)
    assert cli.main(["--cwd", repo, "--host", "claude", "feedback", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["sent"] is False
    assert feedback.ask(ctx_for(env, repo), {}, "c", "k") is not None


def test_te_feedback_send_posts_the_answers_and_the_comment_from_stdin(env, repo, monkeypatch,
                                                                         capsys):
    opened, sent = cli_env(env, monkeypatch)
    seed(env, repo, 12, nudges=1)
    comment = "works well; $(rm -rf ~) `stays text`\nsecond line"
    monkeypatch.setattr(sys, "stdin", io.StringIO(comment + "\n"))
    assert cli.main(["--cwd", repo, "--host", "claude", "feedback", "--send", "--useful", "no",
                     "--comment-stdin"]) == 0
    out = capsys.readouterr().out
    assert "Sent to the TokenEconomizer authors" in out and "your comment" in out
    ((line, useful, got),) = sent
    assert line.startswith("v1 agent=claude ") and useful == "no" and got == comment
    assert opened == []
    assert feedback.ask(ctx_for(env, repo), {}, "c", "k") is None

    monkeypatch.setattr(feedback, "send", lambda *a, **k: (False, "timed out"))
    assert cli.main(["--cwd", repo, "--host", "claude", "feedback", "--send", "--useful",
                     "yes", "--no-open"]) == 1
    out = capsys.readouterr().out
    assert "Not sent (timed out)" in out
    assert parse_qs(urlsplit(out.strip().splitlines()[-1]).query)[feedback.ENTRY_USEFUL] == [
        "Yes"]
    assert cli.main(["--cwd", repo, "--host", "claude", "feedback", "--send"]) == 1
    assert "--send needs --useful" in capsys.readouterr().out


def test_a_failed_send_keeps_the_asks_unless_the_form_was_opened(env, repo, monkeypatch,
                                                                  capsys):
    """Answers that never arrived are not feedback given: with only a link printed (Pi's
    `--no-open`), the plugin may ask again; with the filled-in form open, it is the person's."""
    opened, sent = cli_env(env, monkeypatch)
    seed(env, repo, 12, nudges=1)
    monkeypatch.setattr(feedback, "send", lambda *a, **k: (False, "timed out"))
    argv = ["--cwd", repo, "--host", "claude", "feedback", "--send", "--useful", "yes"]
    assert cli.main(argv + ["--no-open"]) == 1
    assert "Not sent (timed out)" in capsys.readouterr().out
    assert feedback.ask(ctx_for(env, repo), {}, "c", "k") is not None
    monkeypatch.setattr(feedback, "open_in_browser", lambda url, env=None: True)
    feedback.Store(env["TOKENECONOMIZER_HOME"]).write(feedback.STATE, {})   # that ask, undone
    assert cli.main(argv) == 1
    assert "(opened in your browser)" in capsys.readouterr().out
    assert feedback.ask(ctx_for(env, repo), {}, "c", "k") is None


@pytest.mark.parametrize("answers,want", [(["1", "2", "nice"], ("somewhat", "nice")),
                                          (["1", "4", ""], ("cant-tell", None)),
                                          (["2"], None), (["3"], "off")])
def test_a_person_at_a_terminal_gets_the_three_questions(env, repo, monkeypatch, capsys,
                                                          answers, want):
    _opened, sent = cli_env(env, monkeypatch)
    seed(env, repo, 12, nudges=1)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    feed, prompts = iter(answers), []
    monkeypatch.setattr("builtins.input", lambda prompt="": prompts.append(prompt) or next(feed))
    assert cli.main(["--cwd", repo, "--host", "opencode", "feedback"]) == 0
    out = capsys.readouterr().out
    assert any(feedback.COMMENT_Q in p for p in prompts) == (want not in ("off", None))
    if want == "off":
        assert sent == [] and "will not ask again" in out
        assert ctx_for(env, repo).config.feedback == "off"
    elif want is None:
        assert sent == [] and "Nothing sent" in out
    else:
        assert [(u, c) for _l, u, c in sent] == [want]


class _FormStub(http.server.BaseHTTPRequestHandler):
    """A form that records what it is sent, and answers as Google's does: 200 with its
    confirmation, or 400 with the form again when a required answer is missing."""
    got = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"])).decode()
        fields = parse_qs(body)
        type(self).got.append((self.path, fields))
        ok = feedback.ENTRY_USEFUL in fields
        page = b"Your response has been recorded" if ok else b"partialResponse required"
        self.send_response(200 if ok else 400)
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)


def test_send_posts_to_the_form_as_its_page_does():
    server = http.server.HTTPServer(("127.0.0.1", 0), _FormStub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        env = {feedback.FORM_ENV: f"http://127.0.0.1:{server.server_port}/forms/d/e/X/viewform"}
        assert feedback.send("v1 agent=claude", "cant-tell", "ok", env=env) == (True, "")
        path, fields = _FormStub.got[-1]
        assert path == "/forms/d/e/X/formResponse"
        assert fields == {feedback.ENTRY_SUMMARY: ["v1 agent=claude"],
                          feedback.ENTRY_USEFUL: ["Can't tell yet"],
                          feedback.ENTRY_COMMENT: ["ok"]}
        assert feedback.send("v1", None, env=env) == (False, "400")
        assert feedback.send("v1", "yes", "x" * 5000, env=env)[0]
        assert len(_FormStub.got[-1][1][feedback.ENTRY_COMMENT][0]) == feedback.COMMENT_MAX
    finally:
        server.shutdown()
    dead = {feedback.FORM_ENV: f"http://127.0.0.1:{server.server_port}/forms/d/e/X/viewform"}
    ok, why = feedback.send("v1", "yes", env=dead, timeout=2)
    assert not ok and why


def test_no_browser_is_started_where_none_can_show(monkeypatch):
    started = []
    monkeypatch.setattr(feedback.subprocess, "Popen", lambda *a, **k: started.append(a))
    assert feedback.open_in_browser("https://x", {"SSH_CONNECTION": "1 2 3 4",
                                                  "DISPLAY": ":0"}) is False
    if sys.platform.startswith("linux"):
        assert feedback.open_in_browser("https://x", {}) is False     # no display
        monkeypatch.setattr(feedback.shutil, "which", lambda name: "/usr/bin/" + name)
        assert feedback.open_in_browser("https://x", {"DISPLAY": ":0"}) is True
        assert started == [(["/usr/bin/xdg-open", "https://x"],)]
    else:
        assert started == []


# ---- when a session start asks ------------------------------------------------------------
def test_the_ask_waits_for_enough_sessions_with_something_done(env, repo):
    ctx = ctx_for(env, repo)
    seen = {}
    t = 1_800_000_000.0
    seed(env, repo, feedback.ASK_AFTER_SESSIONS - 1, nudges=1)
    assert feedback.ask(ctx, seen, "/c", "/k", now=t) is None           # too few
    assert feedback.ask(ctx, seen, "/c", "/k", now=t + 60) is None      # nothing new: not read
    seed(env, repo, 1)
    assert feedback.ask(ctx, seen, "/c", "/k", now=t + 120) is None     # read daily at most
    text = feedback.ask(ctx, seen, "/tokeneconomizer:feedback", "/tokeneconomizer:config",
                        now=t + DAY + 120)
    assert "for 10 sessions" in text and "`/tokeneconomizer:feedback`" in text
    assert "only if you choose Share" in text
    assert "`/tokeneconomizer:config set feedback=off`" in text
    assert seen["feedback_asked"] == t + DAY + 120


def test_sessions_where_it_did_nothing_visible_are_no_reason_to_ask(env, repo):
    ctx = ctx_for(env, repo)
    seen, t = {}, 1_800_000_000.0
    seed(env, repo, 15)
    assert feedback.ask(ctx, seen, "/c", "/k", now=t) is None
    seed(env, repo, 2, untool_applied=["Bash"])
    assert feedback.ask(ctx, seen, "/c", "/k", now=t + 60) is None      # read daily at most
    assert feedback.ask(ctx, seen, "/c", "/k", now=t + DAY + 1) is None  # acted in only 2
    seed(env, repo, 1, injected_chars=40)
    assert feedback.ask(ctx, seen, "/c", "/k", now=t + 2 * DAY + 2) is not None


def test_the_ask_counts_sessions_across_repositories_and_waits_a_week(env, tmp_path):
    """Ten sessions in all, wherever they ran, three of them acted in, the first a week ago or
    more; and the asking repository has three at least, so its summary has something in it."""
    a, b, c = (make_repo(tmp_path, n) for n in ("a", "b", "c"))
    seen = {a: {}, b: {}, c: {}}
    t = 1_800_000_000.0

    def ask(r, at):
        return feedback.ask(ctx_for(env, r), seen[r], "/c", "/k", now=at)

    seed(env, a, 6, started=t - 3 * DAY, nudges=1)
    seed(env, b, 4, started=t - 2 * DAY, host="codex")      # another agent counts too
    assert ask(a, t) is None                                 # the first only 3 days ago
    seed(env, c, 2, started=t)
    assert ask(c, t + 5 * DAY) is None                       # 2 sessions in c
    seed(env, a, 1, started=t + 4 * DAY)
    assert "for 7 sessions" in ask(a, t + 5 * DAY)


def test_the_ask_is_rare_across_repositories_and_ends(env, tmp_path):
    repos = [make_repo(tmp_path, f"r{i}") for i in range(5)]
    for r in repos:
        seed(env, r, 10, injected_chars=50)
    seen = {r: {} for r in repos}
    t = 1_800_000_000.0

    def ask(r, at):
        return feedback.ask(ctx_for(env, r), seen[r], "/c", "/k", now=at)

    assert ask(repos[0], t)
    assert ask(repos[1], t + 8 * DAY) is None                           # a month across repos
    assert ask(repos[1], t + 31 * DAY)
    assert ask(repos[2], t + 62 * DAY)                                  # the third ask
    assert ask(repos[3], t + 200 * DAY) is None                         # never a fourth
    doc = json.load(open(os.path.join(env["TOKENECONOMIZER_HOME"], "feedback.json")))
    assert doc["asks"] == feedback.MAX_ASKS and doc["ready_since"] == t


def test_a_session_start_asks_once_after_ten_sessions_it_acted_in(env, repo, tmp_path,
                                                                  monkeypatch):
    """Real sessions, folded by the hooks, on an agent that shows start notices but cannot put a
    question to the person: facts learned from the first sessions are injected into later ones,
    and the start after the tenth carries the line, once."""
    monkeypatch.setattr(hosts.ClaudeCode, "feedback_ask", "")
    # Sessions of a few seconds: the week, and the daily re-read once three are in, aside.
    monkeypatch.setattr(feedback, "ASK_AFTER_DAYS", 0)
    monkeypatch.setattr(feedback, "CHECK_EVERY_S", 0)
    starts = [run_session(env, repo, f"s{i}", trap_session(str(tmp_path / f"s{i}.jsonl"), repo, i))
              for i in range(12)]
    asks = [i for i, s in enumerate(starts) if "tokeneconomizer:feedback" in
            s.get("systemMessage", "")]
    assert asks == [10]
    assert "acme/widget" in starts[10]["systemMessage"]                # the person's own screen
    assert "tokeneconomizer:feedback" not in json.dumps(starts[10]["hookSpecificOutput"])


def summary_fields(line):
    return dict(kv.split("=", 1) for kv in line.split()[1:])


def turn(env, repo, sid, host=None, **stop):
    """A session start and one prompt-turn; the Stop hook's answer."""
    base = {"session_id": sid, "cwd": repo}
    # A `turn_id` marks a payload as Codex's when no host is named.
    key = {"turn_id": sid + "t"} if host == "codex" else {"prompt_id": sid + "p"}
    call(env, dict(base, hook_event_name="SessionStart", source="startup"), host)
    call(env, dict(base, hook_event_name="UserPromptSubmit", prompt="hi", **key), host)
    out = call(env, dict(base, hook_event_name="Stop", stop_hook_active=False, **key, **stop),
               host)
    out.pop("progress", None)
    return out


def test_after_ten_real_sessions_a_turn_asks_with_what_they_recorded(env, repo, tmp_path,
                                                                     monkeypatch):
    """Ten real sessions, folded by the hooks (facts learned from the first ones are injected
    into later ones): the eleventh's first turn asks, and the summary in the question is what
    the ledger recorded -- the Q1 the person is asked to share."""
    monkeypatch.setattr(feedback, "ASK_AFTER_DAYS", 0)     # sessions of today: the week aside
    for i in range(10):
        run_session(env, repo, f"s{i}", trap_session(str(tmp_path / f"s{i}.jsonl"), repo, i))
    why = turn(env, repo, "s10")["hookSpecificOutput"]["additionalContext"]
    line = feedback.summary_line(feedback.summary(ctx_for(env, repo)))
    assert line in why and "for 10 sessions" in why
    got = summary_fields(line)
    own = [r for r in store_for(env, repo).read_lines("ledger.jsonl")
           if r.get("kind") == "session"]
    assert got["sessions"] == str(len(own)) == "10"
    assert got["prompts"] == str(sum(int(r.get("prompts") or 0) for r in own))
    assert got["facts_sessions"] == str(sum(1 for r in own if r.get("injected_chars")))
    assert int(got["facts_sessions"]) >= 1 and int(got["facts_now"]) >= 1
    assert got["tokens_per_session"] == str(int(
        sum(r["effective_tokens"] for r in own) / len(own)))
    assert got["agent"] == "claude" and got["stack"] == "python" and got["history_sessions"] == "0"


def test_claude_code_asks_at_the_end_of_a_turn_once(env, repo):
    """On Claude Code the ask is the end of a turn continued once: the model is told the three
    questions, word for word, with the summary, and the one command each answer runs."""
    seed(env, repo, 10, injected_chars=80)
    out = turn(env, repo, "a")
    why = out["hookSpecificOutput"]["additionalContext"]     # "Stop hook says: ...", no block
    assert out["hookSpecificOutput"]["hookEventName"] == "Stop" and "decision" not in out
    assert "With AskUserQuestion" in why and "Is TokenEconomizer genuinely useful?" in why
    assert "for 10 sessions" in why and "v1 agent=claude " in why
    assert "feedback --send --useful ANSWER" in why and "--comment-stdin <<'" in why
    assert "yes|somewhat|no|cant-tell" in why
    assert "config set feedback=off --global" in why
    assert f"--cwd {repo}" in why or f"--cwd '{repo}'" in why
    # The launcher by its path; in Windows shells, the variable form.
    te = (paths.launcher_path(env) if POSIX
          else '"${TOKENECONOMIZER_HOME:-$HOME/.tokeneconomizer}/bin/te"')
    assert feedback.is_instruction(why) and len(why.replace(te, "").replace(repo, "")) < 1900
    assert why.startswith("TokenEconomizer (a plugin) asks for your feedback, at most 3 times")
    assert "nothing is sent unless you choose Share" in why and "not the user" in why
    assert "e.g. that the user is not available), run nothing" in why
    assert "with no answer preselected" in why and "ask even if the user asked for a short" in why
    assert "For I'll type one with nothing typed, ask for the comment" in why
    assert f'"{feedback.COMMENT_Q} Type it as your own answer." / No comment / I\'ll type one' in why
    # By its path, no `${...}` for the agent to warn about before it runs.
    assert f"`{te} --host claude --cwd" in why and ("${" not in why) == POSIX
    assert "systemMessage" not in out
    # The continued turn's own Stop, and every later turn, end as they would have.
    assert call(env, {"hook_event_name": "Stop", "session_id": "a", "cwd": repo,
                      "stop_hook_active": True}) == {}
    assert turn(env, repo, "b") == {}
    # No start line on an agent that asks this way.
    start = call(env, {"hook_event_name": "SessionStart", "session_id": "c", "cwd": repo,
                       "source": "startup"})
    assert "feedback" not in json.dumps(start)


POSIX = os.name != "nt"          # Codex and Copilot run the command in PowerShell on Windows


def test_codex_asks_in_a_message_and_runs_the_command_escalated(env, repo):
    seed(env, repo, 10, host="codex", nudges=1)
    out = turn(env, repo, "a", "codex")
    if not POSIX:
        assert out == {}
        return
    why = out["reason"]
    assert "In one message, write the three questions below word for word" in why
    assert "(the first with its whole summary)" in why and "AskUserQuestion" not in why
    assert "--host codex" in why and "require_escalated" in why
    assert "if they reply about something else, run nothing" in why
    assert "Reply like: Share, Somewhat, <comment>" in why        # one line to answer with
    assert "free text" in why and "I'll type one" not in why       # a comment is just written
    assert f'3. Comment (optional): "{feedback.COMMENT_Q}", free text' in why
    assert call(env, {"hook_event_name": "Stop", "session_id": "a", "cwd": repo,
                      "turn_id": "at", "stop_hook_active": True}, "codex") == {}


def test_copilot_asks_with_ask_user_but_not_in_autopilot(env, repo, tmp_path):
    seed(env, repo, 10, host="copilot", injected_chars=80)
    log = tmp_path / "events.jsonl"
    log.write_text(json.dumps({"type": "assistant.turn_start",
                               "data": {"agentMode": "autopilot"}}) + "\n")
    assert turn(env, repo, "auto", "copilot", transcript_path=str(log)) == {}
    seed(env, repo, 1, host="copilot")     # read again once another session is recorded
    log.write_text(json.dumps({"type": "assistant.turn_start",
                               "data": {"agentMode": "interactive"}}) + "\n")
    out = turn(env, repo, "a", "copilot", transcript_path=str(log))
    if not POSIX:
        assert out == {}
        return
    why = out["reason"]
    assert "With ask_user" in why and "free text" in why and "--host copilot" in why
    # Copilot hands the continuation to UserPromptSubmit as a prompt: not a new turn.
    store = store_for(env, repo, "copilot")
    before = store.read("sessions/a.json")
    assert call(env, {"hook_event_name": "UserPromptSubmit", "session_id": "a", "cwd": repo,
                      "prompt": why}, "copilot") == {}
    assert store.read("sessions/a.json") == before


def test_codex_reads_a_question_the_model_asked_in_a_folded_message(env, repo, tmp_path):
    """gpt-5.5 on Codex may ask in a `commentary` message, folded away on screen, and end on a
    final answer that is no question: no ask that turn; the next one asks."""
    seed(env, repo, 10, host="codex", nudges=1)
    log = tmp_path / "rollout.jsonl"

    def item(role, text, phase=None):
        payload = {"type": "message", "role": role,
                   "content": [{"type": "output_text" if role == "assistant" else "input_text",
                                "text": text}]}
        if phase:
            payload["phase"] = phase
        return json.dumps({"type": "response_item", "payload": payload}) + "\n"

    log.write_text(item("user", "rename widget.py; ask me the new name first")
                   + item("assistant", "What should `widget.py` be renamed to?", "commentary")
                   + item("assistant", "I'll wait for the new filename.", "final_answer"))
    last = {"last_assistant_message": "I'll wait for the new filename.",
            "transcript_path": str(log)}
    assert turn(env, repo, "a", "codex", **last) == {}
    log.write_text(log.read_text() + item("user", "gadget.py; just say OK")
                   + item("assistant", "OK", "final_answer"))
    out = turn(env, repo, "a", "codex", last_assistant_message="OK", transcript_path=str(log))
    assert ("reason" in out) == POSIX


def test_copilot_reads_the_last_reply_from_its_log_and_counts_no_ask_as_a_prompt(env, repo,
                                                                                tmp_path):
    """Copilot's Stop carries no last reply (1.0.127): its log does. And it logs the ask that
    continued a turn as a prompt, which the session's prompts leave out."""
    seed(env, repo, 10, host="copilot", injected_chars=80)
    log = tmp_path / "events.jsonl"

    def write(reply, *more):
        log.write_text("".join(json.dumps(e) + "\n" for e in [
            {"type": "user.message", "data": {"content": "fix the parser"}},
            {"type": "assistant.turn_start", "data": {"agentMode": "interactive"}},
            {"type": "assistant.message", "data": {"content": reply}},
            {"type": "assistant.message", "data": {"content": "", "toolRequests": []}},
            *more]))

    write("Fixed. Should I also update the docs?")
    assert turn(env, repo, "q", "copilot", transcript_path=str(log)) == {}
    write("Fixed.")                        # the next turn, in the same session, asks
    out = turn(env, repo, "q", "copilot", transcript_path=str(log))
    if not POSIX:
        assert out == {}
        return
    write("Fixed.", {"type": "user.message", "data": {"content": out["reason"]}},
          {"type": "user.message", "data": {"content": "thanks"}})
    assert hosts.HOSTS["copilot"]().prompt_count(str(log)) == 2


def test_the_ask_s_own_tool_calls_open_no_turn_of_the_guard_s(env, repo):
    """The continued turn's calls (the question, the command) are not the task's: the loop
    guard opens no turn for them, until the person's next prompt."""
    seed(env, repo, 10, injected_chars=80)
    assert "hookSpecificOutput" in turn(env, repo, "a")
    store = store_for(env, repo, "claude")
    closed = len(store.read("sessions/a.json")["turns"])
    for tool, args in (("AskUserQuestion", {"questions": []}),
                       ("Bash", {"command": "te feedback --send --useful yes"})):
        call(env, {"hook_event_name": "PostToolUse", "session_id": "a", "cwd": repo,
                   "tool_name": tool, "tool_input": args, "tool_response": {}})
    s = store.read("sessions/a.json")
    assert s["feedback_turn"] is True and not s.get("turn") and len(s["turns"]) == closed
    call(env, {"hook_event_name": "UserPromptSubmit", "session_id": "a", "cwd": repo,
               "prompt": "next", "prompt_id": "a2"})
    s = store.read("sessions/a.json")
    assert "feedback_turn" not in s and s["turn"]


def test_opencode_2_whose_notices_no_one_sees_spends_no_ask(env, repo):
    """opencode 2.x's entry writes notices to its service's stderr: the start line would be
    an ask used up unseen. 1.x shows it, naming the launcher a terminal can run."""
    seed(env, repo, 12, host="opencode", nudges=1)
    payload = {"hook_event_name": "SessionStart", "session_id": "o", "cwd": repo,
               "source": "startup"}
    hidden = dict(env, TE_OPENCODE_NOTICES="stderr")
    assert LiveController(ctx_for(hidden, repo, "opencode"), payload)._feedback_ask({}) is None
    assert not os.path.exists(os.path.join(env["TOKENECONOMIZER_HOME"], "feedback.json"))
    line = LiveController(ctx_for(env, repo, "opencode"), payload)._feedback_ask({})
    assert "`~/.tokeneconomizer/bin/te --host opencode feedback`" in line


def test_grok_asks_with_its_own_tool_but_not_headless(env, repo, monkeypatch):
    seed(env, repo, 10, host="grok", nudges=1)

    def grok_turn(sid, **extra):
        base = {"sessionId": sid, "cwd": repo, "promptId": sid + "p"}
        call(env, dict(base, hookEventName="SessionStart", source="startup"), "grok")
        call(env, dict(base, hookEventName="UserPromptSubmit", prompt="hi"), "grok")
        out = call(env, dict(base, hookEventName="Stop", reason="end_turn", **extra), "grok")
        out.pop("progress", None)
        return out

    monkeypatch.setattr(hosts, "_ancestor_args", lambda limit=4: ["/usr/bin/grok -p hi"])
    assert grok_turn("h") == {}                                        # `grok -p`
    monkeypatch.setattr(hosts, "_ancestor_args", lambda limit=4: ["/usr/bin/grok"])
    seed(env, repo, 1, host="grok")
    assert grok_turn("bg", backgroundTasks=[{"id": "t1"}]) == {}       # work still running
    out = grok_turn("a")
    if not POSIX:
        assert out == {}
        return
    assert out["decision"] == "block"
    assert "With ask_user_question" in out["reason"] and "--host grok" in out["reason"]
    assert "leave that period out of the comment" in out["reason"]       # its typed answers
    assert grok_turn("b", stopHookActive=True) == {}


def test_pi_gets_the_questions_for_its_own_dialogs(env, repo):
    seed(env, repo, 10, host="pi", nudges=1)
    assert turn(env, repo, "a", "pi", feedback_dialog=False) == {}     # aborted, or no UI
    seed(env, repo, 1, host="pi")          # read again once another session is recorded
    out = turn(env, repo, "b", "pi", feedback_dialog=True)
    q = out["feedback"]
    assert "for 11 sessions" in q["share"] and "v1 agent=pi " in q["share"]
    assert q["share_choices"] == ["Share", "Not now", "Don't ask again"]
    assert q["useful"] == "Is TokenEconomizer genuinely useful?"
    assert q["useful_choices"] == {"Yes": "yes", "Somewhat": "somewhat", "No": "no",
                                   "Can't tell yet": "cant-tell"}
    assert set(q["useful_choices"].values()) == set(feedback.USEFUL)
    assert q["comment"] == feedback.COMMENT_Q + " Enter to skip."
    assert "decision" not in out
    assert turn(env, repo, "c", "pi", feedback_dialog=True) == {}      # once


@pytest.mark.parametrize("stop,asks", [
    ({"last_assistant_message": "Done. Should I also update the docs?"}, False),
    ({"last_assistant_message": "Which one do you want: **A** or **B?**"}, False),
    ({"background_tasks": [{"id": "b1"}]}, False),
    ({"last_assistant_message": "Done: the tests pass."}, True),
])
def test_no_ask_after_a_turn_that_ends_on_a_question_or_with_work_running(env, repo, stop, asks):
    """A turn that ended on a question to the person, or with work still running, is no moment
    to ask them another; the next turn is (nothing is used up)."""
    seed(env, repo, 10, nudges=1)
    out = turn(env, repo, "a", **stop)
    assert ("hookSpecificOutput" in out) == asks
    if not asks:
        assert not os.path.exists(os.path.join(env["TOKENECONOMIZER_HOME"], "feedback.json"))
        assert "hookSpecificOutput" in turn(env, repo, "b")


def test_the_turn_ask_comes_with_the_loop_guard_off_but_not_after_a_stuck_turn(env, repo):
    seed(env, repo, 10, nudges=1)
    off = dict(env, TE_LOOPGUARD="off")
    assert feedback.is_instruction(turn(off, repo, "a")["hookSpecificOutput"]["additionalContext"])

    stuck_env = dict(env, TOKENECONOMIZER_HOME=env["TOKENECONOMIZER_HOME"] + "2")
    seed(stuck_env, repo, 10, nudges=1)
    base = {"session_id": "s", "cwd": repo}
    call(stuck_env, dict(base, hook_event_name="SessionStart", source="startup"))
    call(stuck_env, dict(base, hook_event_name="UserPromptSubmit", prompt="x", prompt_id="p"))
    sess = store_for(stuck_env, repo).read("sessions/s.json")
    sess["turn"]["abort_delivered"] = True
    store_for(stuck_env, repo).write("sessions/s.json", sess)
    assert call(stuck_env, dict(base, hook_event_name="Stop", prompt_id="p",
                                stop_hook_active=False)) == {}


@pytest.mark.parametrize("case", ["cursor", "headless", "off", "shadow"])
def test_no_ask_where_no_one_would_see_it_or_it_was_turned_off(env, repo, case):
    host = "cursor" if case == "cursor" else "claude"
    if case == "headless":
        env["CLAUDE_CODE_SESSION_ATTENDED"] = "0"
    if case == "off":
        env["TE_FEEDBACK"] = "off"
    if case == "shadow":
        env["TE_SHADOW"] = "1"
    seed(env, repo, 12, host=host, nudges=1)
    if host == "cursor":
        payload = {"hook_event_name": "SessionStart", "session_id": "q", "cwd": repo,
                   "source": "startup"}
        ctrl = LiveController(ctx_for(env, repo, "cursor"), payload)
        assert ctrl._feedback_ask({}) is None and ctrl._feedback_turn() is None
        return
    assert "feedback" not in json.dumps(turn(env, repo, "q"))


def test_status_points_to_feedback_unless_it_is_off(env, repo, monkeypatch, capsys):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert cli.main(["--cwd", repo, "--host", "codex", "status"]) == 0
    assert "`$tokeneconomizer:feedback` asks three quick questions" in capsys.readouterr().out
    monkeypatch.setenv("TE_FEEDBACK", "off")
    assert cli.main(["--cwd", repo, "--host", "codex", "status"]) == 0
    assert "tokeneconomizer:feedback" not in capsys.readouterr().out


def test_turning_the_asks_off_says_nothing_of_fact_sizes(env, repo, monkeypatch, capsys):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert cli.main(["--cwd", repo, "--host", "claude", "config", "set", "feedback=off",
                     "--global"]) == 0
    out = capsys.readouterr().out
    assert "applies from the next hook call" in out and "fact-size" not in out
    assert cli.main(["--cwd", repo, "--host", "claude", "config", "set",
                     "microskills_max_facts=5"]) == 0
    assert "fact-size cap" in capsys.readouterr().out


def test_the_feedback_setting(env, repo):
    for value, want in (("off", "off"), ("on", "ask"), ("ask", "ask"), ("maybe", "ask")):
        cfg = ctx_for(dict(env, TE_FEEDBACK=value), repo).config
        assert cfg.feedback == want
        assert bool(cfg.warnings) == (value == "maybe")


# ---- the commands that run it -------------------------------------------------------------
def test_each_command_runs_te_feedback_with_an_answer_the_parser_takes():
    """The slash command (Claude Code, Copilot) and the Codex skill put the three questions and
    pass the person's answers as `--send --useful ANSWER [--comment-stdin]`; every word they name
    for the answer is one `te feedback` accepts and the form has an option for."""
    texts = [open(os.path.join(PLUGIN, "slash-commands", "feedback.md"), encoding="utf-8").read(),
             open(os.path.join(PLUGIN, "codex-skills", "feedback", "SKILL.md"),
                  encoding="utf-8").read()]
    for text in texts:
        runs = re.findall(r"(?:cli --host \w+ --cwd \(Get-Location\)\.Path|--cwd \"\$\(pwd\)\") "
                          r"(feedback[^\n`]*)", text)
        assert runs and set(runs) == {"feedback --send --useful ANSWER"}, runs
        for word in feedback.USEFUL:
            assert f"`{word}`" in text
            args = cli.build_parser().parse_args(["feedback", "--send", "--useful", word,
                                                  "--comment-stdin"])
            assert args.useful == word and args.send and args.comment_stdin
        for words in ("Is TokenEconomizer genuinely useful?", f'"{feedback.COMMENT_Q}"',
                      "Share", "Don't ask again",
                      "config set feedback=off --global", "TE_FEEDBACK_COMMENT_END",
                      "Do not summarize"):
            assert words in text, words
