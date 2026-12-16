"""`te feedback` and the ask that points to it: what the summary holds (counts, never a name),
the link it fills in, when a session start asks, and where it never does."""
import json
import os
import re
import sys
from urllib.parse import parse_qs, urlsplit

import pytest

from tokeneconomizer.plugin import cli, denylist, feedback, hosts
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


def test_te_feedback_prints_the_summary_and_link_and_stops_the_asks(env, repo, monkeypatch,
                                                                     capsys):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    opened = []
    monkeypatch.setattr(feedback, "open_in_browser", lambda url, env=None: opened.append(url))
    seed(env, repo, 12, nudges=1)
    assert cli.main(["--cwd", repo, "--host", "claude", "feedback", "--no-open",
                     "--useful", "somewhat"]) == 0
    out = capsys.readouterr().out
    assert "nothing is sent unless you submit" in " ".join(out.split())
    assert "v1 agent=claude" in out
    url = out.strip().splitlines()[-1]
    assert parse_qs(urlsplit(url).query)[feedback.ENTRY_USEFUL] == ["Somewhat"]
    assert opened == []                                 # --no-open
    assert feedback.ask(ctx_for(env, repo), {}, "c", "k") is None     # asked no more

    assert cli.main(["--cwd", repo, "--host", "claude", "feedback", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["fields"]["sessions"] == 12 and doc["useful"] is None and opened == []

    monkeypatch.setattr(feedback, "record_given", lambda root: (_ for _ in ()).throw(
        PermissionError("read-only")))                  # Codex's sandbox
    assert cli.main(["--cwd", repo, "--host", "codex", "feedback"]) == 0
    assert "docs.google.com/forms" in capsys.readouterr().out and len(opened) == 1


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
    text = feedback.ask(ctx, seen, "/tokeneconomizer:feedback", "/tokeneconomizer:config",
                        now=t + 120)
    assert "for 10 sessions" in text and "`/tokeneconomizer:feedback`" in text
    assert "nothing is sent unless you submit it" in text
    assert "`/tokeneconomizer:config set feedback=off`" in text
    assert seen["feedback_asked"] == t + 120


def test_sessions_where_it_did_nothing_visible_are_no_reason_to_ask(env, repo):
    ctx = ctx_for(env, repo)
    seen, t = {}, 1_800_000_000.0
    seed(env, repo, 15)
    assert feedback.ask(ctx, seen, "/c", "/k", now=t) is None
    seed(env, repo, 1, untool_applied=["Bash"])
    assert feedback.ask(ctx, seen, "/c", "/k", now=t + 60) is None      # read daily at most
    assert feedback.ask(ctx, seen, "/c", "/k", now=t + DAY + 1) is not None


def test_the_ask_is_rare_across_repositories_and_ends(env, tmp_path):
    repos = [make_repo(tmp_path, f"r{i}") for i in range(5)]
    for r in repos:
        seed(env, r, 10, injected_chars=50)
    seen = {r: {} for r in repos}
    t = 1_800_000_000.0

    def ask(r, at):
        return feedback.ask(ctx_for(env, r), seen[r], "/c", "/k", now=at)

    assert ask(repos[0], t)
    assert ask(repos[1], t + DAY) is None                               # a week across repos
    assert ask(repos[1], t + 8 * DAY)
    assert ask(repos[0], t + 16 * DAY) is None                          # a month per repository
    assert ask(repos[2], t + 16 * DAY)                                  # the third ask
    assert ask(repos[3], t + 40 * DAY) is None                          # never a fourth
    doc = json.load(open(os.path.join(env["TOKENECONOMIZER_HOME"], "feedback.json")))
    assert doc["asks"] == feedback.MAX_ASKS


def test_a_session_start_asks_once_after_ten_sessions_it_acted_in(env, repo, tmp_path):
    """Real sessions, folded by the hooks: facts learned from the first ones are injected into
    later ones, and the start after the tenth carries the ask, once."""
    starts = [run_session(env, repo, f"s{i}", trap_session(str(tmp_path / f"s{i}.jsonl"), repo, i))
              for i in range(12)]
    asks = [i for i, s in enumerate(starts) if "tokeneconomizer:feedback" in
            s.get("systemMessage", "")]
    assert asks == [10]
    assert "acme/widget" in starts[10]["systemMessage"]                # the person's own screen
    assert "tokeneconomizer:feedback" not in json.dumps(starts[10]["hookSpecificOutput"])


@pytest.mark.parametrize("case", ["cursor", "headless", "off", "shadow", "resume"])
def test_no_ask_where_no_one_would_see_it_or_it_was_turned_off(env, repo, case):
    host = "cursor" if case == "cursor" else "claude"
    if case == "headless":
        env["CLAUDE_CODE_SESSION_ATTENDED"] = "0"
    if case == "off":
        env["TE_FEEDBACK"] = "off"
    if case == "shadow":
        env["TE_SHADOW"] = "1"
    seed(env, repo, 12, host=host, nudges=1)
    payload = {"hook_event_name": "SessionStart", "session_id": "q", "cwd": repo,
               "source": "resume" if case == "resume" else "startup"}
    if host == "cursor":
        ctrl = LiveController(ctx_for(env, repo, "cursor"), payload)
        assert ctrl._feedback_ask({}) is None
        return
    out = call(env, payload)
    assert "feedback" not in json.dumps(out)


def test_status_points_to_feedback_unless_it_is_off(env, repo, monkeypatch, capsys):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert cli.main(["--cwd", repo, "--host", "codex", "status"]) == 0
    assert "`$tokeneconomizer:feedback` opens a short pre-filled form" in capsys.readouterr().out
    monkeypatch.setenv("TE_FEEDBACK", "off")
    assert cli.main(["--cwd", repo, "--host", "codex", "status"]) == 0
    assert "tokeneconomizer:feedback" not in capsys.readouterr().out


def test_the_feedback_setting(env, repo):
    for value, want in (("off", "off"), ("on", "ask"), ("ask", "ask"), ("maybe", "ask")):
        cfg = ctx_for(dict(env, TE_FEEDBACK=value), repo).config
        assert cfg.feedback == want
        assert bool(cfg.warnings) == (value == "maybe")


# ---- the commands that run it -------------------------------------------------------------
def test_each_command_runs_te_feedback_with_an_answer_the_parser_takes():
    """The slash command (Claude Code, Copilot) and the Codex skill pass the person's answer
    as `--useful ANSWER`; every word they name for it is one `te feedback` accepts and the form
    has an option for."""
    texts = [open(os.path.join(PLUGIN, "slash-commands", "feedback.md"), encoding="utf-8").read(),
             open(os.path.join(PLUGIN, "codex-skills", "feedback", "SKILL.md"),
                  encoding="utf-8").read()]
    for text in texts:
        runs = re.findall(r"(?:cli --host \w+ --cwd \(Get-Location\)\.Path|--cwd \"\$\(pwd\)\") "
                          r"(feedback[^\n`]*)", text)
        assert runs and set(runs) == {"feedback --useful ANSWER"}, runs
        for word in feedback.USEFUL:
            assert f"`{word}`" in text
            args = cli.build_parser().parse_args(["feedback", "--useful", word])
            assert args.useful == word
        assert "Is TokenEconomizer genuinely useful?" in text
        assert "Do not summarize" in text
