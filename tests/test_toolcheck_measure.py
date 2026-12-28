"""Tool pruning probes and how the CLI handles unavailable hosts."""
import json
import os
import signal
import subprocess
import sys
import time

import pytest

from tokeneconomizer.plugin import toolcheck


def test_copilot_apply_survives_a_blocked_local_probe(tmp_path, monkeypatch, capsys):
    from tokeneconomizer.plugin import cli

    def blocked(*args):
        raise PermissionError("cannot bind a local port")

    monkeypatch.setattr(toolcheck, "ThreadingHTTPServer", blocked)
    monkeypatch.setenv("TOKENECONOMIZER_HOME", str(tmp_path / "state"))
    repo = tmp_path / "repo"
    repo.mkdir()
    args = ["--host", "copilot", "--cwd", str(repo), "toolprune"]
    assert cli.main(args + ["apply", "demo"]) == 0
    settings = repo / ".github" / "copilot" / "settings.local.json"
    assert json.loads(settings.read_text())["disabledMcpServers"] == ["demo"]
    assert "checked with a local capture" not in capsys.readouterr().out

    # These commands need the capture itself, so they still report failure.
    assert cli.main(args + ["measure", "demo"]) == 1
    assert "could not capture" in capsys.readouterr().out
    assert cli.main(args + ["refresh-catalog"]) == 1
    assert "could not capture" in capsys.readouterr().out


def test_refresh_catalog_reports_a_missing_cli(tmp_path, monkeypatch, capsys):
    from tokeneconomizer.plugin import cli

    monkeypatch.setenv("TOKENECONOMIZER_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(toolcheck, "claude_cli", lambda: str(tmp_path / "missing-claude"))
    args = ["--host", "claude", "--cwd", str(tmp_path), "toolprune", "refresh-catalog"]
    assert cli.main(args) == 1
    assert "catalog not refreshed" in capsys.readouterr().out


def _fake_claude(monkeypatch, seen, stdout=None):
    stdout = json.dumps({"usage": {"input_tokens": 100}}) if stdout is None else stdout

    def run(cmd, **kw):
        rec = {"cmd": cmd}
        if "--settings" in cmd:
            with open(cmd[cmd.index("--settings") + 1], encoding="utf-8") as fh:
                rec["settings"] = json.load(fh)
        seen.append(rec)
        return subprocess.CompletedProcess(cmd, 0, stdout=stdout, stderr="")

    monkeypatch.setattr(toolcheck.subprocess, "run", run)
    monkeypatch.setattr(toolcheck, "claude_flags", lambda cli=None: [])


def test_the_lean_probe_takes_the_deny_list_from_a_settings_file(monkeypatch):
    # Hundreds of tool names on argv overflow cmd.exe's 8191-character line when `claude` is the
    # npm `claude.cmd` shim, and the probe then reads no usage at all.
    tools = [f"mcp__server_{i}__some_long_tool_name_{i}" for i in range(400)]
    seen = []
    _fake_claude(monkeypatch, seen)
    toolcheck.measure(tools, cli="claude")
    lean = seen[1]
    assert sum(len(a) for a in lean["cmd"]) < 2000
    assert lean["settings"] == {"permissions": {"deny": tools}}


@pytest.mark.parametrize("stdout", [
    "",                                                     # nothing started
    "The command line is too long.",                        # what cmd.exe printed
    json.dumps({"usage": {}}),
    json.dumps({"is_error": True, "usage": {"input_tokens": 0}}),
])
def test_a_failed_probe_raises_instead_of_counting_zero(monkeypatch, stdout):
    _fake_claude(monkeypatch, [], stdout=stdout)
    with pytest.raises(RuntimeError):
        toolcheck.measure(["mcp__x__y"], cli="claude")


def test_a_probe_that_exits_non_zero_raises_even_with_usage(monkeypatch):
    # A crashed lean probe can still print usage; counting it would report 80 tokens saved.
    replies = iter([(0, 100, ""), (1, 20, "boom")])

    def run(cmd, **kw):
        code, tokens, err = next(replies)
        return subprocess.CompletedProcess(
            cmd, code, stdout=json.dumps({"is_error": False, "usage": {"input_tokens": tokens}}),
            stderr=err)

    monkeypatch.setattr(toolcheck.subprocess, "run", run)
    monkeypatch.setattr(toolcheck, "claude_flags", lambda cli=None: [])
    with pytest.raises(RuntimeError, match="exited 1: boom"):
        toolcheck.measure(["mcp__x__y"], cli="claude")


@pytest.mark.parametrize("lean_stdout", ["", None])
def test_a_codex_probe_that_prints_nothing_raises(monkeypatch, lean_stdout):
    # An empty lean render would otherwise count as 0 characters: the whole request "saved".
    replies = iter(["x" * 1000, lean_stdout])
    monkeypatch.setattr(toolcheck.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 0, stdout=next(replies), stderr=""))
    with pytest.raises(RuntimeError):
        toolcheck.measure(["web_search"], cli="codex", host="codex")


def _record_tempdirs(monkeypatch):
    created = []
    real = toolcheck.tempfile.TemporaryDirectory

    def tempdir(*args, **kw):
        td = real(*args, **kw)
        created.append(td)
        return td

    monkeypatch.setattr(toolcheck.tempfile, "TemporaryDirectory", tempdir)
    return created


def test_measure_temp_dirs_ignore_cleanup_errors(monkeypatch):
    # On Windows an MCP server the probe started can still hold its cwd when `claude` exits
    # (WinError 32): cleaning the directory up must not turn a good measurement into a crash.
    created = _record_tempdirs(monkeypatch)
    _fake_claude(monkeypatch, [])
    toolcheck.measure(["mcp__x__y"], cli="claude")
    monkeypatch.setattr(toolcheck.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 0, stdout="x" * 100, stderr=""))
    toolcheck.measure(["web_search"], cli="codex", host="codex")
    assert len(created) == 5          # two claude probes, the deny-list folder, two codex probes
    assert all(td._ignore_cleanup_errors for td in created)


def test_the_probes_start_claude_where_claude_cli_finds_it(monkeypatch):
    # The native installer's `~/.local/bin/claude` is often not on PATH; a bare "claude" would
    # not start there.
    seen = []
    _fake_claude(monkeypatch, seen)
    monkeypatch.setattr(toolcheck, "claude_cli", lambda: "/home/me/.local/bin/claude")
    toolcheck.measure(["mcp__x__y"])
    assert [r["cmd"][0] for r in seen] == ["/home/me/.local/bin/claude"] * 2


@pytest.mark.skipif(os.name == "nt", reason="a POSIX process group; Windows uses taskkill /T")
def test_the_catalog_probe_kills_what_claude_started(monkeypatch, tmp_path):
    # The MCP servers a session launches outlived a plain kill() of `claude` itself.
    pid_file = tmp_path / "child.pid"
    cli = tmp_path / "claude"
    cli.write_text("#!/bin/sh\n"
                   f"sleep 60 &\necho $! > '{pid_file}'\n"
                   'echo \'{"type": "system", "subtype": "init", "tools": ["Bash"]}\'\n'
                   "wait\n")
    cli.chmod(0o755)
    monkeypatch.setattr(toolcheck, "claude_flags", lambda cli=None: [])
    created = _record_tempdirs(monkeypatch)
    assert toolcheck._init_tools([], cli=str(cli)) == (["Bash"], None)
    assert created and all(td._ignore_cleanup_errors for td in created)
    child = int(pid_file.read_text())
    deadline = time.time() + 5
    try:
        while time.time() < deadline:
            try:
                os.kill(child, 0)
            except ProcessLookupError:
                return
            time.sleep(0.05)
        pytest.fail("the probe's child process is still running")
    finally:
        try:
            os.kill(child, signal.SIGKILL)
        except ProcessLookupError:
            pass


@pytest.mark.skipif(os.name == "nt", reason="the stand-in claude is a shell script")
def test_the_catalog_probe_starts_claude_where_claude_cli_finds_it(monkeypatch, tmp_path):
    # PATH holds no `claude`: only the one `claude_cli` finds can answer (fix 0e3c970).
    cli = tmp_path / "bin" / "claude"
    cli.parent.mkdir()
    cli.write_text("#!/bin/sh\n"
                   'echo \'{"type": "system", "subtype": "init", "tools": ["Bash"]}\'\n')
    cli.chmod(0o755)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setattr(toolcheck, "claude_cli", lambda: str(cli))
    monkeypatch.setattr(toolcheck, "claude_flags", lambda cli=None: [])
    _, tools = toolcheck.refresh_catalog(str(tmp_path / "state"))
    assert tools == ["Bash"]


def _fake_probe(monkeypatch, script):
    """Run `script` in place of `claude -p`, through the real Popen and its pipes. Only the probe
    is swapped: `toolcheck.subprocess` is the shared module, and on Windows `_kill_tree` starts
    `taskkill` through the same `Popen`."""
    real_popen = subprocess.Popen
    monkeypatch.setattr(toolcheck, "claude_flags", lambda cli=None: [])
    monkeypatch.setattr(toolcheck.subprocess, "Popen", lambda cmd, **kw: real_popen(
        [sys.executable, "-c", script] if cmd[0] == "claude" else cmd, **kw))


def test_the_init_probe_gives_up_on_a_cli_that_prints_nothing(monkeypatch):
    """The deadline has to hold when no line arrives: a probe that hung blocked it for good."""
    _fake_probe(monkeypatch, "import time; time.sleep(5)")
    started = time.monotonic()
    assert toolcheck._init_tools([], cli="claude", timeout=1) == (None, None)
    assert time.monotonic() - started < 4


def test_the_init_probe_returns_the_tools_when_the_init_event_arrives(monkeypatch):
    init = {"type": "system", "subtype": "init", "tools": ["Bash", "Read"],
            "claude_code_version": "2.1"}
    _fake_probe(monkeypatch, f"import time; print({json.dumps(init)!r}, flush=True); time.sleep(5)")
    started = time.monotonic()
    assert toolcheck._init_tools([], cli="claude", timeout=30) == (["Bash", "Read"], "2.1")
    assert time.monotonic() - started < 4


def test_the_init_probe_skips_json_lines_that_are_not_objects(monkeypatch):
    """A line the CLI prints that parses but is not an object (null, a bare string, a number,
    an array) is skipped, not a crash that loses the whole probe (issue #182)."""
    init = {"type": "system", "subtype": "init", "tools": ["Bash"], "claude_code_version": "2.1"}
    script = ("import json, time\n"
              "for junk in (None, [1, 2], 'text', 42):\n"
              "    print(json.dumps(junk), flush=True)\n"
              f"print({json.dumps(init)!r}, flush=True)\n"
              "time.sleep(5)")
    _fake_probe(monkeypatch, script)
    assert toolcheck._init_tools([], cli="claude", timeout=30) == (["Bash"], "2.1")
