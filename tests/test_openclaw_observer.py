"""Replay digest-only observations through the same host dispatcher as the gateway."""
import hashlib
import json

import pytest

from tokeneconomizer.plugin import hook, openclaw


def digest(value):
    return hashlib.sha256(str(value).encode()).hexdigest()


def event(call, kind="ok", *, run=1, tool="read", scope="agent", shape="good", route="direct"):
    return dict(scope=digest(scope), run=digest(run), tool=digest(tool), call=digest(call),
                shape=digest(shape), route=route, kind=kind)


def observe(home, *events):
    return hook.run({"op": "observe", "events": list(events)},
                    {"TOKENECONOMIZER_HOME": str(home)}, host_hint="openclaw")


def state(home, scope="agent"):
    path = home / "openclaw" / "observations.json"
    return json.loads(path.read_text(encoding="utf-8"))[digest(scope)]


def test_retries_recovery_and_dedup_across_batches(tmp_path):
    first = event(1, "invalid", route="dispatch")
    assert observe(tmp_path, first, first, event(2, "invalid")) == {"observed": 2}
    assert observe(tmp_path, first, event(3, "error"), event(4, tool="other"),
                   event(1, run=2), event(1, scope="other"), event(5), event(6)) == {"observed": 6}
    counts = state(tmp_path)
    assert counts["calls"] == 7 and counts["direct"] == 6 and counts["dispatch"] == 1
    assert counts["ok"] == 4 and counts["invalid"] == 2 and counts["error"] == 1
    assert counts["repeats"] == counts["recoveries"] == 1
    assert counts["tools"][digest("read")]["calls"] == 6
    assert counts["tools"][digest("other")]["recoveries"] == 0
    assert state(tmp_path, "other")["calls"] == 1


@pytest.mark.parametrize("kind", ["invalid", "unknown"])
def test_only_separate_runs_teach_a_pattern_and_only_later_failures_match(tmp_path, kind):
    def pair(run, i):
        return [event(i, kind, run=run, shape="bad"), event(i + 1, run=run)]
    observe(tmp_path, *[e for i in range(0, 10, 2) for e in pair(1, i)])
    observe(tmp_path, *pair(2, 0), *pair(3, 0))
    assert state(tmp_path)["learned"] == 0
    observe(tmp_path, *pair(4, 0))
    counts = state(tmp_path)
    assert counts["learned"] == 1 and counts["matches"] == 0
    observe(tmp_path, event(1, kind, run=5, shape="bad"), event(2, kind, run=5),
            event(3, kind, run=5, shape="bad", tool="other"))
    counts = state(tmp_path)
    assert counts["matches"] == counts["tools"][digest("read")]["matches"] == 1
    assert not (tmp_path / "openclaw" / "corrections.json").exists()


def test_same_shape_transient_failure_and_cross_run_success_are_not_repairs(tmp_path):
    for run in range(5):
        observe(tmp_path, event(1, "invalid", run=run), event(2, run=run),
                event(3, "error", run=run, shape="other"), event(4, run=run),
                event(5, "invalid", run=run, shape="bad"), event(6, run=10 + run))
    counts = state(tmp_path)
    assert counts["recoveries"] == 10 and counts["learned"] == 0


def test_rejects_bad_batches_without_persisting_host_input(tmp_path):
    for key in ("run", "scope", "call", "tool", "shape", "kind", "route"):
        assert observe(tmp_path, event(0), dict(event(1), **{key: "raw-input"})) == {}
    assert observe(tmp_path, *[event(n) for n in range(65)]) == {}
    assert not (tmp_path / "openclaw" / "observations.json").exists()
    assert observe(tmp_path, dict(event(0), extra="raw-input")) == {"observed": 1}
    assert "raw-input" not in json.dumps(state(tmp_path))


def test_history_and_bucket_limits(tmp_path, monkeypatch):
    for key in ("MAX_SCOPES", "MAX_TOOLS", "MAX_RECENT", "MAX_PATTERNS"):
        monkeypatch.setattr(openclaw, key, 2)
    for i in range(5):
        observe(tmp_path, event(0, "invalid", shape=i, run=i), event(1, run=i))
    counts = state(tmp_path)
    assert len(counts["seen"]) == len(counts["recent"]) == 2
    assert len(counts["tools"][digest("read")]["patterns"]) == 2
    observe(tmp_path, *[event(2, "error", tool=i, run=i) for i in range(5)])
    assert len(state(tmp_path)["tools"]) == 2
    observe(tmp_path, *[event(1, scope=i) for i in range(5)])
    assert len(json.loads((tmp_path / "openclaw" / "observations.json").read_text(
        encoding="utf-8"))) == 2


def test_one_success_recovers_both_id_and_argument_rejections(tmp_path):
    for run in range(4):
        observe(tmp_path, event(1, "unknown", run=run, shape="hybrid"),
                event(2, "invalid", run=run, shape="old"),
                event(3, "invalid", run=run, shape="aliases"))
        observe(tmp_path, event(4, run=run))
    counts = state(tmp_path)
    assert counts["recoveries"] == 4 and counts["learned"] == 2
    observe(tmp_path, event(5, "invalid", run=3, shape="aliases"),
            event(6, "unknown", run=0, shape="hybrid"),
            event(7, "invalid", run=4, shape="old"))
    assert state(tmp_path)["matches"] == 0
    observe(tmp_path, event(8, "unknown", run=4, shape="hybrid"),
            event(9, "invalid", run=4, shape="aliases"), event(10, run=4))
    counts = state(tmp_path)
    assert counts["matches"] == 2 and counts["recoveries"] == 5
