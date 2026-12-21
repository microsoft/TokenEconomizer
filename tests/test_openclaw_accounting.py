"""Token accounting and read-only previews for one OpenClaw scope."""
import hashlib
import io
import json
import sys

import pytest

from tokeneconomizer.plugin import cli, hook, openclaw_accounting as stats, openclaw_catalog


def digest(value):
    encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def event(kind="usage", number=0, **extra):
    return dict(op="metrics", scope=digest([None, None, "reader"]), run=digest("run"),
                id=digest(number), kind=kind, **extra)


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("TOKENECONOMIZER_HOME", str(tmp_path))
    for key in ("OPENCLAW_STATE_DIR", "OPENCLAW_PROFILE", "TE_DISABLE", "TE_TOOLPRUNE",
                "TE_TOOLPRUNE_PROTECT", "TE_TOOLPRUNE_SESSIONS"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(cli, "_recent_host", lambda _: pytest.fail("unexpected host lookup"))
    path = tmp_path / "openclaw" / "observations.json"
    path.parent.mkdir()
    return path


def test_usage_partial_reports_replay_and_privacy(state, capsys):
    row = {"calls": 1, "invalid": 1}
    full = event(usage=dict(input=31, output=7, cacheRead=3, cacheWrite=0, content="private"),
                 model="private")
    assert stats.record(row, full)
    assert not stats.record(row, full)
    assert stats.record(row, event(number=1, usage=dict(input=9)))
    assert stats.record(row, event(number=2))
    for kind in ("block", "correct", "defer", "hint"):
        assert stats.record(row, event(kind))
        assert not stats.record(row, event(kind))
    assert "private" not in json.dumps(row)
    state.write_text(json.dumps({full["scope"]: row}))
    before = state.read_bytes()
    assert cli.main(["openclaw", "--agent", "reader", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["outputs"] == 3
    assert data["tokens"] == {"input": {"total": 40, "reported": 2},
                              "output": {"total": 7, "reported": 1},
                              "cacheRead": {"total": 3, "reported": 1},
                              "cacheWrite": {"total": 0, "reported": 1}}
    assert data["interventions"] == {"block": 1, "correct": 1, "defer": 1, "hint": 1}
    assert data["tools"]["invalid"] == 1
    assert "seen" not in json.dumps(data)
    assert cli.main(["openclaw", "--agent", "reader"]) == 0
    text = capsys.readouterr().out
    assert "40 (2/3)" in text and "corrections=1" in text
    assert state.read_bytes() == before


def test_mixed_batches_keep_tool_counts_separate(state):
    usage = event(usage={"output": 2})
    call = dict(scope=usage["scope"], run=usage["run"], tool=digest("tool"), shape=digest([]),
                call=digest("call"), kind="ok", route="direct")
    batch = {"op": "observe", "events": [usage, call, usage, event("hint"), event("bad-kind")]}
    env = {"TOKENECONOMIZER_HOME": str(state.parent.parent)}
    assert hook.run(batch, env, "openclaw")["observed"] == 3
    assert hook.run(batch, env, "openclaw")["observed"] == 0
    data = stats.status("reader", None, None)
    assert data["tools"]["calls"] == data["outputs"] == data["interventions"]["hint"] == 1
    assert data["tokens"]["output"] == {"total": 2, "reported": 1}


def test_bad_event_does_not_consume_space_and_seen_ids_are_bounded(monkeypatch):
    row = {}
    for value in (True, -1, 0.1, 2 ** 53, "private-input"):
        assert not stats.record(row, event(usage={"input": value}))
    for key in ("run", "id", "scope", "kind", "usage"):
        assert not stats.record(row, dict(event(), **{key: "private-input"}))
    assert not row
    monkeypatch.setattr(stats, "MAX_RECENT", 2)
    for n in range(4):
        assert stats.record(row, event(number=n))
    assert len(row["metrics"]["seen"]) == 2 and row["metrics"]["usage"] == 4


def test_legacy_counts_are_scoped_by_exact_profile_state_and_agent(state, monkeypatch, capsys):
    scope = digest(["/test/ü", "work", "reader"])
    state.write_text(json.dumps({scope: {"calls": 12, "ok": 8, "recent": ["private"]},
                                 digest([None, None, "reader"]): {"calls": 900}}))
    monkeypatch.setenv("OPENCLAW_STATE_DIR", "/test/ü")
    monkeypatch.setenv("OPENCLAW_PROFILE", "work")
    args = ["openclaw", "--agent", "reader"]
    assert cli.main(args) == 0
    text = capsys.readouterr().out
    assert "calls=12" in text and "no intervention" in text
    assert "900" not in text and "private" not in text
    assert cli.main(args + ["--profile", "other"]) == 1
    assert cli.main(args + ["--state-dir", "/missing"]) == 1
    assert cli.main(args + ["--agent", "second"]) == 2
    assert cli.main(["openclaw", "--agent", "*"]) == 2
    assert not capsys.readouterr().out


def test_preview_only_for_supplied_eligible_tools_without_state_writes(state, monkeypatch, capsys):
    names = ["fresh", "used", "unused", "protected", "read"]
    row = {}
    for i in range(5):
        assert openclaw_catalog.finish(row, {"run": digest(i), "session": digest(i),
                                             "catalog": names[1:], "used": [digest("used")]})
    state.write_text(json.dumps({event()["scope"]: row}))
    catalog = state.parent.parent / "catalog.json"
    catalog.write_text(json.dumps(names))
    before = state.read_bytes()
    monkeypatch.setenv("TE_TOOLPRUNE", "propose")
    monkeypatch.setenv("TE_TOOLPRUNE_PROTECT", "protected")
    args = ["openclaw", "--agent", "reader", "--catalog"]
    assert cli.main(args + [str(catalog), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["preview"] == {
        "enabled": True, "eligible": 5, "proposed": 1, "names": ["unused"]}
    monkeypatch.setattr(sys, "stdin", io.StringIO('["unused", "unused", "used"]'))
    assert cli.main(args + ["-"]) == 0
    text = capsys.readouterr().out
    assert "1 of 2 tools proposed" in text and "No changes applied" in text
    monkeypatch.setenv("TE_TOOLPRUNE", "off")
    assert cli.main(args + [str(catalog), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["preview"] == {
        "enabled": False, "eligible": 5, "proposed": 0, "names": []}
    assert list(state.parent.iterdir()) == [state]
    assert state.read_bytes() == before
    for invalid in ("not json", "{}", json.dumps(["private\nvalue"])):
        monkeypatch.setattr(sys, "stdin", io.StringIO(invalid))
        assert cli.main(args + ["-"]) == 2
    captured = capsys.readouterr()
    assert not captured.out and "private" not in captured.err


def test_duration_by_outcome_counts_zero_but_not_missing_or_replayed_runs(state, capsys):
    env = {"TOKENECONOMIZER_HOME": str(state.parent.parent)}
    first = event("duration", durationMs=0, success=True)
    retry = dict(first, id=digest("duplicate"), durationMs=999)
    second = dict(first, run=digest("next"), durationMs=13)
    failed = dict(first, run=digest("failed"), success=False, durationMs=200)
    other = dict(first, scope=digest([None, None, "other"]), durationMs=400)
    batch = {"op": "observe", "events": [first, retry, second, failed, other]}
    assert hook.run(batch, env, "openclaw")["observed"] == 4
    assert hook.run(batch, env, "openclaw")["observed"] == 0
    assert cli.main(["openclaw", "--agent", "reader", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["durationMs"] == {
        "success": {"reported": 2, "total": 13, "mean": 6.5},
        "failed": {"reported": 1, "total": 200, "mean": 200},
    }
    assert data["tools"]["calls"] == data["outputs"] == 0
    assert stats.status("other", None, None)["durationMs"]["failed"]["mean"] is None
    assert cli.main(["openclaw", "--agent", "reader"]) == 0
    assert "6.5 ms" in capsys.readouterr().out


def test_bad_duration_cannot_create_samples_or_consume_replay_ids():
    row = {}
    for value in (True, -1, 0.1, 2 ** 53, "private-input", None):
        assert not stats.record(row, event("duration", durationMs=value, success=True))
    assert not stats.record(row, event("duration", durationMs=1, success=1))
    assert not stats.record(row, event("duration", success=True))
    assert not row


def test_passive_failures_track_retries_and_recoveries_without_teaching(state):
    env = {"TOKENECONOMIZER_HOME": str(state.parent.parent)}

    def passive(run, call, kind, tool="read"):
        return dict(scope=event()["scope"], run=digest(run), tool=digest(tool), call=digest(call),
                    kind=kind, route="direct", passive=True)

    for run in range(5):
        fail = passive(run, 0, "invalid")
        calls = [fail, fail, passive(run, 1, "invalid"), passive(run, 2, "unknown"),
                 passive(run, 3, "ok", "other"), passive(run, 4, "ok")]
        assert hook.run({"op": "observe", "events": calls}, env, "openclaw")["observed"] == 5
    agent = json.loads(state.read_text())[event()["scope"]]
    assert "tools" not in agent and digest("read") not in state.read_text()
    assert "exposure" not in agent and "patterns" not in state.read_text()
    data = stats.status("reader", None, None)
    assert data["tools"]["calls"] == 25
    assert data["tools"]["repeats"] == data["tools"]["recoveries"] == 5
    assert data["tools"]["learned"] == data["tools"]["matches"] == 0
    assert data["durationMs"]["success"]["mean"] is None
    assert list(state.parent.glob("*.json")) == [state]


def test_passive_failures_cannot_train_active_rules_when_mode_changes(state):
    env = {"TOKENECONOMIZER_HOME": str(state.parent.parent)}
    for run in range(5):
        common = dict(scope=event()["scope"], run=digest(run), tool=digest("tool"), route="direct")
        before = dict(common, call=digest(1), kind="invalid", passive=True, shape="private-input")
        after = dict(common, call=digest(2), kind="ok", shape=digest("good"))
        assert hook.run({"op": "observe", "events": [before, after]}, env, "openclaw")["observed"] == 2
    data = stats.status("reader", None, None)
    assert data["tools"]["calls"] == 10 and data["tools"]["recoveries"] == 0
    assert data["tools"]["learned"] == 0
    assert "private-input" not in state.read_text()


def test_only_auto_mode_can_opt_into_placement_with_empty_deferrals(state):
    env = {"TOKENECONOMIZER_HOME": str(state.parent.parent), "TE_TOOLPRUNE": "auto"}
    payload = dict(op="defer", scope=digest(1), run=digest(2), session=digest(3), catalog=["read"])
    assert hook.run(payload, env, "openclaw") == {"defer": [], "placement": True}
    assert hook.run(dict(payload, catalog=[]), env, "openclaw") == {"defer": [], "placement": True}
    disabled = {"defer": [], "placement": False}
    for overrides in ({"TE_SHADOW": "1"}, {"TE_TOOLPRUNE": "off"}, {"TE_TOOLPRUNE": "propose"}):
        assert hook.run(payload, dict(env, **overrides), "openclaw") == disabled
    assert hook.run(dict(payload, catalog=["bad name"]), env, "openclaw") == disabled


def test_sixteen_agents_share_one_store_without_cross_counting_or_eviction(state):
    env = {"TOKENECONOMIZER_HOME": str(state.parent.parent)}
    agents = [f"agent-{i}" for i in range(16)]
    events = []
    for i, name in enumerate(agents):
        scope = digest([None, None, name])
        call = dict(scope=scope, run=digest("run"), tool=digest("tool"), call=digest("call"),
                    kind="invalid", route="direct")
        if i % 2:
            call["passive"] = True
        else:
            call["shape"] = digest("shape")
        events.extend([dict(event(usage={"input": i}), scope=scope),
                       dict(event("duration", durationMs=i + 1, success=True), scope=scope),
                       call, dict(call, call=digest("retry"))])
    batch = {"op": "observe", "events": events}
    assert hook.run(batch, env, "openclaw")["observed"] == 64
    assert hook.run(batch, env, "openclaw")["observed"] == 0
    assert len(json.loads(state.read_text())) == 16
    for i, name in enumerate(agents):
        report = stats.status(name, None, None)
        assert report["tools"]["invalid"] == 2 and report["tools"]["repeats"] == 1
        assert report["tokens"]["input"] == {"total": i, "reported": 1}
        assert report["durationMs"]["success"]["mean"] == i + 1
