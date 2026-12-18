"""A detached job starts even when the checkout it was spawned for is already gone.

Review tools and agent runners make short-lived copies and delete them as soon as the session
ends; a hook's spawn then had a missing working directory, which Windows refuses with
WinError 267 (`NotADirectoryError`) and POSIX with `FileNotFoundError`, so the session was
never folded.
"""
import os
import shutil

from tokeneconomizer.plugin import hosts, winspawn
from tokeneconomizer.plugin import context as context_mod
from tokeneconomizer.plugin.context import LiveContext


def _ctx(tmp_path):
    repo = tmp_path / "copy"
    repo.mkdir()
    env = dict(os.environ, TOKENECONOMIZER_HOME=str(tmp_path / "te"))
    return LiveContext.build(hosts.detect({}, hint="claude"), str(repo), env), repo


def _capture(monkeypatch):
    seen = []
    monkeypatch.setattr(context_mod.subprocess, "Popen",
                        lambda cmd, **kw: seen.append(kw["cwd"]))
    monkeypatch.setattr(winspawn, "spawn", lambda cmd, cwd, env, log: seen.append(cwd) or True)
    return seen


def test_a_deleted_checkout_spawns_from_the_store(monkeypatch, tmp_path):
    ctx, repo = _ctx(tmp_path)
    shutil.rmtree(repo)
    seen = _capture(monkeypatch)
    assert ctx.spawn(["status"], "job.log")
    assert seen == [ctx.store.base]
    assert os.path.isdir(seen[0])


def test_a_live_checkout_spawns_from_the_checkout(monkeypatch, tmp_path):
    ctx, repo = _ctx(tmp_path)
    seen = _capture(monkeypatch)
    assert ctx.spawn(["status"], "job.log")
    assert seen == [ctx.repo.root]
