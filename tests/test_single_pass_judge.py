"""Tests for opt-in `loopguard_single_pass` judge+redirect behavior."""
import json

import pytest

from tokeneconomizer.loopguard import judge as loop_judge
from tokeneconomizer.loopguard.turn import TurnGuard
from tokeneconomizer.plugin import cli, judge as plugin_judge, sidecall
from tokeneconomizer.plugin.config import LiveConfig, load_config
from tokeneconomizer.plugin.context import LiveContext
from tokeneconomizer.plugin.hosts import HOSTS


def test_single_pass_prompt_has_one_json_instruction_and_writer_constraints():
    # Base judge prompt remains untouched.
    assert loop_judge.STUCK_JUDGE_SYSTEM.endswith(
        'Return ONLY a JSON object: {"stuck": bool, "confidence": <0.0-1.0>, '
        '"reason": "<short leakage-safe justification>"}.'
    )
    prompt = loop_judge.STUCK_JUDGE_WITH_NUDGE_SYSTEM
    assert prompt.count("Return ONLY a JSON object") == 1
    assert "Do NOT tell it to stop, give up, or reduce effort" in prompt
    assert "name specific line numbers to change" in prompt
    assert "reference any code/identifier you cannot see in the digest" in prompt
    assert '"nudge":' in prompt


def test_single_pass_config_default_env_and_config_show(tmp_path, monkeypatch, capsys):
    cfg = LiveConfig()
    assert cfg.loopguard_single_pass is False

    env_cfg = load_config(str(tmp_path), env={"TE_LOOPGUARD_SINGLE_PASS": "1"})
    assert env_cfg.loopguard_single_pass is True

    monkeypatch.setenv("TOKENECONOMIZER_HOME", str(tmp_path / "te"))
    monkeypatch.setenv("TE_LOOPGUARD_SINGLE_PASS", "true")
    monkeypatch.chdir(tmp_path)
    assert cli.main(["--cwd", str(tmp_path), "config", "show"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["loopguard"]["loopguard_single_pass"] is True
    assert "loopguard_single_pass" not in shown["other"]


def _make_ctx(tmp_path, extra_env=None):
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    env = {
        "TOKENECONOMIZER_HOME": str(tmp_path / "te"),
        "GIT_CEILING_DIRECTORIES": str(tmp_path),
    }
    if extra_env:
        env.update(extra_env)
    return LiveContext.build(host=HOSTS["claude"](), cwd=str(work), env=env)


def test_default_mode_runs_two_calls_without_with_nudge(tmp_path, monkeypatch):
    ctx = _make_ctx(tmp_path)
    assert ctx.config.loopguard_single_pass is False
    seen = []

    def fake_judge_runner(prompt, model="agent"):
        seen.append(("judge", prompt))
        return json.dumps({"stuck": True, "confidence": 0.9, "reason": "looping"}), 120

    def fake_nudge_runner(prompt, model="agent"):
        seen.append(("nudge", prompt))
        return json.dumps({"redirect": "Try inspecting the failing assertion first."}), 80

    monkeypatch.setattr(sidecall, "paused", lambda *a, **k: None)
    monkeypatch.setattr(
        sidecall, "runner_for",
        lambda host, cfg, role=None: fake_judge_runner if role == "judge" else fake_nudge_runner,
    )
    ctx.store.write(plugin_judge.REQUEST.format(sid="s1"), {
        "id": "job1", "session_id": "s1", "digest": "pytest failed 3x", "threshold": 0.7,
    })
    verdict = plugin_judge.run_job(ctx, "s1", "job1")
    assert len(seen) == 2
    assert '"nudge":' not in seen[0][1]
    assert verdict["_nudge"] == "Try inspecting the failing assertion first."


def test_single_pass_enabled_skips_second_call_or_falls_back_when_empty(tmp_path, monkeypatch):
    ctx = _make_ctx(tmp_path, {"TE_LOOPGUARD_SINGLE_PASS": "1"})
    calls = []

    def fake_judge_with_nudge(prompt, model="agent"):
        calls.append(("judge", prompt))
        return json.dumps({
            "stuck": True,
            "confidence": 0.92,
            "reason": "re-editing same file",
            "nudge": "Read the traceback in tests instead of editing pkg.py again.",
        }), 140

    def fail_writer(prompt, model="agent"):
        raise AssertionError("redirect writer should not run when single-pass already returned nudge")

    monkeypatch.setattr(sidecall, "paused", lambda *a, **k: None)
    monkeypatch.setattr(
        sidecall, "runner_for",
        lambda host, cfg, role=None: fake_judge_with_nudge if role == "judge" else fail_writer,
    )
    ctx.store.write(plugin_judge.REQUEST.format(sid="s1"), {
        "id": "job1", "session_id": "s1", "digest": "pytest failed 3x", "threshold": 0.7,
    })
    verdict = plugin_judge.run_job(ctx, "s1", "job1")
    assert len(calls) == 1
    assert '"nudge":' in calls[0][1]
    assert verdict["_nudge"] == "Read the traceback in tests instead of editing pkg.py again."

    # Empty nudge falls back to the writer cleanly.
    fallback_calls = []

    def judge_empty_nudge(prompt, model="agent"):
        fallback_calls.append("judge")
        return json.dumps({
            "stuck": True, "confidence": 0.9, "reason": "loop", "nudge": "",
        }), 110

    def backup_writer(prompt, model="agent"):
        fallback_calls.append("writer")
        return json.dumps({"redirect": "Check fixture setup before running pytest again."}), 70

    monkeypatch.setattr(
        sidecall, "runner_for",
        lambda host, cfg, role=None: judge_empty_nudge if role == "judge" else backup_writer,
    )
    ctx.store.write(plugin_judge.REQUEST.format(sid="s1"), {
        "id": "job2", "session_id": "s1", "digest": "pytest failed 3x", "threshold": 0.7,
    })
    verdict2 = plugin_judge.run_job(ctx, "s1", "job2")
    assert fallback_calls == ["judge", "writer"]
    assert verdict2["_nudge"] == "Check fixture setup before running pytest again."


def test_below_threshold_verdict_drops_nudge_and_leaves_guard_clean(tmp_path, monkeypatch):
    ctx = _make_ctx(tmp_path, {"TE_LOOPGUARD_SINGLE_PASS": "1"})

    def low_conf_judge(prompt, model="agent"):
        return json.dumps({
            "stuck": True,
            "confidence": 0.5,
            "reason": "maybe stuck",
            "nudge": "Should be discarded below threshold.",
        }), 90

    monkeypatch.setattr(sidecall, "paused", lambda *a, **k: None)
    monkeypatch.setattr(
        sidecall, "runner_for",
        lambda host, cfg, role=None: low_conf_judge,
    )
    ctx.store.write(plugin_judge.REQUEST.format(sid="s2"), {
        "id": "job-low", "session_id": "s2", "digest": "pytest failed", "threshold": 0.7,
    })
    verdict = plugin_judge.run_job(ctx, "s2", "job-low")
    assert verdict["stuck"] is True
    assert "_nudge" not in verdict

    guard = TurnGuard(turn_key="s2:1")
    guard.judge_pending = {"id": "job-low", "segment": guard.segment}
    aj = plugin_judge.AsyncJudge(ctx, "s2", threshold=0.7)
    wired = guard._background(aj)("digest")
    assert wired["stuck"] is True
    assert guard.nudge_ready is None


def test_split_local_judge_route_disables_single_pass(tmp_path, monkeypatch):
    ctx = _make_ctx(tmp_path, {"TE_LOOPGUARD_SINGLE_PASS": "1"})
    seen_prompts = []

    def local_judge_runner(prompt, model="agent"):
        seen_prompts.append(prompt)
        return json.dumps({"stuck": True, "confidence": 0.95, "reason": "loop"}), 0

    local_judge_runner.local = "fm"
    local_judge_runner.answered_locally = True

    def cli_writer(prompt, model="agent"):
        return json.dumps({"redirect": "Switch approach and inspect failing test."}), 60

    monkeypatch.setattr(sidecall, "paused", lambda *a, **k: None)
    monkeypatch.setattr(
        sidecall, "runner_for",
        lambda host, cfg, role=None: local_judge_runner if role == "judge" else cli_writer,
    )
    ctx.store.write(plugin_judge.REQUEST.format(sid="s3"), {
        "id": "job-split", "session_id": "s3", "digest": "pytest failed", "threshold": 0.7,
    })
    verdict = plugin_judge.run_job(ctx, "s3", "job-split")
    assert len(seen_prompts) == 1 and '"nudge":' not in seen_prompts[0]
    assert verdict["_nudge"] == "Switch approach and inspect failing test."


def _single_pass_verdict(nudge):
    reply = json.dumps({"stuck": True, "confidence": 0.9, "reason": "loop", "nudge": nudge})
    return loop_judge.llm_stuck_judge("turns=30", lambda prompt, model: (reply, 80),
                                      with_nudge=True)


@pytest.mark.parametrize("nudge", [
    "<redirect or empty>", "...", "   ", None, 5, ["Read the test."], {"text": "Read it."},
])
def test_single_pass_takes_only_a_redirect_string(nudge):
    verdict = _single_pass_verdict(nudge)
    assert verdict["stuck"] is True and "_nudge" not in verdict


def test_single_pass_keeps_a_redirect_without_its_padding():
    assert _single_pass_verdict("  Read the test.\n")["_nudge"] == "Read the test."
