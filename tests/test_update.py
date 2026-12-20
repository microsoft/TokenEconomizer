"""`te update` (issue #410): the managed update path for cloned installs.

Each fixture builds a throwaway origin and clone under tmp_path, so the fast-forward, the
refusals and the launcher refresh all run against real git without touching the person's own
clone. The commands run in-process through `cli.main`, as the `te` launcher does.
"""
import os
import subprocess

from tokeneconomizer.plugin import cli, paths

GIT_ID = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]


def _git(*args, cwd):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True)


def _repo(path):
    """A git repository with one empty commit, ready to be cloned or pushed to.

    The origin of a test clone is non-bare, so it takes the clone's push (`main` checked out);
    `receive.denyCurrentBranch=ignore` keeps git from refusing to update the checked-out branch,
    which does not matter here because nobody reads the origin's work tree."""
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
    subprocess.run(["git", "-C", str(path), "config", "receive.denyCurrentBranch", "ignore"],
                   check=True)
    subprocess.run(["git", "-C", str(path), *GIT_ID, "commit", "-qm", "initial", "--allow-empty"],
                   check=True)
    return path


def _clone_with_plugin(tmp_path, monkeypatch, name="clone"):
    """An origin, a clone of it holding the plugin's layout, and TE_PLUGIN_ROOT set to it.

    Returns (origin, clone). `te update` finds the clone through TE_PLUGIN_ROOT, the same way
    the bootstrap does when a session launches `te`."""
    origin = _repo(tmp_path / "origin")
    clone = tmp_path / name
    subprocess.run(["git", "clone", "-q", str(origin), str(clone)], check=True)
    # The clone's plugin layout: scripts/te must be executable for ensure_launcher.
    scripts = clone / "plugin" / "scripts"
    scripts.mkdir(parents=True)
    (scripts / "te").write_text("#!/bin/sh\nexec true \"$@\"\n")
    os.chmod(scripts / "te", 0o700)
    (scripts / "te_bootstrap.py").write_text("")
    subprocess.run(["git", "-C", str(clone), *GIT_ID, "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(clone), *GIT_ID, "commit", "-qm", "plugin files"], check=True)
    subprocess.run(["git", "-C", str(clone), "push", "-q", "-u", "origin", "main"], check=True)
    monkeypatch.setenv("TE_PLUGIN_ROOT", str(scripts.parent))
    monkeypatch.setenv("TOKENECONOMIZER_HOME", str(tmp_path / "state"))
    return origin, clone


def test_update_fast_forwards_the_clone_and_reports_both_commits(tmp_path, monkeypatch, capsys):
    origin, clone = _clone_with_plugin(tmp_path, monkeypatch)
    before = _git("rev-parse", "HEAD", cwd=clone).stdout.strip()
    # A new commit lands upstream after the clone was made.
    (origin / "new.txt").write_text("more\n")
    subprocess.run(["git", "-C", str(origin), *GIT_ID, "add", "new.txt"], check=True)
    subprocess.run(["git", "-C", str(origin), *GIT_ID, "commit", "-qm", "upstream"], check=True)

    assert cli.main(["--host", "claude", "update"]) == 0
    out = capsys.readouterr().out
    after = _git("rev-parse", "HEAD", cwd=clone).stdout.strip()
    assert after != before
    assert before[:7] in out and after[:7] in out, out


def test_update_says_so_when_the_clone_is_already_current(tmp_path, monkeypatch, capsys):
    _clone_with_plugin(tmp_path, monkeypatch)
    assert cli.main(["--host", "claude", "update"]) == 0
    assert "already up to date" in capsys.readouterr().out


def test_update_refuses_a_dirty_clone(tmp_path, monkeypatch, capsys):
    _clone_with_plugin(tmp_path, monkeypatch)
    (tmp_path / "clone" / "scratch.txt").write_text("uncommitted\n")
    assert cli.main(["--host", "claude", "update"]) == 1
    assert "local changes" in capsys.readouterr().out


def test_update_refuses_a_clone_that_is_not_a_git_checkout(tmp_path, monkeypatch, capsys):
    import shutil
    _clone_with_plugin(tmp_path, monkeypatch)
    shutil.rmtree(tmp_path / "clone" / ".git")
    assert cli.main(["--host", "claude", "update"]) == 1
    assert "not a git checkout" in capsys.readouterr().out


def test_update_reports_a_failed_pull(tmp_path, monkeypatch, capsys):
    origin, clone = _clone_with_plugin(tmp_path, monkeypatch)
    # Diverge: a commit here and one upstream, so --ff-only cannot fast-forward.
    (origin / "upstream.txt").write_text("theirs\n")
    subprocess.run(["git", "-C", str(origin), *GIT_ID, "add", "upstream.txt"], check=True)
    subprocess.run(["git", "-C", str(origin), *GIT_ID, "commit", "-qm", "upstream"], check=True)
    (clone / "here.txt").write_text("ours\n")
    subprocess.run(["git", "-C", str(clone), *GIT_ID, "add", "here.txt"], check=True)
    subprocess.run(["git", "-C", str(clone), *GIT_ID, "commit", "-qm", "here"], check=True)

    assert cli.main(["--host", "claude", "update"]) == 1
    assert "pull --ff-only failed" in capsys.readouterr().out


def test_update_refreshes_the_windows_launchers(tmp_path, monkeypatch, capsys):
    origin, clone = _clone_with_plugin(tmp_path, monkeypatch)
    monkeypatch.setattr(paths, "_WINDOWS", True)
    launcher = paths.launcher_path()
    assert not os.path.exists(launcher)
    assert cli.main(["--host", "claude", "update"]) == 0
    assert os.access(launcher, os.X_OK)
    assert os.path.isfile(launcher + ".json")
    assert "launchers refreshed." in capsys.readouterr().out


def test_checkout_prefers_the_environment_and_falls_back_to_the_package(tmp_path, monkeypatch):
    # Stand in for the installed package's own location first: without it, the fallback below
    # would find this repository.
    monkeypatch.setattr(cli, "__file__", str(tmp_path / "nope" / "tokeneconomizer" / "plugin" / "cli.py"))
    monkeypatch.setenv("TE_PLUGIN_ROOT", str(tmp_path / "plugin"))
    assert cli._checkout() is None          # nothing there yet
    (tmp_path / "plugin" / "scripts").mkdir(parents=True)
    (tmp_path / "plugin" / "scripts" / "te_bootstrap.py").write_text("")
    assert cli._checkout() == str(tmp_path)  # the clone TE_PLUGIN_ROOT names
    monkeypatch.delenv("TE_PLUGIN_ROOT")
    # Without the environment, the package's own location says the clone; a pip-installed copy
    # has none beside it, and then `te update` says so.
    monkeypatch.setattr(cli, "__file__", str(tmp_path / "tk" / "tokeneconomizer" / "plugin" / "cli.py"))
    assert cli._checkout() is None
    (tmp_path / "tk" / "plugin" / "scripts").mkdir(parents=True)
    (tmp_path / "tk" / "plugin" / "scripts" / "te_bootstrap.py").write_text("")
    assert cli._checkout() == str(tmp_path / "tk")