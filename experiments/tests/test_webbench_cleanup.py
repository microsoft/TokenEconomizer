"""Web-Bench startup cleanup after crashes and during overlapping launches."""

import json
import multiprocessing
import os
import shlex
import signal
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path

import pytest

from te_harness import webbench


_RTK_WORKER = """
import json
import shlex
import subprocess
import sys
import time
from pathlib import Path

from te_bench.baselines.rtk import RtkScaffold
from te_harness.webbench import WebBenchRunner

run_dir = Path(sys.argv[1])
workspace = run_dir / 'workspace'
workspace.mkdir(parents=True)
runner = object.__new__(WebBenchRunner)
runner.scaffold = RtkScaffold()
home = runner.agent_home(str(run_dir))
make_context = runner._scaffold_context
popen = subprocess.Popen
keeper = None

def capture_keeper(args, *pos, **kwargs):
    global keeper
    process = popen(args, *pos, **kwargs)
    if args[1:3] == ['-I', '-c']:
        keeper = process.pid
    return process

subprocess.Popen = capture_keeper

def pause_at_merge(*args):
    context = make_context(*args)
    execute = context.exec_

    def observe(command, *, timeout=300, env=None):
        parts = shlex.split(command)
        if parts[0] == 'python3' and Path(parts[1]).name == 'merge.py':
            helper = Path(parts[1])
            assert helper.is_file() and keeper is not None
            ready = run_dir / 'ready.tmp'
            ready.write_text(json.dumps({'keeper': keeper, 'path': str(helper.parent)}))
            ready.rename(run_dir / 'ready.json')
            deadline = time.monotonic() + 30
            while not (run_dir / 'release').exists():
                assert time.monotonic() < deadline
                time.sleep(0.01)
        return execute(command, timeout=timeout, env=env)

    context.exec_ = observe
    return context

runner._scaffold_context = pause_at_merge
notes = runner._apply_scaffold(str(workspace), home, {'instance_id': run_dir.name}, str(run_dir))
assert notes['rtk_installed'] and notes['rtk_hook_registered'], notes
assert notes['rtk_hook_exec_ok'] and notes['rtk_hook_rewrites'], notes
"""


def _read_ready(run_dir, worker):
    ready = run_dir / "ready.json"
    deadline = time.monotonic() + 10
    while not ready.exists() and worker.poll() is None and time.monotonic() < deadline:
        time.sleep(0.01)
    assert ready.exists() and worker.poll() is None
    details = json.loads(ready.read_text())
    return details["keeper"], Path(details["path"])


def _wait_for_keeper_to_stop(pid):
    status_file = Path(f"/proc/{pid}/status")
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            state = next(line for line in status_file.read_text().splitlines()
                         if line.startswith("State:")).split()[1]
        except FileNotFoundError:
            return
        if state == "Z":
            return
        time.sleep(0.01)
    pytest.fail(f"keeper {pid} did not stop")


def _start_webbench(results):
    runner = object.__new__(webbench.WebBenchRunner)
    runner.repo = str(results.parent)
    runner.retry = 0
    runner.node = "node"
    runner.task_timeout = 30
    runner.max_workers = 1
    runner._session = None
    runner.begin_stream([], results_root=results, repo="calculator")


@pytest.mark.skipif(sys.platform != "linux", reason="requires Linux process and file locks")
def test_webbench_startup_recovers_after_task_and_keeper_die(tmp_path, monkeypatch):
    cache = os.environ.get("TE_SCAFFOLD_CACHE")
    if not cache or not os.access(Path(cache) / "bin/rtk", os.X_OK):
        pytest.skip("requires a staged RTK binary in TE_SCAFFOLD_CACHE")
    results = tmp_path / "results"
    (tmp_path / "projects/calculator").mkdir(parents=True)
    monkeypatch.setattr(webbench, "_EvalSession", lambda *args, **kwargs: None)

    env = dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path))
    for key in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"):
        env.pop(key, None)
    with ExitStack() as stack:
        workers = {}
        for lane in ("failed", "active"):
            child = stack.enter_context(subprocess.Popen(
                [sys.executable, "-c", _RTK_WORKER, str(results / lane)],
                env=env, start_new_session=True,
            ))
            stack.callback(lambda proc=child: proc.kill() if proc.poll() is None else None)
            workers[lane] = child
        failed_keeper, failed_dir = _read_ready(results / "failed", workers["failed"])
        _, active_dir = _read_ready(results / "active", workers["active"])
        assert failed_dir != active_dir
        assert all((path / "merge.py").is_file() for path in (failed_dir, active_dir))

        os.kill(failed_keeper, signal.SIGKILL)
        _wait_for_keeper_to_stop(failed_keeper)
        _start_webbench(results)
        assert (failed_dir / "merge.py").is_file(), "task still holds the lock"

        workers["failed"].kill()
        assert workers["failed"].wait(timeout=5) == -signal.SIGKILL
        assert failed_dir.is_dir(), "both owners died before cleaning up"
        legacy = results / "failed/scaffold-merge-legacy"
        legacy.mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "merge.py").write_text("leave this file alone")
        link = results / "failed/scaffold-merge-locked-link"
        link.symlink_to(outside, target_is_directory=True)
        _start_webbench(results)
        assert not failed_dir.exists()
        assert (active_dir / "merge.py").is_file()
        assert legacy.is_dir() and link.is_symlink() and (outside / "merge.py").is_file()

        (results / "active/release").touch()
        assert workers["active"].wait(timeout=10) == 0
        assert not active_dir.exists()


@pytest.mark.skipif(sys.platform != "linux", reason="requires Linux process and file locks")
def test_webbench_concurrent_startups_preserve_active_merge(tmp_path, monkeypatch):
    results = tmp_path / "results"
    (tmp_path / "projects/calculator").mkdir(parents=True)
    monkeypatch.setattr(webbench, "_EvalSession", lambda *args, **kwargs: None)
    processes = multiprocessing.get_context("fork")
    active_ready = tmp_path / "active-ready"
    first_holds_lock = tmp_path / "first-holds-lock"
    release_first = tmp_path / "release-first"
    release_active = tmp_path / "release-active"

    def wait_for(path):
        deadline = time.monotonic() + 10
        while not path.exists():
            assert time.monotonic() < deadline, f"timed out waiting for {path.name}"
            time.sleep(0.01)

    def pause_active_merge():
        run = results / "active"
        run.mkdir()
        runner = object.__new__(webbench.WebBenchRunner)
        context = runner._scaffold_context(str(run), str(run), {}, str(run))
        execute = context.exec_

        def wait_then_execute(command, *, timeout):
            helper = Path(shlex.split(command)[1])
            assert helper.is_file()
            marker = active_ready.with_suffix(".tmp")
            marker.write_text(str(helper.parent))
            marker.rename(active_ready)
            wait_for(release_active)
            assert helper.is_file()
            return execute(command, timeout=timeout)

        context.exec_ = wait_then_execute
        settings = run / "settings.json"
        assert context.merge_json_file(str(settings), {"active": True})
        assert json.loads(settings.read_text()) == {"active": True}

    def orphan(label):
        path = results / label / f"scaffold-merge-locked-{label}"
        path.mkdir(parents=True)
        (path / "merge.py").touch()
        return path

    stale_first = orphan("stale-first")

    def pause_first_cleanup():
        rmdir = os.rmdir

        def pause_for_second(name, *, dir_fd=None):
            if name == stale_first.name:
                first_holds_lock.touch()
                wait_for(release_first)
            return rmdir(name, dir_fd=dir_fd)

        os.rmdir = pause_for_second
        try:
            _start_webbench(results)
        finally:
            os.rmdir = rmdir

    workers = []

    def start(target, *args):
        worker = processes.Process(target=target, args=args)
        worker.start()
        workers.append(worker)
        return worker

    def finish(worker):
        worker.join(timeout=10)
        assert worker.exitcode == 0

    try:
        active = start(pause_active_merge)
        wait_for(active_ready)
        active_dir = Path(active_ready.read_text())
        first = start(pause_first_cleanup)
        wait_for(first_holds_lock)
        stale_second = orphan("stale-second")

        finish(start(_start_webbench, results))
        assert first.is_alive() and stale_first.is_dir()
        assert not stale_second.exists()
        assert (active_dir / "merge.py").is_file()

        release_first.touch()
        finish(first)
        assert not stale_first.exists()
        assert (active_dir / "merge.py").is_file()

        release_active.touch()
        finish(active)
        assert not active_dir.exists()
    finally:
        release_first.touch()
        release_active.touch()
        for worker in workers:
            if worker.is_alive():
                worker.kill()
            worker.join(timeout=5)
