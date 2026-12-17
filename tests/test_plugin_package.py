"""The installable plugin: manifests, hook files, launchers, and the self-contained bundle.

These pin the packaging facts a host relies on and a refactor could silently break: every hook
file runs the one launcher that exists and is executable, the Codex file names its host and keeps
SessionEnd under Codex's three-second cap, the marketplace points at the plugin directory, the
launcher fails open, and the bundle `scripts/build_plugin.py` writes runs with no checkout beside
it -- which is what a marketplace install, copying only the plugin directory, actually gets.
"""
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

from tests.conftest import git_sh

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN = os.path.join(REPO, "plugin")


# Windows runs no shebang: the launchers go through Git Bash's `sh`.
SH = [git_sh() or "sh"] if os.name == "nt" else []
EVENTS = {"SessionStart", "UserPromptSubmit", "PostToolUse", "Stop", "SessionEnd"}


def _json(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as fh:
        return json.load(fh)


def _commands(hooks_doc):
    for event, groups in hooks_doc["hooks"].items():
        for group in groups:
            for h in group["hooks"]:
                yield event, group, h


def test_manifests_agree_on_identity():
    claude = _json(PLUGIN, ".claude-plugin", "plugin.json")
    codex = _json(PLUGIN, ".codex-plugin", "plugin.json")
    # Copilot reads `.github/plugin/plugin.json` in preference to `.claude-plugin/` (verified on
    # 1.0.83: only the hooks it names ran), which is how it gets a hook file of its own.
    copilot = _json(PLUGIN, ".github", "plugin", "plugin.json")
    assert claude["name"] == codex["name"] == copilot["name"] == "tokeneconomizer"
    assert claude["version"] == codex["version"] == copilot["version"]
    assert codex["hooks"] == "./hooks/codex-hooks.json"
    assert copilot["hooks"] == "hooks/copilot-hooks.json"
    for m in (codex, copilot):
        assert os.path.exists(os.path.join(PLUGIN, m["hooks"]))
    assert "hooks" not in claude              # Claude Code reads hooks/hooks.json by convention


@pytest.mark.parametrize("name,host", [("hooks.json", None), ("codex-hooks.json", "codex"),
                                       ("copilot-hooks.json", "copilot")])
def test_hook_files_run_the_launcher_on_every_event(name, host):
    doc = _json(PLUGIN, "hooks", name)
    # no PreToolUse: the plugin never blocks a call. Claude Code and Copilot report a failed
    # tool in an event of its own, which the guard must see too.
    want = EVENTS | ({"PostToolUseFailure"} if host in (None, "copilot") else set())
    assert set(doc["hooks"]) == want
    launcher = os.path.join(PLUGIN, "scripts", "te-hook")
    assert os.access(launcher, os.X_OK)
    for event, group, h in _commands(doc):
        assert h["type"] == "command" and "/scripts/te-hook" in h["command"]
        assert "matcher" not in group                     # PostToolUse watches every tool
        if host:
            assert f"--host {host}" in h["command"]
        if host == "copilot":
            assert h["command"].startswith('"${PLUGIN_ROOT}/scripts/te-hook"')
            assert "te_bootstrap.py" in h["windows"] and "'--host', 'copilot'" in h["windows"]
            assert h["windows"] == next(_commands(doc))[2]["windows"]
        if host == "codex":
            assert h["commandWindows"] == CODEX_WINDOWS
            if event == "SessionEnd":
                assert h["timeout"] <= 3                  # Codex's cap for SessionEnd
        else:
            assert "commandWindows" not in h


# Codex on Windows runs a hook's `commandWindows` in a native shell, cmd.exe or PowerShell, where
# `command`'s sh syntax means nothing (0.164.0). This one reads the same in both: Python finds the
# plugin in the environment Codex sets, so no path or variable is on the line; the code has no
# space, double quote, `%` or `$`; and `--%`, PowerShell's stop-parsing token, keeps its `;` and
# parentheses from PowerShell, while cmd.exe passes it on to Python as `-X --%`, which Python
# ignores (PowerShell drops it, so there `-X` takes the `-u` instead).
CODEX_WINDOWS = (
    "python -X --% -u -X utf8 -c e=__import__('os').environ;r=e.get('PLUGIN_ROOT')"
    "or(e['CLAUDE_PLUGIN_ROOT']);s=__import__('sys');"
    "s.argv[:]=[r+'/scripts/te_bootstrap.py','hook','--host','codex'];"
    "__import__('runpy').run_path(s.argv[0],run_name='__main__')")


@pytest.mark.parametrize("shell", ["cmd", "powershell"])
def test_codex_windows_command_runs_the_hook_as_either_shell_passes_it(tmp_path, shell):
    """Each shell's reading of `commandWindows`, as the argv Python receives: cmd.exe passes the
    line on as it is, PowerShell without its `--%`. Neither has a quote to strip."""
    argv = CODEX_WINDOWS.split()
    if shell == "powershell":
        argv.remove("--%")
    assert argv[0] == "python"
    work = tmp_path / "work"
    work.mkdir()
    payload = {"hook_event_name": "SessionStart", "session_id": "s", "cwd": str(work),
               "source": "startup", "turn_id": "t"}
    p = subprocess.run([sys.executable] + argv[1:], input=json.dumps(payload),
                       capture_output=True, text=True, timeout=60,
                       env=_hook_env(tmp_path, PLUGIN_ROOT=PLUGIN))
    assert p.returncode == 0 and json.loads(p.stdout) == {}, p.stderr[-1000:]
    assert list((tmp_path / "home" / "repos").glob("*/codex/sessions/s.json"))   # it ran
    assert not os.path.exists(tmp_path / "home" / "errors.log")


def test_marketplace_lists_the_plugin_directory():
    m = _json(REPO, ".claude-plugin", "marketplace.json")
    entry = {p["name"]: p for p in m["plugins"]}["tokeneconomizer"]
    assert entry["source"] == "./plugin"
    assert os.path.isdir(os.path.join(REPO, entry["source"], ".claude-plugin"))


def test_no_bin_directory():
    """Files in a plugin's bin/ go on the Bash tool's PATH, and claude.ai will not install a
    plugin that has one; the launchers live in scripts/."""
    assert not os.path.exists(os.path.join(PLUGIN, "bin"))


def _run_hook(launcher, payload, env):
    p = subprocess.run(SH + [launcher], input=json.dumps(payload), capture_output=True, text=True,
                       env=env, timeout=60)
    return p.returncode, p.stdout, p.stderr


# What every Windows process inherits, whatever runs it: the launchers know Windows by `OS`, and
# Python and Git need the rest to start. The Python install manager's aliases keep their runtimes
# under LOCALAPPDATA (its settings under APPDATA); without it they install a new runtime into
# `Python\` under the working directory.
WINDOWS_ENV = ("OS", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP",
               "LOCALAPPDATA", "APPDATA")


# Where Windows PowerShell 5.1 finds its module analysis cache, where one is set: GitHub's Windows
# image builds it ahead of time there. Without it, every launch analyzes each installed module
# again before its first cmdlet (`Get-Content`, `Join-Path`): 12-18 s per launch on the runner,
# against 0.4 s with it (measured in #238). pwsh starts as fast either way.
POWERSHELL_ENV = ("PSMODULEANALYSISCACHEPATH",)


def _hook_env(tmp_path, **extra):
    env = {k: os.environ[k] for k in WINDOWS_ENV if os.name == "nt" and k in os.environ}
    env.update({"PATH": os.environ.get("PATH", ""), "TOKENECONOMIZER_HOME": str(tmp_path / "home"),
                "GIT_CEILING_DIRECTORIES": str(tmp_path), "TE_FOLD_SYNC": "1"})
    env.update(extra)
    return env


def _powershell_env(tmp_path, **extra):
    """`_hook_env` plus where Windows PowerShell keeps its module analysis cache."""
    env = _hook_env(tmp_path)
    env.update({k: os.environ[k] for k in POWERSHELL_ENV if os.name == "nt" and k in os.environ})
    env.update(extra)
    return env


POWERSHELLS = [p for p in (shutil.which("powershell"), shutil.which("pwsh")) if p]


def _powershell_copilot(tmp_path, shell, policy):
    """A Copilot plugin copy under a path with a quote and a space, its working folder, and a
    `run(script, payload)` that runs PowerShell text there as the Copilot CLI does."""
    work = tmp_path / "work space \u00e9"
    work.mkdir()
    scripts = tmp_path / "plugin's copy" / "scripts"
    shutil.copytree(os.path.join(PLUGIN, "scripts"), scripts,
                    ignore=shutil.ignore_patterns("__pycache__"))
    env = _powershell_env(tmp_path, TE_PYTHON=sys.executable, TE_CORE_PATH=REPO,
                          COPILOT_PLUGIN_ROOT=str(scripts.parent))
    env["PATH"] = os.path.dirname(sys.executable)

    def run(script, payload=None):
        flags = ["-ExecutionPolicy", policy] if policy else []
        return subprocess.run([shell, "-NoProfile"] + flags + ["-Command", script],
                              input=payload, capture_output=True, encoding="utf-8",
                              env=env, cwd=work, timeout=60)
    return work, env, run


def _copilot_windows_hook():
    return next(_commands(_json(PLUGIN, "hooks", "copilot-hooks.json")))[2]["windows"]


def _powershell_block(name):
    text = open(os.path.join(PLUGIN, "slash-commands", name + ".md"), encoding="utf-8").read()
    return re.search(r"```powershell\n(.*?)\n```", text, re.S).group(1)


def _codex_powershell_block(name):
    text = open(os.path.join(PLUGIN, "codex-skills", name, "SKILL.md"), encoding="utf-8").read()
    block = re.search(r"```powershell\n(.*?)\n```", text, re.S)
    return block and block.group(1)


@pytest.mark.powershell
@pytest.mark.parametrize("shell", POWERSHELLS or [None])
@pytest.mark.parametrize("event", ["SessionStart", "UserPromptSubmit"])
@pytest.mark.parametrize("policy", [None, "Restricted"])
@pytest.mark.skipif(os.name != "nt" or not POWERSHELLS, reason="native Windows PowerShell")
def test_powershell_hook_without_git_bash(tmp_path, shell, event, policy):
    """Either event records the session and leaves the launch information (`bin/te.json`) the
    slash commands read."""
    work, _env, run = _powershell_copilot(tmp_path, shell, policy)
    payload = json.dumps({"hook_event_name": event, "session_id": "s",
                          "cwd": str(work), "source": "new"}, ensure_ascii=False)
    out = run(_copilot_windows_hook(), payload)
    assert out.returncode == 0 and json.loads(out.stdout) == {}, out.stderr
    errors = tmp_path / "home" / "errors.log"
    assert not errors.exists(), errors.read_text(encoding="utf-8")
    sessions = list((tmp_path / "home" / "repos").glob("*/copilot/sessions/s.json"))
    assert sessions, (out.stdout, out.stderr)
    assert json.loads(sessions[0].read_text(encoding="utf-8"))["cwd"] == str(work)
    assert (tmp_path / "home" / "bin" / "te.json").exists()


@pytest.mark.powershell
@pytest.mark.parametrize("shell", POWERSHELLS or [None])
@pytest.mark.parametrize("policy", [None, "Restricted"])
@pytest.mark.skipif(os.name != "nt" or not POWERSHELLS, reason="native Windows PowerShell")
def test_powershell_slash_commands_without_git_bash(tmp_path, shell, policy):
    """The slash commands, and the Codex skills' PowerShell blocks, run from the launch
    information a hook left, and the hook also takes its payload from the pipeline and answers
    with no Python at all. None of this depends on which event the hook saw
    (test_powershell_hook_without_git_bash covers both), so it runs once per shell and policy:
    each line here is a PowerShell launch, seconds apiece on CI."""
    work, env, run = _powershell_copilot(tmp_path, shell, policy)
    command = _copilot_windows_hook()
    payload = json.dumps({"hook_event_name": "SessionStart", "session_id": "s",
                          "cwd": str(work), "source": "new"}, ensure_ascii=False)
    out = run(command, payload)
    assert out.returncode == 0 and json.loads(out.stdout) == {}, out.stderr
    for name in ("status", "config", "repos", "microskills", "facts", "toolprune", "untool"):
        out = run(_powershell_block(name).replace("$ARGUMENTS", ""))
        assert out.returncode == 0 and out.stdout.strip(), (name, out.stderr)
    for name in ("status", "config", "repos", "microskills", "toolprune"):
        out = run(_codex_powershell_block(name))
        assert out.returncode == 0 and out.stdout.strip(), (name, out.stderr)
    out = run(_powershell_block("config").replace("$ARGUMENTS", "set loopguard=off"))
    assert out.returncode == 0, out.stderr
    settings = list((tmp_path / "home" / "repos").glob("*/config.json"))
    assert settings and json.loads(settings[0].read_text())["loopguard"] == "off"
    out = run(f"'{payload.replace(chr(39), chr(39) * 2)}' | {command}")
    assert out.returncode == 0 and json.loads(out.stdout) == {}, out.stderr
    env.update(PATH="", TE_PYTHON=str(tmp_path / "missing.exe"))
    out = run(command, payload)
    assert out.returncode == 0 and json.loads(out.stdout) == {}, out.stderr
    assert "no Python" in (tmp_path / "home" / "errors.log").read_text()


@pytest.mark.powershell
@pytest.mark.parametrize("shell", POWERSHELLS or [None])
@pytest.mark.skipif(os.name != "nt" or not POWERSHELLS, reason="native Windows PowerShell")
def test_native_powershell_arguments_exit_code_and_aliases_under_restricted(tmp_path, shell):
    from tokeneconomizer.plugin.paths import ensure_launcher

    work = tmp_path / "work space \u00e9"
    work.mkdir()
    scripts = tmp_path / "plugin's copy" / "scripts"
    shutil.copytree(os.path.join(PLUGIN, "scripts"), scripts,
                    ignore=shutil.ignore_patterns("__pycache__"))
    (scripts / "te_bootstrap.py").write_text(
        "import json, sys\nprint(json.dumps(sys.argv[1:], ensure_ascii=False))\nsys.exit(7)\n")
    env = _powershell_env(tmp_path, TE_PYTHON=sys.executable,
                          COPILOT_PLUGIN_ROOT=str(scripts.parent))
    ensure_launcher(dict(env, TE_PLUGIN_ROOT=str(scripts.parent)))

    def run(command, payload=None):
        return subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Restricted", "-Command",
                               command], input=payload, capture_output=True, encoding="utf-8",
                              env=env, cwd=work, timeout=60)

    text = open(os.path.join(PLUGIN, "slash-commands", "config.md"), encoding="utf-8").read()
    command = re.search(r"```powershell\n(.*?)\n```", text, re.S).group(1)
    command = command.replace("$ARGUMENTS", "set 'paid_model=a&b' 'a|b' 'a%PATH%b'")
    out = run(command + "; exit $LASTEXITCODE")
    assert out.returncode == 7, out.stderr
    assert json.loads(out.stdout) == ["cli", "--host", "copilot", "--cwd", str(work),
                                     "config", "set", "paid_model=a&b", "a|b", "a%PATH%b"]

    command = next(_commands(_json(PLUGIN, "hooks", "copilot-hooks.json")))[2]["windows"]
    winapps = tmp_path / "Microsoft" / "WindowsApps"
    winapps.mkdir(parents=True)
    marker = tmp_path / "alias_called"
    alias = winapps / "python3.cmd"
    alias.write_text(f'@echo alias>"{marker}"\n@exit /b 1\n')
    env.update(TE_PYTHON="", PATH=os.pathsep.join((str(winapps), os.path.dirname(sys.executable))))
    out = run(command, "{}")
    assert out.returncode == 7 and json.loads(out.stdout) == ["hook", "--host", "copilot"], out.stderr
    assert not marker.exists()
    env["PATH"] = str(winapps)
    out = run(command, "{}")
    assert out.returncode == 0 and json.loads(out.stdout) == {}, out.stderr
    assert marker.exists()
    assert "no Python" in (tmp_path / "home" / "errors.log").read_text()
    alias.write_text(f'@"{sys.executable}" %*\n')
    out = run(command, "{}")
    assert out.returncode == 7 and json.loads(out.stdout) == ["hook", "--host", "copilot"], out.stderr


@pytest.mark.powershell
@pytest.mark.parametrize("shell", POWERSHELLS or [None])
@pytest.mark.skipif(os.name != "nt" or not POWERSHELLS, reason="native Windows PowerShell")
def test_windows_hook_skips_old_python_but_honors_explicit_choice(tmp_path, shell):
    work = tmp_path / "work"
    work.mkdir()
    old = tmp_path / "old"
    old.mkdir()
    marker = tmp_path / "old_ran"
    shim = old / "old.py"
    shim.write_text(
        "import runpy, sys\n"
        "sys.argv.pop(0)\n"
        "sys.version_info = (3, 9)\n"
        "if '-c' in sys.argv:\n"
        "    exec(sys.argv[sys.argv.index('-c') + 1])\n"
        "else:\n"
        f"    open({str(marker)!r}, 'w').close()\n"
        "    runpy.run_path(sys.argv[0], run_name='__main__')\n",
        encoding="utf-8")
    (old / "python3.cmd").write_text(f'@"{sys.executable}" "{shim}" %*\n')
    new = tmp_path / "new"
    new.mkdir()
    (new / "python.cmd").write_text(f'@"{sys.executable}" %*\n')
    env = _powershell_env(tmp_path, COPILOT_PLUGIN_ROOT=PLUGIN, TE_PYTHON="",
                          PATH=os.pathsep.join((str(old), str(new))))
    command = next(_commands(_json(PLUGIN, "hooks", "copilot-hooks.json")))[2]["windows"]
    payload = json.dumps({"hook_event_name": "SessionStart", "session_id": "version-test",
                          "cwd": str(work), "source": "new"})

    def run():
        return subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Restricted", "-Command",
                               command], input=payload, capture_output=True, encoding="utf-8",
                              env=env, cwd=work, timeout=60)

    out = run()
    assert out.returncode == 0 and json.loads(out.stdout) == {}, out.stderr
    assert list((tmp_path / "home" / "repos").glob("*/copilot/sessions/version-test.json"))
    assert not marker.exists()
    env["PATH"] = str(old)
    out = run()
    assert out.returncode == 0 and json.loads(out.stdout) == {}, out.stderr
    assert marker.exists()
    marker.unlink()
    env.update(PATH=str(new), TE_PYTHON=str(old / "python3.cmd"))
    out = run()
    assert out.returncode == 0 and json.loads(out.stdout) == {}, out.stderr
    assert marker.exists()


def test_the_launcher_runs_the_dispatcher_from_the_checkout(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    code, out, _ = _run_hook(os.path.join(PLUGIN, "scripts", "te-hook"),
                             {"hook_event_name": "SessionStart", "session_id": "s",
                              "cwd": str(work), "source": "startup"}, _hook_env(tmp_path))
    assert code == 0 and json.loads(out) == {}
    assert os.path.isdir(tmp_path / "home" / "repos")      # it ran, and recorded the session


def _script(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
    os.chmod(path, 0o755)


def test_on_windows_the_launcher_prefers_python_outside_windowsapps(tmp_path):
    winapps = tmp_path / "Microsoft" / "WindowsApps"
    pybin = tmp_path / "Python" / "bin"
    for name in ("python3", "python3.exe"):
        _script(winapps / name, f': > "{tmp_path / "alias_called"}"\nexit 9009')
    _script(pybin / "python3", f': > "{tmp_path / "python_ran"}"\nexec "{sys.executable}" "$@"')
    work = tmp_path / "work"
    work.mkdir()
    code, out, _ = _run_hook(os.path.join(PLUGIN, "scripts", "te-hook"),
                             {"hook_event_name": "SessionStart", "session_id": "s",
                              "cwd": str(work), "source": "startup"},
                             _hook_env(tmp_path, OS="Windows_NT", PATH=os.pathsep.join(
                                 (str(winapps), str(pybin), os.environ.get("PATH", "")))))
    assert code == 0 and json.loads(out) == {}
    assert os.path.isdir(tmp_path / "home" / "repos")
    assert not (tmp_path / "alias_called").exists()
    assert (tmp_path / "python_ran").exists()


def test_on_windows_the_launcher_probes_and_skips_a_broken_alias_when_it_is_the_only_python(tmp_path):
    winapps = tmp_path / "Microsoft" / "WindowsApps"
    for name in ("python3", "python3.exe"):
        _script(winapps / name, f': > "{tmp_path / "alias_called"}"\nexit 9009')
    work = tmp_path / "work"
    work.mkdir()
    code, out, _ = _run_hook(os.path.join(PLUGIN, "scripts", "te-hook"),
                             {"hook_event_name": "SessionStart", "session_id": "s",
                              "cwd": str(work), "source": "startup"},
                             _hook_env(tmp_path, OS="Windows_NT", PATH=str(winapps)))
    assert code == 0 and json.loads(out) == {}
    assert (tmp_path / "alias_called").exists()


@pytest.mark.skipif(os.name != "nt", reason="Git Bash's path conversion")
def test_on_windows_the_launchers_hand_python_a_windows_path_with_path_conversion_off(tmp_path):
    """Claude Code runs hooks in Git Bash with MSYS path conversion off. `pwd` there prints
    `/c/...`, which native Python reads as `C:\\c\\...` when nothing converts it, so the
    launchers pass the Windows form (`pwd -W`)."""
    work = tmp_path / "work"
    work.mkdir()
    env = _hook_env(tmp_path, MSYS_NO_PATHCONV="1")
    code, out, err = _run_hook(os.path.join(PLUGIN, "scripts", "te-hook"),
                               {"hook_event_name": "SessionStart", "session_id": "s",
                                "cwd": str(work), "source": "startup"}, env)
    assert code == 0 and json.loads(out) == {}, err
    assert os.path.isdir(tmp_path / "home" / "repos")
    p = subprocess.run(SH + [os.path.join(PLUGIN, "scripts", "te"), "--help"],
                       capture_output=True, text=True, env=env, timeout=60)
    assert p.returncode == 0 and "usage" in p.stdout, p.stderr


def test_the_launcher_fails_open_without_python(tmp_path):
    code, out, _ = _run_hook(os.path.join(PLUGIN, "scripts", "te-hook"),
                             {"hook_event_name": "SessionStart"},
                             {"PATH": "", "TE_PYTHON": "/nonexistent/python"})
    assert code == 0 and json.loads(out) == {}


def _old_python(path, marker):
    # Fails the launcher's version probe (`-E -S -c ...`); anything else it is asked to run, it
    # records.
    _script(path, f'for a in "$@"; do [ "$a" = -c ] && exit 1; done\n: > "{marker}"\n'
                  'while IFS= read -r _l; do :; done\necho "{}"')


@pytest.mark.skipif(os.name == "nt", reason="the POSIX launcher path")
def test_the_launcher_skips_a_python3_older_than_the_bootstrap_needs(tmp_path):
    old, new = tmp_path / "old" / "python3", tmp_path / "new" / "python3.12"
    _old_python(old, tmp_path / "old_ran")
    _script(new, f'exec "{sys.executable}" "$@"')
    work = tmp_path / "work"
    work.mkdir()
    code, out, _ = _run_hook(os.path.join(PLUGIN, "scripts", "te-hook"),
                             {"hook_event_name": "SessionStart", "session_id": "s",
                              "cwd": str(work), "source": "startup"},
                             _hook_env(tmp_path, PATH=f"{old.parent}:{new.parent}:/usr/bin:/bin"))
    assert code == 0 and json.loads(out) == {}
    assert os.path.isdir(tmp_path / "home" / "repos")      # the new Python ran the dispatcher
    assert not (tmp_path / "old_ran").exists()


@pytest.mark.skipif(os.name == "nt", reason="the POSIX launcher path")
def test_with_only_an_old_python_the_launcher_still_hands_it_the_hook(tmp_path):
    old = tmp_path / "old" / "python3"
    _old_python(old, tmp_path / "old_ran")
    code, out, _ = _run_hook(os.path.join(PLUGIN, "scripts", "te-hook"),
                             {"hook_event_name": "SessionStart"},
                             {"PATH": str(old.parent),
                              "TOKENECONOMIZER_HOME": str(tmp_path / "home")})
    assert code == 0 and json.loads(out) == {}
    assert (tmp_path / "old_ran").exists()                 # so the bootstrap can fail open itself


@pytest.mark.skipif(os.name == "nt", reason="the POSIX launcher path")
def test_a_shim_that_runs_no_python_is_passed_over(tmp_path):
    """A pyenv shim with no version set exits 127 and runs nothing: with no other Python on
    PATH, the launcher answers no change itself."""
    shim = tmp_path / "shims" / "python3"
    _script(shim, 'echo "pyenv: python3: command not found" >&2\nexit 127')
    code, out, _ = _run_hook(os.path.join(PLUGIN, "scripts", "te-hook"),
                             {"hook_event_name": "SessionStart"}, {"PATH": str(shim.parent)})
    assert code == 0 and json.loads(out) == {}


@pytest.mark.skipif(os.name == "nt", reason="the POSIX launcher path")
def test_te_python_runs_as_named_even_beside_a_newer_python(tmp_path):
    """`TE_PYTHON` is the person's own choice: the launcher runs it without a probe, and the
    bootstrap says what it needs if it is too old."""
    old, new = tmp_path / "old" / "python3", tmp_path / "new" / "python3.12"
    _old_python(old, tmp_path / "old_ran")
    _script(new, f'exec "{sys.executable}" "$@"')
    code, out, _ = _run_hook(os.path.join(PLUGIN, "scripts", "te-hook"),
                             {"hook_event_name": "SessionStart"},
                             {"PATH": str(new.parent), "TE_PYTHON": str(old),
                              "TOKENECONOMIZER_HOME": str(tmp_path / "home")})
    assert code == 0 and json.loads(out) == {}
    assert (tmp_path / "old_ran").exists()


def test_the_bootstrap_answers_no_change_on_an_old_python(tmp_path, monkeypatch):
    sys.path.insert(0, os.path.join(PLUGIN, "scripts"))
    try:
        import te_bootstrap
    finally:
        sys.path.pop(0)
    monkeypatch.setattr(te_bootstrap, "MIN_VERSION", (99, 0))
    monkeypatch.setattr(sys, "argv", ["te_bootstrap.py", "hook"])
    import io
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    assert te_bootstrap.main() == 0 and out.getvalue().strip() == "{}"


def test_the_bundle_runs_without_a_checkout(tmp_path):
    out = tmp_path / "market"
    subprocess.run([sys.executable, os.path.join(REPO, "scripts", "build_plugin.py"),
                    "--out", str(out)], check=True, capture_output=True)
    bundle = out / "tokeneconomizer"
    assert (bundle / "lib" / "tokeneconomizer" / "plugin" / "hook.py").exists()
    assert not (bundle / "lib" / "te_live").exists()
    assert (bundle / ".github" / "plugin" / "plugin.json").exists()
    assert (bundle / "hooks" / "copilot-hooks.json").exists()
    assert (bundle / "hermes" / "plugin.yaml").exists()
    assert (bundle / "hooks.json").exists()                        # Antigravity's, at the root
    assert (bundle / ".antigravity-plugin" / "plugin.json").exists()
    assert (bundle / "lib" / "tokeneconomizer" / "__init__.py").exists()
    assert not (bundle / "lib" / "te_harness").exists()
    assert not (bundle / "lib" / "te_bench").exists()
    assert not list(bundle.rglob("__pycache__"))
    m = json.loads((out / ".claude-plugin" / "marketplace.json").read_text())
    assert m["plugins"][0]["source"] == "./tokeneconomizer"
    work = tmp_path / "work"
    work.mkdir()
    # Run the bundled launcher with the core reachable ONLY through the bundle's lib/.
    code, stdout, stderr = _run_hook(str(bundle / "scripts" / "te-hook"),
                                     {"hook_event_name": "SessionStart", "session_id": "s",
                                      "cwd": str(work), "source": "startup"},
                                     _hook_env(tmp_path, PYTHONNOUSERSITE="1"))
    assert code == 0 and json.loads(stdout) == {}, stderr
    sys.path.insert(0, str(bundle / "scripts"))
    try:
        import importlib
        import te_bootstrap
        importlib.reload(te_bootstrap)
        assert te_bootstrap.core_path() == str(bundle / "lib")
    finally:
        sys.path.pop(0)


# ---- the layering the README promises ------------------------------------------------------
MECHANISMS = ("microskills", "toolprune", "loopguard", "trace")
CORE_MODULES = ("config.py", "domain.py", "ledger.py", "pricing.py", "stage.py")


def _imports(path):
    """(module, level) of every import statement in a file."""
    import ast
    tree = ast.parse(open(path, encoding="utf-8").read())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                yield a.name, 0
        elif isinstance(node, ast.ImportFrom):
            yield node.module or "", node.level
            if node.level and not node.module:          # `from .. import plugin`
                for a in node.names:
                    yield a.name, node.level


def _core_files():
    pkg = os.path.join(REPO, "tokeneconomizer")
    for name in CORE_MODULES + ("__init__.py",):
        yield os.path.join(pkg, name), 0
    for sub in MECHANISMS:
        for name in sorted(os.listdir(os.path.join(pkg, sub))):
            if name.endswith(".py"):
                yield os.path.join(pkg, sub, name), 1


def test_the_mechanisms_never_import_the_plugin_runtime():
    """The plugin runs the mechanisms; the mechanisms never know it exists. Checked on the source
    (no import names `plugin`, absolutely or relatively) and on a live import."""
    for path, depth in _core_files():
        for mod, level in _imports(path):
            if level == 0:
                assert not mod.startswith("tokeneconomizer.plugin"), f"{path} imports {mod}"
            else:
                # `from ..plugin import x` inside a subpackage, `from .plugin` at the top level
                parts = mod.split(".")
                reaches_top = level == depth + 1
                assert not (reaches_top and parts[0] == "plugin"), f"{path} imports .{mod}"
    probe = ("import sys, tokeneconomizer, tokeneconomizer.domain, tokeneconomizer.stage\n"
             + "".join(f"import tokeneconomizer.{m}\n" for m in MECHANISMS)
             + "print(sorted(m for m in sys.modules if m.startswith('tokeneconomizer.plugin') "
               "or m.split('.')[0] in ('te_bench', 'te_harness', 'te_live')))")
    out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, cwd=REPO)
    assert out.stdout.strip() == "[]", out.stdout + out.stderr


def test_the_plugin_ships_and_loads_no_benchmark_code():
    """The benchmark adapters, the facade, the workloads, the baselines and the benchmark-only
    controllers live with the experiments (`experiments/te_bench/`). The plugin's library is the
    package alone, and running every part of the plugin loads none of them."""
    shipped = os.path.join(REPO, "tokeneconomizer")       # what lib/ links (below)
    assert sorted(n for n in os.listdir(shipped)
                  if os.path.isdir(os.path.join(shipped, n)) and n != "__pycache__") == sorted(
        MECHANISMS + ("plugin",))
    for gone in ("adapters", "mechanisms", "vendor", "facade.py", "workloads.py", "runner.py",
                 "arms.py", "baselines"):
        assert not os.path.exists(os.path.join(shipped, gone)), gone
    for gone in ("codex_spiral.py", "spiral_stage.py", "nudge_guard.py"):
        assert not any(gone in files for _, _, files in os.walk(shipped)), gone
    mods = ("hook", "controller", "fold", "cli", "denylist", "toolcheck", "repomap",
            "sidecall", "judge", "probe")
    probe = ("import sys\n" + "".join(f"import tokeneconomizer.plugin.{m}\n" for m in mods)
             + "print(sorted({m.split('.')[0] for m in sys.modules} "
               "& {'te_bench', 'te_harness', 'te_live'}))")
    out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, cwd=REPO)
    assert out.stdout.strip() == "[]", out.stdout + out.stderr


def test_the_package_is_stdlib_only_and_never_touches_the_benchmark_harness():
    pkg = os.path.join(REPO, "tokeneconomizer")
    for top, _, files in os.walk(pkg):
        for name in sorted(files):
            # the repository-map generator runs as a subprocess under a Python that has aider;
            # nothing imports it
            if not name.endswith(".py") or name == "repomap_gen.py":
                continue
            path = os.path.join(top, name)
            for mod, level in _imports(path):
                if level:
                    continue
                root = mod.split(".")[0]
                assert root not in ("te_harness", "te_bench", "te_live", "docker"), \
                    f"{path} imports {mod}"
                # tomllib: standard library from 3.11, imported behind an ImportError guard
                assert root in sys.stdlib_module_names or root in (
                    "tokeneconomizer", "tomllib"), f"{path} imports non-stdlib {mod}"


def test_a_resumed_pi_conversation_keeps_the_section_it_carries():
    """Pi rebuilds a conversation's system message from its system entries, so a resumed one is
    given back the facts section it carries, byte for byte: unwrapped from the `<name>` tags Pi
    stores it in (Pi wraps it again), gone once a patch removed it, and as a compaction restated
    it. Run through Node, which loads the extension's TypeScript directly."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    ext = os.path.join(PLUGIN, "pi", "tokeneconomizer.ts")
    script = """
const { pathToFileURL } = await import("node:url");      // Windows: a path is no import URL
const { carriedSection } = await import(pathToFileURL(process.argv[1]).href);
const sys = (sections) => ({ type: "message", message: { role: "system", sections } });
const compact = (sections) => ({ type: "compaction", systemMessage: { sections } });
const user = { type: "message", message: { role: "user" } };
const facts = sys({ tokeneconomizer: "<tokeneconomizer>\\nFacts:\\n- one\\n</tokeneconomizer>" });
console.log(JSON.stringify([
  carriedSection([]),
  carriedSection([facts, user]),
  carriedSection([facts, sys({ cwd: "<cwd>\\n/x\\n</cwd>" })]),
  carriedSection([facts, sys({ tokeneconomizer: null })]),
  carriedSection([facts, compact({ cwd: "c" })]),
  carriedSection([compact(facts.message.sections)]),
]));
"""
    run = subprocess.run([node, "--experimental-strip-types", "--no-warnings",
                          "--input-type=module", "-e", script, ext],
                         capture_output=True, text=True, timeout=60)
    if run.returncode and "strip-types" in run.stderr:
        pytest.skip("this node cannot load TypeScript")
    assert run.returncode == 0, run.stderr
    facts = "Facts:\n- one"
    assert json.loads(run.stdout) == ["", facts, facts, "", "", facts]


def test_pi_completes_te_as_its_parser_declares_it():
    """`/te` completes the `te` command line from a table that must match `build_parser()`: every
    subcommand a Pi user runs, its actions and its options. It completes a word at a time, the
    item restating what was typed, since Pi replaces the typed arguments with the item's value."""
    import argparse
    from tokeneconomizer.plugin.cli import build_parser

    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    (sub,) = [a for a in build_parser()._actions if isinstance(a, argparse._SubParsersAction)]
    expected, seen = {}, set()
    for name, p in sub.choices.items():          # a name first, then its aliases
        if id(p) in seen or name in ("fold", "judge", "probe"):
            seen.add(id(p))
            continue
        seen.add(id(p))
        expected[name] = {
            "actions": [c for a in p._actions if a.dest == "action" for c in a.choices],
            "flags": [s for a in p._actions if a.option_strings and a.help != argparse.SUPPRESS
                      and a.dest not in ("help", "cwd", "host") for s in a.option_strings],
        }
    ext = os.path.join(PLUGIN, "pi", "tokeneconomizer.ts")
    script = """
const { pathToFileURL } = await import("node:url");
const { TE_COMMANDS, completeTe } = await import(pathToFileURL(process.argv[1]).href);
const values = (p) => completeTe(p)?.map((i) => i.value) ?? null;
console.log(JSON.stringify({
  table: TE_COMMANDS,
  cases: ["", "mi", "microskills ", "microskills f", "status --", "status --json --",
          "history import ", "config --global ", "nope ", "doctor x"].map(values),
}));
"""
    run = subprocess.run([node, "--experimental-strip-types", "--no-warnings",
                          "--input-type=module", "-e", script, ext],
                         capture_output=True, text=True, timeout=60)
    if run.returncode and "strip-types" in run.stderr:
        pytest.skip("this node cannot load TypeScript")
    assert run.returncode == 0, run.stderr
    out = json.loads(run.stdout)
    assert out["table"] == expected
    assert out["cases"] == [
        [f"{name} " for name in expected],
        ["microskills "],
        ["microskills show ", "microskills forget ", "microskills unforget "],
        ["microskills forget "],
        ["status --json ", "status --explain "],
        ["status --json --explain "],
        ["history import --dry-run ", "history import --status "],
        ["config --global show ", "config --global set ", "config --global unset "],
        None,
        None,
    ]


def test_the_plugin_directory_is_also_a_pi_package():
    """One directory, three agents: Pi loads the extension its `pi` manifest names, and that
    extension drives the same launchers the Claude Code and Codex hooks run."""
    pkg = _json(PLUGIN, "package.json")
    assert "pi-package" in pkg["keywords"]
    (ext,) = pkg["pi"]["extensions"]
    src = open(os.path.join(PLUGIN, ext), encoding="utf-8").read()
    assert 'join(HERE, "..", "scripts")' in src and '"te-hook", ["--host", "pi"]' in src
    # Exactly the dispatcher's five events. Not `tool_call`, the one Pi event that can block a
    # call before it runs: the plugin guards nothing, on Pi as on the hook hosts.
    assert set(re.findall(r'pi\.on\("(\w+)"', src)) == {
        "session_start", "before_agent_start", "tool_result", "agent_end", "session_shutdown"}
    # The repository root is the same package for `pi install git:github.com/...`, which clones
    # the repository and reads the manifest at its root: same package, same extension file.
    root = _json(os.path.dirname(PLUGIN), "package.json")
    (root_ext,) = root["pi"]["extensions"]
    assert os.path.realpath(os.path.join(os.path.dirname(PLUGIN), root_ext)) == \
        os.path.realpath(os.path.join(PLUGIN, ext))
    assert {k: v for k, v in root.items() if k != "pi"} == {k: v for k, v in pkg.items()
                                                           if k != "pi"}
    # no lockfile: Claude Code installs a plugin's npm dependencies only when one exists,
    # and this package has none to install (the Pi API is a peer dependency)
    assert not any(os.path.exists(os.path.join(PLUGIN, f)) for f in
                   ("package-lock.json", "npm-shrinkwrap.json", "bun.lock", "bun.lockb"))


@pytest.mark.skipif(not os.path.islink(os.path.join(PLUGIN, "lib", "tokeneconomizer")),
                    reason="checkout without symlinks (Windows): see the known_marketplaces test")
def test_the_plugin_carries_the_core_as_symlinks_an_install_copy_follows(tmp_path):
    """Claude Code installs a COPY of plugin/ into its cache, even from a local checkout, so the
    core must be reachable from inside plugin/."""
    import shutil
    assert os.listdir(os.path.join(PLUGIN, "lib")) == ["tokeneconomizer"]
    link = os.path.join(PLUGIN, "lib", "tokeneconomizer")
    assert os.path.islink(link)
    # Windows reports the target with its own separator
    assert os.readlink(link).replace(os.sep, "/") == "../../tokeneconomizer"
    assert os.path.isfile(os.path.join(link, "plugin", "hook.py"))
    # What an install does: copy the directory, following links. The copy runs on its own.
    copy = str(tmp_path / "cache" / "tokeneconomizer" / "0.1.0")
    shutil.copytree(PLUGIN, copy, symlinks=False,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    out = subprocess.run(SH + [os.path.join(copy, "scripts", "te"), "doctor"], capture_output=True,
                         text=True, env=dict(os.environ, TOKENECONOMIZER_HOME=str(tmp_path / "h")),
                         timeout=60)
    assert out.returncode == 0 and "python" in out.stdout, out.stderr[-500:]


def test_a_codex_install_copy_finds_the_core_in_the_marketplace_it_came_from(tmp_path):
    """Codex installs a COPY of plugin/ that drops the `lib` symlink (0.153.1), so the copy
    finds the core through the marketplace's `source` in Codex's config.toml."""
    import shutil
    home = tmp_path / "codex"
    copy = home / "plugins" / "cache" / "tokeneconomizer" / "tokeneconomizer" / "0.1.0"
    shutil.copytree(PLUGIN, str(copy), symlinks=True,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "lib"))
    (copy / "lib").mkdir()

    def te(source, literal=False):
        # As Codex writes it: a TOML basic string (a JSON string is one), or on Windows, for a
        # path with backslashes, a literal one (0.163.0).
        value = f"'{source}'" if literal else json.dumps(source, ensure_ascii=False)
        (home / "config.toml").write_text(
            'check_for_update_on_startup = false\n\n[marketplaces.tokeneconomizer]\n'
            f'source_type = "local"\nsource = {value}\n')
        return subprocess.run(SH + [str(copy / "scripts" / "te"), "doctor"], capture_output=True,
                              text=True, timeout=60, cwd=str(tmp_path),
                              env=dict(os.environ, TOKENECONOMIZER_HOME=str(tmp_path / "h"),
                                       TE_CORE_PATH="", PYTHONPATH=""))
    out = te(REPO)
    assert out.returncode == 0 and "python" in out.stdout, out.stderr[-500:]
    out = te(REPO, literal=True)
    assert out.returncode == 0 and "python" in out.stdout, out.stderr[-500:]
    out = te(str(tmp_path / "nowhere"))
    assert out.returncode == 1 and "core package was not found" in out.stderr
    assert "was not found for the plugin at" in (tmp_path / "h" / "errors.log").read_text()
    # A git marketplace (`codex plugin marketplace add owner/repo`): config.toml names the URL,
    # and Codex keeps its checkout under .tmp/marketplaces (seen on 0.153.1).
    (home / ".tmp" / "marketplaces").mkdir(parents=True)
    try:
        os.symlink(REPO, str(home / ".tmp" / "marketplaces" / "tokeneconomizer"))
    except OSError:
        pytest.skip("symlinks need privileges on Windows")
    out = te("https://github.com/microsoft/TokenEconomizer.git")
    assert out.returncode == 0 and "python" in out.stdout, out.stderr[-500:]


def test_the_codex_marketplace_source_is_read_in_either_toml_string_form(tmp_path):
    r"""Codex on Windows writes a local marketplace's `source` as a TOML literal string, with the
    extended-length prefix (0.163.0): `source = '\\?\C:\src\TokenEconomizer'`. A basic string
    has its escapes undone, and another marketplace's `source` is not this one's."""
    sys.path.insert(0, os.path.join(PLUGIN, "scripts"))
    try:
        import te_bootstrap
    finally:
        sys.path.pop(0)
    home = tmp_path / "codex"
    home.mkdir()
    copy = home / "plugins" / "cache" / "tokeneconomizer" / "tokeneconomizer" / "0.1.0"

    def source(line):
        (home / "config.toml").write_text(
            "[marketplaces.other]\nsource = '/elsewhere'\n\n"
            f'[marketplaces.tokeneconomizer]\nsource_type = "local"\n{line}\n', encoding="utf-8")
        return te_bootstrap._marketplace_sources(str(copy))[1:]   # after Codex's git checkout

    assert source(r"source = '\\?\C:\src\TokenEconomizer'") == [r"C:\src\TokenEconomizer"]
    assert source(r"source = '\\?\UNC\server\share\TokenEconomizer'") == [
        r"\\server\share\TokenEconomizer"]
    assert source(r'source = "C:\\src\\Token \"Economizer\""') == [r'C:\src\Token "Economizer"']
    assert source('source = "/home/me/TokenEconomizer"') == ["/home/me/TokenEconomizer"]


def test_a_single_quoted_codex_marketplace_section_is_matched(tmp_path):
    """A TOML table name may be quoted either way: `[marketplaces.'tokeneconomizer']` is the
    same table as `[marketplaces."tokeneconomizer"]` (fix d20578d)."""
    sys.path.insert(0, os.path.join(PLUGIN, "scripts"))
    try:
        import te_bootstrap
    finally:
        sys.path.pop(0)
    home = tmp_path / "codex"
    home.mkdir()
    copy = home / "plugins" / "cache" / "tokeneconomizer" / "tokeneconomizer" / "0.1.0"
    for header in ("[marketplaces.'tokeneconomizer']", '[marketplaces."tokeneconomizer"]'):
        (home / "config.toml").write_text(
            f'{header}\nsource_type = "local"\nsource = "/home/me/TokenEconomizer"\n',
            encoding="utf-8")
        assert te_bootstrap._marketplace_sources(str(copy))[1:] == ["/home/me/TokenEconomizer"]


def test_a_claude_install_copy_without_symlinks_finds_the_core_in_its_marketplace(tmp_path):
    """On a checkout without symlinks (Windows), `lib/tokeneconomizer` is a file holding the
    link's target, and Claude Code's install copy (`~/.claude/plugins/cache/...`) carries that
    file, not the package. The copy finds the core through the marketplace Claude Code recorded
    in `plugins/known_marketplaces.json`."""
    home = tmp_path / "claude-home"
    copy = home / "plugins" / "cache" / "tokeneconomizer" / "tokeneconomizer" / "0.1.0"
    shutil.copytree(PLUGIN, str(copy), symlinks=True,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "lib"))
    (copy / "lib").mkdir()
    (copy / "lib" / "tokeneconomizer").write_text("../../tokeneconomizer")

    def te(path):
        (home / "plugins" / "known_marketplaces.json").write_text(json.dumps(
            {"tokeneconomizer": {"source": {"source": "directory", "path": path},
                                 "installLocation": path}}))
        return subprocess.run(SH + [str(copy / "scripts" / "te"), "doctor"], capture_output=True,
                              text=True, timeout=60, cwd=str(tmp_path),
                              env=dict(os.environ, TOKENECONOMIZER_HOME=str(tmp_path / "h"),
                                       TE_CORE_PATH="", PYTHONPATH=""))
    out = te(REPO)
    assert out.returncode == 0 and "python" in out.stdout, out.stderr[-500:]
    out = te(str(tmp_path / "nowhere"))
    assert out.returncode == 1 and "core package was not found" in out.stderr


def test_codex_gets_its_commands_as_plugin_skills_and_no_one_else_does():
    """Codex has no plugin slash commands; its plugins carry skills. Ours live outside `skills/`,
    which Claude Code and Copilot would load beside their slash commands. Codex lists a plugin's
    skills under the plugin's name (0.163.0), so `status` is `$tokeneconomizer:status`, as the
    slash command is `/tokeneconomizer:status`; each description names TokenEconomizer, which is
    what a request in plain words, or a Codex that lists the bare name, matches on. Codex on
    Windows runs commands in PowerShell, which hands the extensionless `bin/te` to its file
    association instead of running it, so each skill also has a PowerShell block that runs what
    `bin/te.json` records, as the Copilot slash commands do (run on Windows in
    test_powershell_slash_commands_without_git_bash)."""
    from tokeneconomizer.plugin import cli
    manifest = _json(PLUGIN, ".codex-plugin", "plugin.json")
    assert manifest["skills"] == "./codex-skills"
    assert not os.path.exists(os.path.join(PLUGIN, "skills"))
    root = os.path.join(PLUGIN, "codex-skills")
    subcommands = set(cli.build_parser()._subparsers._group_actions[0].choices)
    names = sorted(os.listdir(root))
    assert names == ["config", "feedback", "microskills", "repos", "status", "toolprune"]
    templates = set()
    for name in names:
        text = open(os.path.join(root, name, "SKILL.md"), encoding="utf-8").read()
        assert text.startswith(f'---\nname: "{name}"\ndescription: >\n')
        assert "TokenEconomizer" in text.split("\n")[3]
        cmd = re.search(r'bin/te" --host codex --cwd "\$\(pwd\)" (\w+)', text)
        assert cmd and cmd.group(1) in subcommands and cmd.group(1) == name
        block = _codex_powershell_block(name)
        assert block and "Test-Path -LiteralPath $meta" in block, name
        assert "'bin\\te.json'" in block
        cmd = re.search(r"\$launcher\.bootstrap cli --host codex --cwd \(Get-Location\)\.Path "
                        r"(\w+)", block)
        assert cmd and cmd.group(1) == name
        templates.add(block[:cmd.start(1)])
    assert len(templates) == 1


def test_the_commands_keep_their_earlier_names(tmp_path, monkeypatch, capsys):
    """`te facts` / `te untool` and `/tokeneconomizer:facts` / `:untool` were the names before
    the mechanisms were renamed; they run exactly what `microskills` / `toolprune` run."""
    from tokeneconomizer.plugin import cli
    monkeypatch.setenv("TOKENECONOMIZER_HOME", str(tmp_path / "home"))
    work = tmp_path / "work"
    work.mkdir()
    for new, old in (("microskills", "facts"), ("toolprune", "untool")):
        outs = []
        for name in (new, old):
            assert cli.main(["--cwd", str(work), "--host", "claude", name]) == 0
            outs.append(capsys.readouterr().out)
        assert outs[0] == outs[1] and outs[0]
        body = {}
        for name in (new, old):
            text = open(os.path.join(PLUGIN, "slash-commands", f"{name}.md"), encoding="utf-8").read()
            body[name] = re.search(r'"\$te" --cwd "\$\(pwd\)" (\w+)', text).group(1)
        assert body[new] == body[old] == new


def test_toolprune_note_after_refresh_catalog(tmp_path, monkeypatch, capsys):
    """Right after `refresh-catalog`, the repository has not folded a session with the catalog
    yet; the note says so instead of asking for the command just run."""
    from tokeneconomizer.plugin import cli
    home = tmp_path / "home"
    monkeypatch.setenv("TOKENECONOMIZER_HOME", str(home))
    work = tmp_path / "work"
    work.mkdir()
    assert cli.main(["--cwd", str(work), "--host", "claude", "toolprune"]) == 0
    assert "without `te --host claude toolprune refresh-catalog`" in capsys.readouterr().out
    (home / "hosts" / "claude").mkdir(parents=True)
    (home / "hosts" / "claude" / "catalog.json").write_text("{}", encoding="utf-8")
    assert cli.main(["--cwd", str(work), "--host", "claude", "toolprune"]) == 0
    out = capsys.readouterr().out
    assert "joins this repository's evidence from its next session" in out
    assert "without `te --host" not in out


def test_codex_sees_no_claude_format_commands_folder():
    """Codex turns a plugin's `commands/` folder into skills of its own, which would list every
    command twice beside `codex-skills/`; Claude Code and Copilot read `slash-commands/` instead."""
    assert not os.path.exists(os.path.join(PLUGIN, "commands"))
    for manifest in (".claude-plugin/plugin.json", ".github/plugin/plugin.json"):
        with open(os.path.join(PLUGIN, manifest), encoding="utf-8") as fh:
            assert json.load(fh)["commands"] == "./slash-commands/"


def _shipped_python():
    for top in ("tokeneconomizer", os.path.join("plugin", "scripts"), "scripts"):
        for root, _dirs, files in os.walk(os.path.join(REPO, top)):
            for name in sorted(files):
                if name.endswith(".py"):
                    yield os.path.join(root, name)


def test_text_io_names_its_encoding():
    """The agents' payloads, session logs and output are UTF-8 whatever the locale, and Python
    decodes a file or a pipe opened without an encoding with the locale's code page -- cp1251 on
    a Russian Windows, cp1252 on a US one -- which garbles a non-ASCII path and stops a fold at
    the first undecodable byte. So every text-mode `open()`, `read_text`/`write_text` and text
    subprocess call in the shipped code names its encoding."""
    import ast
    missing = []
    for path in _shipped_python():
        for call in ast.walk(ast.parse(open(path, encoding="utf-8").read())):
            if not isinstance(call, ast.Call):
                continue
            f, kw = call.func, {k.arg: k.value for k in call.keywords}
            if isinstance(f, ast.Name) and f.id == "open":
                mode = call.args[1] if len(call.args) > 1 else kw.get("mode")
                text = not (isinstance(mode, ast.Constant) and "b" in mode.value)
            elif isinstance(f, ast.Attribute) and f.attr in ("read_text", "write_text"):
                text = True
            elif (isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name)
                  and f.value.id == "subprocess"):
                text = "text" in kw or "universal_newlines" in kw
            else:
                continue
            if text and "encoding" not in kw:
                missing.append(f"{os.path.relpath(path, REPO)}:{call.lineno}")
    assert not missing, missing


def _copy_plugin_with_stub(dest):
    shutil.copytree(PLUGIN, str(dest), symlinks=True,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "lib"))
    (dest / "lib").mkdir()
    (dest / "lib" / "tokeneconomizer").write_text("../../tokeneconomizer", encoding="utf-8")
    return dest


def test_a_grok_build_copy_finds_the_core_from_its_registry(tmp_path):
    """Grok Build 1.0.112 copies the plugin to `<GROK_HOME>/installed-plugins/<id>/` without
    the `lib` symlink: the copy finds the package in the checkout its `registry.json` records."""
    grok = tmp_path / "user" / ".grok"
    copy = grok / "installed-plugins" / "plugin-49714f01"
    shutil.copytree(PLUGIN, str(copy), symlinks=False,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "lib"))
    (copy / "lib").mkdir()                                       # left empty, as grok does
    env = dict(os.environ, HOME=str(tmp_path / "user"), USERPROFILE=str(tmp_path / "user"),
               TOKENECONOMIZER_HOME=str(tmp_path / "te-home"), TE_CORE_PATH="", PYTHONPATH="")

    def doctor():
        return subprocess.run(SH + [str(copy / "scripts" / "te"), "doctor"],
                              capture_output=True, text=True, encoding="utf-8", timeout=60,
                              cwd=str(tmp_path), env=env)

    assert "core package was not found" in doctor().stderr
    registry = {"version": 1, "repos": {"plugin-49714f01": {
        "kind": {"type": "Local", "source_path": os.path.join(REPO, "plugin")},
        "path": str(copy), "plugins": {"tokeneconomizer": {"version": "0.1.0"}},
        "marketplace": {"source_url_or_path": "https://github.com/microsoft/TokenEconomizer",
                        "source_display_name": "TokenEconomizer", "plugin_subdir": "plugin"}}}}
    (grok / "installed-plugins" / "registry.json").write_text(json.dumps(registry),
                                                               encoding="utf-8")
    assert doctor().returncode == 0                              # by the plugin's source path
    entry = registry["repos"]["plugin-49714f01"]
    entry["kind"] = {"type": "Local", "source_path": "/nowhere/plugin"}
    entry["marketplace"]["source_url_or_path"] = REPO            # a local marketplace
    (grok / "installed-plugins" / "registry.json").write_text(json.dumps(registry),
                                                               encoding="utf-8")
    assert doctor().returncode == 0


def test_copilot_and_vscode_plugin_copies_find_the_core(tmp_path):
    """#265: Copilot `installed-plugins/<market>/<plugin>` and VS Code `agentPlugins/file-...`
    mirrors with a plain-file `lib/tokeneconomizer` stub find the core via Copilot marketplace
    checkouts/config, `~/.claude/plugins/known_marketplaces.json`, or `<TOKENECONOMIZER_HOME>/src`."""
    user = tmp_path / "user"
    copilot = user / ".copilot"
    copy = _copy_plugin_with_stub(copilot / "installed-plugins" / "tokeneconomizer" / "tokeneconomizer")
    vscode_copy = _copy_plugin_with_stub(
        user / "AppData" / "Roaming" / "Code" / "agentPlugins"
        / "file-c-3A-Users-test-copilot-installed-plugins-tokeneconomizer-tokeneconomizer"
        / "1a1eddd1a4c")

    base_env = dict(os.environ, HOME=str(user), USERPROFILE=str(user),
                    TOKENECONOMIZER_HOME=str(tmp_path / "te-home"),
                    TE_CORE_PATH="", PYTHONPATH="")

    def doctor(plugin_dir, env=None):
        return subprocess.run(SH + [str(plugin_dir / "scripts" / "te"), "doctor"],
                              capture_output=True, text=True, encoding="utf-8", timeout=60,
                              cwd=str(tmp_path), env=env or base_env)

    # 1. Nothing configured yet: fails cleanly and writes errors.log.
    out = doctor(copy)
    assert out.returncode == 1 and "core package was not found" in out.stderr

    # 2. Copilot `config.json` (JSONC with //, /* ... */, trailing comma, and string-leading //).
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "te_bootstrap_under_test", os.path.join(PLUGIN, "scripts", "te_bootstrap.py"))
    boot = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(boot)
    copilot.mkdir(parents=True, exist_ok=True)
    (copilot / "config.json").write_text(
        "// Copilot CLI config\n"
        "{\n"
        '  /* inline block comment */\n'
        '  "note": "line 1\n//not-a-comment",\n'
        '  "marketplaces": {\n'
        f'    "tokeneconomizer": {json.dumps(REPO)}, // inline comment\n'
        "  },\n"
        "}\n",
        encoding="utf-8")
    parsed_cfg = boot._json_load_relaxed(str(copilot / "config.json"))
    assert parsed_cfg["note"] == "line 1\n//not-a-comment"
    assert doctor(copy).returncode == 0
    assert doctor(vscode_copy).returncode == 0
    (copilot / "config.json").unlink()

    # 3. Cross-cache fallback via `~/.claude/plugins/known_marketplaces.json` (#167 / #265).
    claude_plugins = user / ".claude" / "plugins"
    claude_plugins.mkdir(parents=True)
    (claude_plugins / "known_marketplaces.json").write_text(
        json.dumps({"tokeneconomizer": {"source": {"path": REPO}}}), encoding="utf-8")
    assert doctor(copy).returncode == 0
    assert doctor(vscode_copy).returncode == 0
    (claude_plugins / "known_marketplaces.json").unlink()

    # 4. Copilot `<copilot_home>/marketplaces/<market>` directory layout (#265).
    mkt_dir = copilot / "marketplaces" / "tokeneconomizer"
    mkt_dir.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(os.path.join(REPO, "tokeneconomizer"), mkt_dir / "tokeneconomizer",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    assert doctor(copy).returncode == 0
    assert doctor(vscode_copy).returncode == 0
    shutil.rmtree(mkt_dir)

    # 5. State-root `<TOKENECONOMIZER_HOME>/src` fallback (#167).
    te_home = tmp_path / "te-home-src"
    te_home.mkdir()
    try:
        os.symlink(REPO, str(te_home / "src"))
    except OSError:
        shutil.copytree(os.path.join(REPO, "tokeneconomizer"), te_home / "src" / "tokeneconomizer",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    src_env = dict(base_env, TOKENECONOMIZER_HOME=str(te_home))
    assert doctor(copy, src_env).returncode == 0
    assert doctor(vscode_copy, src_env).returncode == 0


def test_te_bootstrap_stays_python30_compatible():
    """`plugin/scripts/te_bootstrap.py` must parse on Python <3.6 so old interpreters can still
    fail open cleanly instead of dying with a SyntaxError."""
    import ast
    src = open(os.path.join(PLUGIN, "scripts", "te_bootstrap.py"), encoding="utf-8").read()
    tree = ast.parse(src)
    for node in ast.walk(tree):
        assert not isinstance(node, ast.JoinedStr), "f-string not allowed in te_bootstrap.py"
        assert not isinstance(node, ast.AnnAssign), "type annotation not allowed in te_bootstrap.py"
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            assert node.returns is None, "return annotation not allowed in te_bootstrap.py"
            for a in node.args.args + node.args.kwonlyargs:
                assert a.annotation is None, "arg annotation not allowed in te_bootstrap.py"


def test_powershell_slash_commands_guard_missing_te_json():
    """#265: PowerShell slash commands check `Test-Path` on `bin\\te.json` before reading it."""
    templates = set()
    for name in ("status", "config", "repos", "microskills", "facts", "toolprune", "untool"):
        block = _powershell_block(name)
        assert "Test-Path -LiteralPath $meta" in block
        assert "COPILOT_PLUGIN_ROOT" in block
        templates.add(re.sub(r"--cwd \(Get-Location\)\.Path .+", "--cwd (Get-Location).Path <CMD>",
                             block))
    assert len(templates) == 1


@pytest.mark.powershell
@pytest.mark.parametrize("shell", POWERSHELLS or [None])
@pytest.mark.skipif(os.name != "nt" or not POWERSHELLS, reason="native Windows PowerShell")
def test_powershell_slash_command_reports_cleanly_when_te_json_missing(tmp_path, shell):
    work, env, run = _powershell_copilot(tmp_path, shell, None)
    env.pop("COPILOT_PLUGIN_ROOT", None)
    out = run(_powershell_block("status"))
    assert out.returncode != 0
    assert "not initialized yet" in out.stderr
    assert "Cannot find path" not in out.stderr


def _run_opencode_v2_script(tmp_path, driver_js, hook_script_body):
    """Run an offline Node script against a copy of `plugin/opencode/tokeneconomizer.ts` with a
    mock `te-hook` / `te_bootstrap.py` dispatcher."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    root = tmp_path / "oc-plugin"
    (root / "opencode").mkdir(parents=True)
    (root / "scripts").mkdir(parents=True)
    plugin_copy = root / "opencode" / "tokeneconomizer.ts"
    shutil.copyfile(os.path.join(PLUGIN, "opencode", "tokeneconomizer.ts"), plugin_copy)
    bootstrap = root / "scripts" / "te_bootstrap.py"
    bootstrap.write_text(hook_script_body, encoding="utf-8")
    te_hook = root / "scripts" / "te-hook"
    te_hook.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{bootstrap}" hook "$@"\n',
                       encoding="utf-8")
    os.chmod(te_hook, 0o755)
    te_cli = root / "scripts" / "te"
    te_cli.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{bootstrap}" cli "$@"\n',
                      encoding="utf-8")
    os.chmod(te_cli, 0o755)
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    env = dict(os.environ,
               TOKENECONOMIZER_HOME=str(tmp_path / "te-home"),
               TE_PYTHON=sys.executable,
               TE_OPENCODE_MODE="tui")
    env.pop("TE_DISABLE", None)
    env.pop("TE_SIDECALL", None)
    run = subprocess.run(
        [node, "--experimental-strip-types", "--no-warnings", "--input-type=module", "-e",
         driver_js, str(plugin_copy), str(work)],
        capture_output=True, text=True, encoding="utf-8", env=env, timeout=60)
    if run.returncode and "strip-types" in run.stderr:
        pytest.skip("this node cannot load TypeScript")
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def test_opencode_v2_delivers_redirect_on_failed_tool_and_holds_when_immutable(tmp_path):
    """opencode 2.x `execute.after` must deliver loop-guard redirects even when `status !==
    'completed'`, and hold an undeliverable redirect until the next tool call in the same turn
    (never leaking across turns)."""
    hook_py = (
        "import json, sys\n"
        "p = json.loads(sys.stdin.read())\n"
        "if p.get('hook_event_name') == 'PostToolUse' and p.get('tool_use_id') in ('c_mut', 'c_frz', 'c_obj'):\n"
        "    print(json.dumps({'hookSpecificOutput': {'additionalContext': 'REDIRECT:' + p['tool_use_id']}}))\n"
        "else:\n"
        "    print('{}')\n"
    )
    driver = """
const { pathToFileURL } = await import("node:url");
const plugin = (await import(pathToFileURL(process.argv[1]).href)).default;
const work = process.argv[2];
const hooks = {};
const events = [];
let wake;
const teardown = await plugin.setup({
  location: { directory: work },
  session: { hook: async (n, fn) => { hooks["session." + n] = fn; } },
  tool: { hook: async (n, fn) => { hooks["tool." + n] = fn; } },
  event: {
    subscribe: async function* ({ signal }) {
      while (!signal.aborted) {
        if (events.length) { yield events.shift(); continue; }
        await new Promise((r) => { wake = r; });
      }
    },
  },
});
const push = async (ev) => { events.push(ev); wake?.(); await new Promise((r) => setTimeout(r, 20)); };

await hooks["session.prompt"]({ sessionID: "s1", messageID: "m1", prompt: { text: "p1" } });
const errMut = { sessionID: "s1", status: "failed", tool: "edit", id: "c_mut",
  input: {}, error: { message: "Edit failed" } };
await hooks["tool.execute.after"](errMut);

const errFrz = { sessionID: "s1", status: "failed", tool: "bash", id: "c_frz",
  input: {}, error: Object.freeze({ message: "Frozen error" }) };
await hooks["tool.execute.after"](errFrz);

const okNext = { sessionID: "s1", status: "completed", tool: "read", id: "c_ok",
  input: {}, result: { content: "file text", metadata: { exit: 0 } } };
await hooks["tool.execute.after"](okNext);

// Non-string, non-array object `result.content` must not be overwritten; hold for next call.
const okObj = { sessionID: "s1", status: "completed", tool: "custom", id: "c_obj",
  input: {}, result: { content: { structured: 1 }, metadata: { exit: 0 } } };
await hooks["tool.execute.after"](okObj);

const okAfterObj = { sessionID: "s1", status: "completed", tool: "read", id: "c_after_obj",
  input: {}, result: { content: "after obj", metadata: { exit: 0 } } };
await hooks["tool.execute.after"](okAfterObj);

// An undelivered redirect from turn 1 must not spill into turn 2.
const errFrz2 = { sessionID: "s1", status: "failed", tool: "bash", id: "c_frz",
  input: {}, error: Object.freeze({ message: "Frozen again" }) };
await hooks["tool.execute.after"](errFrz2);
await push({ type: "session.idle", properties: { sessionID: "s1" } });
await hooks["session.prompt"]({ sessionID: "s1", messageID: "m2", prompt: { text: "p2" } });
const okTurn2 = { sessionID: "s1", status: "completed", tool: "read", id: "c_t2",
  input: {}, result: { content: "clean turn2", metadata: { exit: 0 } } };
await hooks["tool.execute.after"](okTurn2);

teardown();
wake?.();
console.log(JSON.stringify({
  mutError: errMut.error.message,
  frozenError: errFrz.error.message,
  okNextContent: okNext.result.content,
  okObjContent: okObj.result.content,
  okAfterObjContent: okAfterObj.result.content,
  okTurn2Content: okTurn2.result.content,
}));
"""
    got = _run_opencode_v2_script(tmp_path, driver, hook_py)
    assert got["mutError"] == "Edit failed\n\nREDIRECT:c_mut"
    assert got["frozenError"] == "Frozen error"
    assert got["okNextContent"] == "file text\n\nREDIRECT:c_frz"
    assert got["okObjContent"] == {"structured": 1}
    assert got["okAfterObjContent"] == "after obj\n\nREDIRECT:c_obj"
    assert got["okTurn2Content"] == "clean turn2"


def test_opencode_v2_exports_session_before_cleaning_state_on_end(tmp_path):
    """In opencode 2.x's long-lived service, `session.deleted` exports the recorded session
    messages first and clears per-session state afterwards so daemon memory stays bounded."""
    hook_py = (
        "import json, sys\n"
        "p = json.loads(sys.stdin.read())\n"
        "if p.get('hook_event_name') == 'SessionStart':\n"
        "    print(json.dumps({'hookSpecificOutput': {'additionalContext': 'LEARNED MANUAL'}}))\n"
        "else:\n"
        "    print('{}')\n"
    )
    driver = """
const { pathToFileURL } = await import("node:url");
const plugin = (await import(pathToFileURL(process.argv[1]).href)).default;
const work = process.argv[2];
const hooks = {};
const events = [];
let wake;
const baseExitListeners = process.listenerCount("exit");
const teardown = await plugin.setup({
  location: { directory: work },
  session: { hook: async (n, fn) => { hooks["session." + n] = fn; } },
  tool: { hook: async (n, fn) => { hooks["tool." + n] = fn; } },
  event: {
    subscribe: async function* ({ signal }) {
      while (!signal.aborted) {
        if (events.length) { yield events.shift(); continue; }
        await new Promise((r) => { wake = r; });
      }
    },
  },
});
const push = async (ev) => { events.push(ev); wake?.(); await new Promise((r) => setTimeout(r, 25)); };

await hooks["session.prompt"]({ sessionID: "s_del", messageID: "u1", prompt: { text: "fix bug" } });
await push({ type: "session.step.started", properties: {
  sessionID: "s_del", assistantMessageID: "a1", model: { id: "m-test" } } });
await push({ type: "session.tool.input.started", properties: {
  sessionID: "s_del", id: "tc1", name: "bash" } });
await push({ type: "session.tool.input.started", properties: {
  sessionID: "s_del", id: "tc_orphan", name: "leaked_tool" } });
await push({ type: "session.tool.called", properties: {
  sessionID: "s_del", assistantMessageID: "a1", id: "tc1", input: { command: "pytest" } } });
await push({ type: "session.tool.success", properties: {
  sessionID: "s_del", assistantMessageID: "a1", id: "tc1", content: "ok", metadata: { exit: 0 } } });
await push({ type: "session.step.ended", properties: {
  sessionID: "s_del", assistantMessageID: "a1", cost: 0.01, tokens: { input: 10, output: 2 } } });

const sysBefore = [];
hooks["session.context"]({ sessionID: "s_del", system: sysBefore });

await push({ type: "session.deleted", properties: { sessionID: "s_del" } });

const sysAfter = [];
hooks["session.context"]({ sessionID: "s_del", system: sysAfter });

// Reusing the same assistant/call ids in a new session must not hit leftover `steps`/`names`.
await hooks["session.prompt"]({ sessionID: "s_next", messageID: "u2", prompt: { text: "next task" } });
await push({ type: "session.step.started", properties: {
  sessionID: "s_next", assistantMessageID: "a1", model: { id: "m-test" } } });
await push({ type: "session.tool.called", properties: {
  sessionID: "s_next", assistantMessageID: "a1", id: "tc_orphan", input: {} } });
await push({ type: "session.tool.success", properties: {
  sessionID: "s_next", assistantMessageID: "a1", id: "tc_orphan", content: "ok", metadata: { exit: 0 } } });
await push({ type: "session.step.ended", properties: {
  sessionID: "s_next", assistantMessageID: "a1", cost: 0.01, tokens: { input: 10, output: 2 } } });
await push({ type: "session.deleted", properties: { sessionID: "s_next" } });

teardown();
wake?.();
const v2After = process.listenerCount("exit");

// v1 `exit` listener should attach only while sessions are open and detach on close.
const v1 = await plugin.server({ client: { tui: { showToast: async () => {} } }, directory: work });
const v1Before = process.listenerCount("exit");
await v1.event({ event: { type: "session.created", properties: { info: { id: "s_v1" } } } });
const v1During = process.listenerCount("exit");
await v1.event({ event: { type: "session.deleted", properties: { info: { id: "s_v1" } } } });
const v1After = process.listenerCount("exit");

console.log(JSON.stringify({
  sysBefore,
  sysAfter,
  baseExitListeners,
  v2After,
  v1Before,
  v1During,
  v1After,
}));
"""
    got = _run_opencode_v2_script(tmp_path, driver, hook_py)
    assert got["sysBefore"] == [{"type": "text", "text": "LEARNED MANUAL"}]
    assert got["sysAfter"] == []
    assert got["v2After"] == got["baseExitListeners"]
    assert got["v1Before"] == got["baseExitListeners"]
    assert got["v1During"] == got["baseExitListeners"] + 1
    assert got["v1After"] == got["baseExitListeners"]
    exported = json.loads(
        (tmp_path / "te-home" / "opencode-sessions" / "s_del.json").read_text(encoding="utf-8")
    )
    assert exported["info"]["id"] == "s_del"
    assert len(exported["messages"]) == 2
    assert exported["messages"][0]["parts"][0]["text"] == "fix bug"
    assert exported["messages"][1]["parts"][0]["tool"] == "bash"
    assert exported["messages"][1]["parts"][0]["state"]["status"] == "completed"
    next_exported = json.loads(
        (tmp_path / "te-home" / "opencode-sessions" / "s_next.json").read_text(encoding="utf-8")
    )
    assert len(next_exported["messages"]) == 2
    assert next_exported["messages"][1]["parts"][0]["tool"] == ""


def test_opencode_v2_registers_slash_commands_and_returns_cli_output(tmp_path):
    """opencode 2.x's command transform gives the plugin `/tokeneconomizer/<command>`; each
    command runs `te` with the typed arguments and submits its output to the session."""
    hook_py = (
        "import sys\n"
        "if sys.argv[1] == 'cli':\n"
        "    print('CLI:' + '|'.join(sys.argv[2:]))\n"
        "else:\n"
        "    print('{}')\n"
    )
    driver = """
const { pathToFileURL } = await import("node:url");
const plugin = (await import(pathToFileURL(process.argv[1]).href)).default;
const work = process.argv[2];
const defs = {};
const sent = [];
const teardown = await plugin.setup({
  location: { directory: work },
  command: {
    transform: async (cb) => {
      cb({ add: (definition) => { defs[definition.name] = definition; } });
    },
  },
  session: {
    hook: async () => {},
    prompt: async (input) => { sent.push(input); },
  },
  tool: { hook: async () => {} },
  event: {
    subscribe: async function* ({ signal }) {
      while (!signal.aborted) await new Promise((r) => setTimeout(r, 10));
    },
  },
});

await defs["tokeneconomizer/status"].execute({
  sessionID: "s1", prompt: { text: "" }, delivery: "steer",
});
await defs["tokeneconomizer/config"].execute({
  sessionID: "s1", prompt: { text: "set microskills=on" }, delivery: "queue",
});

teardown();
console.log(JSON.stringify({
  names: Object.keys(defs),
  descriptions: Object.values(defs).map((d) => d.description),
  sent,
}));
"""
    got = _run_opencode_v2_script(tmp_path, driver, hook_py)
    assert sorted(got["names"]) == [
        "tokeneconomizer/config",
        "tokeneconomizer/microskills",
        "tokeneconomizer/repos",
        "tokeneconomizer/status",
    ]
    assert all(got["descriptions"])
    assert len(got["sent"]) == 2
    status = got["sent"][0]
    assert status["sessionID"] == "s1"
    assert status["delivery"] == "steer"
    assert "CLI:--host|opencode|--cwd|" in status["text"]
    assert "|--argline|status\n" in status["text"]
    assert "Show this output verbatim" in status["text"]
    config = got["sent"][1]
    assert config["delivery"] == "queue"
    assert "|--argline|config set microskills=on\n" in config["text"]
