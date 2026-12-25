"""A resumed Codex thread may switch model; token_count reports cumulative usage for both."""
import json

import pytest

from tokeneconomizer import trace
from tokeneconomizer.plugin import accounting


def _model(name):
    return {"type": "turn_context", "payload": {"model": name}}


def _count(inp, cached, output, total=None):
    counts = {"input_tokens": inp, "cached_input_tokens": cached, "output_tokens": output,
              "reasoning_output_tokens": 0, "total_tokens": inp + output if total is None else total}
    return {"type": "event_msg", "payload": {"type": "token_count", "info": {
        "total_token_usage": counts}}}


def _usage(tmp_path, events):
    path = tmp_path / "rollout.jsonl"
    path.write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")
    return trace.codex_session_usage(str(path))


def test_resuming_with_a_different_model_prices_only_new_tokens_on_it(tmp_path):
    # Counts from two calls made by codex-cli 0.180.0, the second via exec resume -m gpt-5.4.
    u = _usage(tmp_path, [_model("gpt-5.3-codex"), _count(1000, 800, 200),
                          _model("gpt-5.4"), _count(3000, 1800, 300)])
    assert (u["input_tokens"], u["cache_read_input_tokens"], u["output_tokens"]) == (1200, 1800, 300)
    assert (u["model"], u["requests"]) == ("gpt-5.4", 2)
    assert accounting.effective(u) == (pytest.approx(1877.68 + 1700), "model")


def test_a_replayed_total_and_a_context_reset_do_not_move_tokens_between_models(tmp_path):
    first = _count(1000, 800, 200)
    u = _usage(tmp_path, [_model("gpt-5.3-codex"), first, _model("gpt-5.4"), first,
                          _count(0, 0, 0, total=272000), _count(2000, 1000, 100, total=274100)])
    assert u["requests"] == 2
    assert u["by_model"]["gpt-5.4"]["cache_read_input_tokens"] == 1000
    assert accounting.effective(u) == (pytest.approx(3577.68), "model")


def test_switching_to_a_known_model_does_not_hide_an_earlier_unpriced_one(tmp_path):
    u = _usage(tmp_path, [_model("custom-model"), _count(1000, 800, 200),
                          _model("gpt-5.4"), _count(1000, 800, 200)])
    assert u["requests"] == 1 and u["model"] == "gpt-5.4"
    assert accounting.effective(u)[1] == "fallback"
