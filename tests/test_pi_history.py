"""Importing a repository's earlier sessions from Pi's logs, and from omp's (#166).

Both keep a session as `<agent folder>/sessions/<folder>/<timestamp>_<session id>.jsonl`, a tree
of entries. omp (oh-my-pi, a Pi fork that loads the Pi extension) writes a `title` line ahead of
the `session` header, further entry types between the messages, and a sub-agent's log in a folder
named after its parent's log.
"""
import json
import os
import time
from datetime import datetime, timezone

import pytest

from tokeneconomizer import trace
from tokeneconomizer.plugin import cli, history, hosts
from tokeneconomizer.plugin.context import LiveContext

PI, OMP = (".pi", "agent"), (".omp", "agent")


@pytest.fixture
def home(tmp_path):
    d = tmp_path / "person"
    d.mkdir()
    return d


@pytest.fixture
def env(tmp_path, home):
    return {"TOKENECONOMIZER_HOME": str(tmp_path / "te"), "TE_FOLD_SYNC": "1",
            "TE_MICROSKILLS": "envfacts", "HOME": str(home), "USERPROFILE": str(home),
            "GIT_CEILING_DIRECTORIES": str(tmp_path), "PATH": os.environ.get("PATH", "")}


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    (r / ".git").mkdir(parents=True)
    (r / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (r / ".git" / "config").write_text(
        '[remote "origin"]\n\turl = https://github.com/acme/widget.git\n')
    return str(r)


def trap(i=0):
    """A prompt that meets the missing `pytest` and works around it."""
    return (f"fix bug {i}", [
        ("edit", {"path": f"pkg/mod{i}.py", "oldText": "a", "newText": "b"}, "ok", False),
        ("bash", {"command": "pytest -q tests/test_a.py"},
         "bash: pytest: command not found\n\nCommand exited with code 127", True),
        ("bash", {"command": "python -m pytest -q tests/test_a.py"}, "1 passed in 0.1s", False)])


def pi_log(home, cwd, sid, prompts, age_s=3600, agent=PI, name=None, aborted=()):
    """A finished session's log, last written `age_s` ago; the person aborts the prompts at the
    indices `aborted` names. Under `OMP` it is written as omp writes one."""
    end = time.time() - age_s
    stamp = datetime.fromtimestamp(end - 300, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    d = home.joinpath(*agent, "sessions", "--w--")
    d.mkdir(parents=True, exist_ok=True)
    lines = [{"type": "session", "version": 3, "id": sid, "timestamp": stamp, "cwd": cwd}]
    if agent is OMP:
        lines.insert(0, {"type": "title", "v": 1, "title": "Fix widget", "source": "auto"})
    parent = None

    def add(entry):
        nonlocal parent
        entry = dict(entry, id=f"e{len(lines)}", parentId=parent, timestamp=stamp)
        parent = entry["id"]
        lines.append(entry)

    def say(message):
        add({"type": "message", "message": message})
    usage = {"input": 10, "output": 5, "cacheRead": 100, "cacheWrite": 20}
    for k, (text, calls) in enumerate(prompts):
        if agent is OMP:
            add({"type": "model_change", "model": "some/model"})
            add({"type": "custom_message", "customType": "x", "content": "not a prompt"})
        say({"role": "user", "content": [{"type": "text", "text": text}]})
        for n, (tool, args, result, is_error) in enumerate(calls):
            say({"role": "assistant", "model": "claude-opus-5-5", "usage": usage,
                 "stopReason": "toolUse", "content": [
                     {"type": "toolCall", "id": f"c{k}-{n}", "name": tool, "arguments": args}]})
            say({"role": "toolResult", "toolCallId": f"c{k}-{n}", "toolName": tool,
                 "content": [{"type": "text", "text": result}], "isError": is_error})
        say({"role": "assistant", "model": "claude-opus-5-5", "usage": usage,
             "stopReason": "aborted" if k in aborted else "stop",
             "content": [{"type": "text", "text": "Done."}]})
    path = d / (name or f"{stamp.replace(':', '-').replace('.', '-')}_{sid}.jsonl")
    path.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    os.utime(path, (end, end))
    return str(path)


def ctx_for(env, repo):
    return LiveContext.build(hosts.Pi(), repo, env)


def test_pi_and_omp_sessions_are_listed_by_their_id_and_sub_agents_are_not(home, tmp_path):
    a = pi_log(home, "/w", "0199-aa", [("hi", [])])
    b = pi_log(home, "/w", "my_own_id", [("hi", [])], agent=OMP)
    pi_log(home, "/w", "0199-aa", [("a copy", [])], agent=OMP)
    sub = b[:-len(".jsonl")]
    os.makedirs(sub)
    with open(os.path.join(sub, "Explore.jsonl"), "w") as fh:
        fh.write("{}\n")
    env = {"HOME": str(home), "USERPROFILE": str(home)}
    assert {x["session_id"]: x["path"] for x in hosts.Pi().history(env)} == {
        "0199-aa": a, "my_own_id": b}
    # An agent folder moved by `PI_CODING_AGENT_DIR`, or named in `history_dirs`.
    other = pi_log(tmp_path, "/w", "elsewhere", [("hi", [])], agent=("agent2",))
    moved = dict(env, PI_CODING_AGENT_DIR=str(tmp_path / "agent2"))
    assert {x["session_id"] for x in hosts.Pi().history(moved)} == {
        "elsewhere", "0199-aa", "my_own_id"}
    assert other in {x["path"] for x in hosts.Pi().history(env, [str(tmp_path / "agent2")])}


def test_a_log_opened_by_its_path_is_named_by_its_header(home):
    path = pi_log(home, "/w", "0199-aa", [("hi", [])], agent=OMP, name="current.jsonl")
    assert trace.pi_log_session_id(path) == "0199-aa"
    assert trace.pi_log_session_id(str(home / "gone.jsonl")) is None


def test_the_header_is_found_behind_omps_title_line(home, tmp_path):
    path = pi_log(home, "/w/widget", "s1", [trap()], agent=OMP)
    assert trace.pi_session_header(path)["id"] == "s1"
    head = trace.pi_log_head(path)
    assert head["cwd"] == "/w/widget" and abs(head["started"] - (time.time() - 3900)) < 60
    assert trace.pi_prompt_count(path) == 1
    # Its calls are written with the directory they ran in, as Pi's are.
    out = str(tmp_path / "out.jsonl")
    assert trace.pi_session_to_claude(path, out) == 3
    cwds = [json.loads(x).get("cwd") for x in open(out) if '"tool_use"' in x]
    assert cwds == ["/w/widget"] * 3


@pytest.mark.parametrize("agent", [PI, OMP])
def test_an_import_learns_from_earlier_sessions(env, repo, home, tmp_path, agent):
    for i in range(2):
        pi_log(home, repo, f"old{i}", [trap(i)], age_s=3600 * (10 - i), agent=agent)
    pi_log(home, str(tmp_path), "another-directory", [trap()], agent=agent)
    pi_log(home, repo, "running", [trap()], age_s=5, agent=agent)
    pi_log(home, repo, "empty", [], agent=agent)
    ctx = ctx_for(env, repo)
    p = history.plan(ctx)
    assert [s["id"] for s in p["sessions"]] == ["old0", "old1"]
    assert p["skipped"] == {"recent": 1, "no_prompt": 1}
    res = history.run(ctx)
    assert res["state"] == "done" and res["imported"] == 2 and not res["skipped"].get("error")
    assert sorted(ctx.store.read("folded.json")) == ["old0", "old1"]
    records = [r for r in ctx.store.read_lines("ledger.jsonl") if r["kind"] == "session"]
    assert [(r["prompts"], r["imported"]) for r in records] == [(1, True)] * 2
    assert all(r["effective_tokens"] > 0 for r in records)
    assert "python -m pytest" in json.dumps(ctx.store.read("injection.json"))
    assert ctx.store.read("envelope.json")["resolved_turns"] == [3, 3]
    assert not os.path.exists(os.path.join(ctx.root, "errors.log"))


def test_an_aborted_turn_does_not_seed_the_envelope(env, repo, home):
    look = ("look", [("read", {"path": "a.py"}, "x", False)])
    pi_log(home, repo, "old0", [look, trap()], aborted=[0])
    ctx = ctx_for(env, repo)
    history.run(ctx)
    assert ctx.store.read("envelope.json")["resolved_turns"] == [3]


def test_a_failed_commands_exit_status_is_read_as_a_live_hook_gets_it(home):
    path = pi_log(home, "/w", "s1", [trap()])
    turn, = trace.pi_prompt_turns(path)
    results = [r for _n, _a, r, _ok, _c in trace.claude_calls(turn)]
    assert results[1].startswith("Exit code 127\n") and results[2] == "1 passed in 0.1s"


def test_a_planned_session_must_be_the_one_its_file_holds(env, repo, home):
    path = pi_log(home, repo, "old0", [trap()], agent=OMP)
    ctx = ctx_for(env, repo)
    assert history._still_eligible(ctx, {"id": "old0", "path": path}) is None
    for item in ({"id": "other", "path": path}, {"id": "../old0", "path": path},
                 {"id": "old0", "path": __file__}):
        assert history._still_eligible(ctx, item) == "unsafe_id"


def test_te_history_in_a_shell_omp_runs_is_about_pi(env, repo, home, monkeypatch, capsys):
    pi_log(home, repo, "old0", [trap()], agent=OMP)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("TE_HOST", raising=False)
    monkeypatch.setenv("OMPCODE", "1")
    monkeypatch.setenv("CLAUDECODE", "1")           # omp sets both
    assert cli.main(["--cwd", repo, "history", "import", "--dry-run"]) == 0
    assert "1 earlier session(s) of acme/widget would be read" in capsys.readouterr().out
    assert cli.main(["--cwd", repo, "history", "import"]) == 0
    assert cli.main(["--cwd", repo, "status"]) == 0
    out = capsys.readouterr().out
    assert "(pi)" in out and "read 1 earlier session(s) from Pi's history" in out
    assert hosts.default_host({"CLAUDECODE": "1"}) == "claude"
    assert hosts.default_host({"OMPCODE": "1", "TE_HOST": "codex"}) == "codex"
