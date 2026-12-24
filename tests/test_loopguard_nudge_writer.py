"""The redirect writer's reply reaches the agent only as the structured answer it was asked for.

Free text was injected as it came, so a model declining the request ("I'm not going to write
that redirect...") was put into the agent's context. The writer now asks for
`{"redirect": "..."}`; anything else yields no text, and the guard sends its count template."""
import json

import pytest

from tokeneconomizer.loopguard import judge as loop_judge
from tokeneconomizer.loopguard.rules import nudge_text
from tokeneconomizer.loopguard.turn import TurnGuard
from tokeneconomizer.plugin import judge as plugin_judge, sidecall
from tokeneconomizer.plugin.context import LiveContext
from tokeneconomizer.plugin.hosts import HOSTS

REDIRECT = "Read the failing assertion before editing again."


def _runner(reply):
    return lambda prompt, model="agent": (reply, 80)


@pytest.mark.parametrize("reply", [
    json.dumps({"redirect": REDIRECT}),
    "```json\n" + json.dumps({"redirect": f"  {REDIRECT}\n"}) + "\n```",
    "Here is the redirect:\n" + json.dumps({"redirect": REDIRECT}) + "\nI hope it helps.",
    "Given the ${S} paths: " + json.dumps({"redirect": REDIRECT}),
    "The shape {} you asked for: " + json.dumps({"redirect": REDIRECT}),
    json.dumps({"redirect": REDIRECT}) + "\nNote: I left ${VAR} out.",
    json.dumps({"redirect": REDIRECT}) + "\n" + json.dumps({"redirect": REDIRECT}),
])
def test_a_structured_reply_is_the_redirect(reply):
    out = loop_judge.llm_nudge_writer("turns=30", _runner(reply))
    assert out["text"] == REDIRECT and out["_tokens"] > 0


def test_a_raw_newline_inside_the_string_is_kept():
    reply = '{"redirect": "Stop re-running it.\nRead the test."}'
    out = loop_judge.llm_nudge_writer("turns=30", _runner(reply))
    assert out["text"] == "Stop re-running it.\nRead the test."


@pytest.mark.parametrize("reply", [
    "I'm not going to write that redirect.",
    REDIRECT,
    "{not json}",
    json.dumps([REDIRECT]),
    json.dumps({"reason": "declined"}),
    json.dumps({"redirect": ""}),
    json.dumps({"redirect": "   "}),
    json.dumps({"redirect": None}),
    json.dumps({"redirect": {"text": REDIRECT}}),
    json.dumps({"result": {"redirect": REDIRECT}}),
    'I will not return {"redirect": "<the redirect>"}.',
    'I will not return {"redirect": "..."}.',
])
def test_any_other_reply_gives_no_text_and_is_still_charged(reply):
    out = loop_judge.llm_nudge_writer("turns=30", _runner(reply))
    assert out["text"] == "" and out["_tokens"] > 0


def test_a_refused_redirect_sends_the_template_from_the_background_job(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    ctx = LiveContext.build(host=HOSTS["claude"](), cwd=str(work), env={
        "TOKENECONOMIZER_HOME": str(tmp_path / "te"),
        "GIT_CEILING_DIRECTORIES": str(tmp_path)})
    stuck = json.dumps({"stuck": True, "confidence": 0.9, "reason": "loop"})
    refusal = "I'm not going to write that redirect."
    monkeypatch.setattr(sidecall, "paused", lambda *a, **k: None)
    monkeypatch.setattr(sidecall, "runner_for", lambda host, cfg, role=None:
                        _runner(stuck if role == "judge" else refusal))
    ctx.store.write(plugin_judge.REQUEST.format(sid="s"), {
        "id": "job", "session_id": "s", "digest": "turns=30", "threshold": 0.7})
    verdict = plugin_judge.run_job(ctx, "s", "job")
    assert "_nudge" not in verdict
    (spent,) = ctx.store.read_lines("ledger.jsonl")
    assert spent["overhead"]["spiral_nudge_writer_tokens"] > 0

    guard = TurnGuard(turn_key="s:1")
    guard.judge_pending = {"id": "job", "segment": guard.segment}
    guard._background(plugin_judge.AsyncJudge(ctx, "s", threshold=0.7))("digest")
    assert guard.nudge_body() == nudge_text(guard.st)


def test_a_refused_redirect_sends_the_template_from_a_wired_writer():
    guard = TurnGuard(turn_key="t")
    body = guard.nudge_body(writer=lambda digest: loop_judge.llm_nudge_writer(
        digest, _runner("I'm not going to write that redirect.")))
    assert body == nudge_text(guard.st) and guard.writer_tokens > 0


def test_an_on_device_writer_is_held_to_the_same_shape(monkeypatch):
    from tokeneconomizer.plugin.config import LiveConfig
    schemas = []

    def fm(prompt, schema=None, **k):
        schemas.append(schema)
        return json.dumps({"redirect": REDIRECT}), 0

    monkeypatch.setattr(sidecall, "_macos", lambda: True)
    monkeypatch.setattr(sidecall, "fm_available", lambda cli="fm": True)
    monkeypatch.setattr(sidecall, "fm_call", fm)
    config = LiveConfig(local_model="fm", local_roles=["nudge"])
    run = sidecall.local_runner("nudge", config)
    assert loop_judge.llm_nudge_writer("turns=30", run)["text"] == REDIRECT
    (schema,) = schemas
    assert schema["required"] == ["redirect"]
    assert schema["properties"]["redirect"]["type"] == "string"
