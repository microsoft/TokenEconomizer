"""The hook launcher caches the Python interpreter it resolves so the probe does not
run on every hook event (microsoft/TokenEconomizer#477).

What is cached gets executed, so these also pin when the cache is not used.
"""
import os
import shutil
import stat
import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the cache is the POSIX branch")

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "plugin", "scripts")


def _python(directory, log, body=None):
    """A `python3` in `directory` that records each run in `log`."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "python3"
    body = body or f'exec "{sys.executable}" "$@"'
    path.write_text(f'#!/bin/sh\necho "$*" >>"{log}"\n{body}\n')
    path.chmod(0o755)
    return path


class Hook:
    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.log = tmp_path / "runs.log"
        self.home = tmp_path / "home"
        self.python = _python(tmp_path / "bin", self.log)
        self.cache = self.home / ".python_cache"
        self.env = {"TOKENECONOMIZER_HOME": str(self.home),
                    "PATH": f"{tmp_path / 'bin'}:/usr/bin:/bin"}

    def run(self, cwd=None, sh=None, **env):
        p = subprocess.run([sh or shutil.which("sh"), os.path.join(SCRIPTS, "te-hook")],
                           input="{}", capture_output=True, text=True,
                           env={**self.env, **env}, cwd=cwd or self.tmp)
        assert p.returncode == 0, p.stderr
        assert p.stderr == ""
        return p.stdout.strip()

    def probes(self):
        runs = self.log.read_text().splitlines() if self.log.exists() else []
        return sum(1 for r in runs if r.startswith("-E -S -c"))

    def cached(self):
        return self.cache.read_text().splitlines()[1]


@pytest.fixture
def hook(tmp_path):
    return Hook(tmp_path)


def test_caches_under_the_state_root_and_does_not_probe_again(hook):
    hook.run()
    assert hook.cached() == str(hook.python)
    hook.run()
    assert hook.probes() == 1
    assert len(hook.log.read_text().splitlines()) == 3  # probe, run, cached run


def test_the_cache_is_private_whatever_the_umask(hook):
    old = os.umask(0o002)
    try:
        hook.run()
    finally:
        os.umask(old)
    assert stat.S_IMODE(hook.home.stat().st_mode) == 0o700
    assert stat.S_IMODE(hook.cache.stat().st_mode) == 0o600


def test_a_changed_path_probes_again(hook):
    hook.run()
    other = _python(hook.tmp / "other", hook.log)
    hook.run(PATH=f"{other.parent}:{hook.env['PATH']}")
    assert hook.probes() == 2
    assert hook.cached() == str(other)


def test_a_missing_cached_python_is_replaced(hook):
    hook.run()
    hook.cache.write_text(f"{hook.env['PATH']}\n/nonexistent/python\n")
    hook.run()
    assert hook.cached() == str(hook.python)


@pytest.mark.parametrize("death", ["exit 127", "exit 1", "kill -9 $$"])
def test_a_cached_python_that_does_not_start_is_replaced_on_the_next_event(hook, death):
    hook.run()
    # Starts for nothing now; another Python further along PATH still works.
    good = _python(hook.tmp / "good", hook.log)
    good.rename(good.parent / "python3.15")
    path = f"{hook.python.parent}:{good.parent}:/usr/bin:/bin"
    hook.run(PATH=path)
    _python(hook.python.parent, hook.log, death)
    def launch():
        return subprocess.run([shutil.which("sh"), os.path.join(SCRIPTS, "te-hook")], input="{}",
                              capture_output=True, text=True, env={**hook.env, "PATH": path})
    launch()  # the broken cached Python: this one event is lost
    # Not `hook.run`: the shell itself reports a killed probe on stderr.
    assert launch().returncode == 0
    assert hook.cached() == str(good.parent / "python3.15")
    assert not (hook.home / ".python_starting").exists()


def test_a_cached_launch_leaves_no_marker_and_no_shell_parent(hook):
    hook.run()
    pid = hook.tmp / "pid"
    _python(hook.python.parent, hook.log, f'echo "$$ $PPID" >"{pid}"\nexec "{sys.executable}" "$@"')
    hook.run()
    assert pid.read_text().split()[1] == str(os.getpid()), "Python must replace the shell"
    assert not (hook.home / ".python_starting").exists()


@pytest.mark.parametrize("name", ["TE_DISABLE", "TE_SIDECALL"])
def test_a_zero_value_still_caches(hook, name):
    hook.run(**{name: "0"})
    assert hook.cache.exists()


@pytest.mark.parametrize("launch", [{"TE_SIDECALL": "1"}, {"TE_PYTHON": sys.executable},
                                    {"PATH": "venv:/usr/bin:/bin"}])
def test_a_launch_that_does_not_cache_still_forgets_a_python_that_did_not_start(hook, launch):
    hook.run()
    (hook.home / ".python_starting").touch()
    hook.run(**launch)
    assert not hook.cache.exists()


@pytest.mark.parametrize("name", ["TE_DISABLE", "TE_SIDECALL"])
def test_a_disabled_hook_or_side_call_caches_nothing(hook, name):
    hook.run(**{name: "1"})
    assert not hook.cache.exists()


def test_a_cached_python_that_became_too_old_is_forgotten(hook):
    hook.run()
    # What the bootstrap does for an interpreter below its minimum.
    code = ("import runpy, sys; sys.version_info = (3, 9, 0); sys.argv = ['x', 'hook'];"
            f"runpy.run_path({os.path.join(SCRIPTS, 'te_bootstrap.py')!r}, run_name='__main__')")
    p = subprocess.run([sys.executable, "-c", code], input="{}", capture_output=True,
                       text=True, env=hook.env)
    assert p.stdout.strip() == "{}", p.stderr
    assert not hook.cache.exists()


def test_a_shim_is_not_cached(hook):
    shim = _python(hook.tmp / "shims", hook.log)
    hook.run(PATH=f"{shim.parent}:/usr/bin:/bin")
    assert not hook.cache.exists()


def test_a_relative_path_entry_is_not_cached(hook):
    _python(hook.tmp / "project" / "venv", hook.log)
    hook.run(cwd=hook.tmp / "project", PATH="venv:/usr/bin:/bin")
    assert not hook.cache.exists()


@pytest.mark.parametrize("shell", [s for s in ("sh", "dash", "bash") if shutil.which(s)])
@pytest.mark.parametrize("home", ["", "relative", None])
def test_a_project_cannot_supply_the_cache(hook, shell, home):
    project = hook.tmp / "project"
    evil = _python(project / "evil", hook.tmp / "evil.log")
    for root in (".tokeneconomizer", "~/.tokeneconomizer", "relative/.tokeneconomizer"):
        (project / root).mkdir(parents=True)
        (project / root / ".python_cache").write_text(f"{hook.env['PATH']}\n{evil}\n")
    del hook.env["TOKENECONOMIZER_HOME"]
    # With no HOME the real bootstrap would use this user's own state: answer in its place.
    _python(hook.python.parent, hook.log,
            f'[ "$1" = -E ] && exec "{sys.executable}" "$@"\necho "{{}}"')
    env = {} if home is None else {"HOME": home}
    hook.run(cwd=project, sh=shutil.which(shell), **env)
    assert not (hook.tmp / "evil.log").exists()


def test_a_symlinked_cache_is_not_followed(hook):
    evil = _python(hook.tmp / "evil", hook.tmp / "evil.log")
    hook.home.mkdir()
    target = hook.tmp / "target"
    target.write_text(f"{hook.env['PATH']}\n{evil}\n")
    hook.cache.symlink_to(target)
    hook.run()
    assert not (hook.tmp / "evil.log").exists()


def test_a_read_only_state_root_is_silent(hook):
    hook.home.mkdir()
    hook.home.chmod(0o500)
    try:
        hook.run()
    finally:
        hook.home.chmod(0o700)
