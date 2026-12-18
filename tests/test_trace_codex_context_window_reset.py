"""A Codex session that overflowed its context window keeps the usage it had before.

When a turn fails with "context window exceeded", Codex sets the session's running totals to the
window's size and every count to 0 (`TokenUsageInfo::fill_to_context_window`, called through
`set_total_tokens_full` in `core/src/session/turn.rs` and `core/src/compact.rs`), writes that as a
`token_count` event, which the rollout keeps (`rollout/src/policy.rs`), and adds later calls to
it. The ledger read a session's usage off its last running total, so all that was spent before the
overflow was lost: a session that ended on one was priced at nothing. The reset is no model call."""
import json

from tokeneconomizer import trace
from tokeneconomizer.plugin import accounting

WINDOW = 272000


def _count(inp, cached, out, total=None, reasoning=0):
    return {"type": "event_msg", "payload": {"type": "token_count", "info": {
        "total_token_usage": {"input_tokens": inp, "cached_input_tokens": cached,
                              "output_tokens": out, "reasoning_output_tokens": reasoning,
                              "total_tokens": inp + out if total is None else total},
        "model_context_window": WINDOW}}}


def _reset():
    return _count(0, 0, 0, total=WINDOW)


def _rollout(tmp_path, counts):
    lines = [{"type": "session_meta", "payload": {"cwd": "/w/acme/widget"}},
             {"type": "turn_context", "payload": {"model": "gpt-5.6-sol"}}, *counts]
    p = tmp_path / "rollout.jsonl"
    p.write_text("\n".join(json.dumps(x) for x in lines) + "\n")
    return str(p)


def _read(u):
    return (u["input_tokens"], u["cache_read_input_tokens"], u["output_tokens"], u["requests"])


def test_a_session_that_ended_on_an_overflow_keeps_what_it_spent(tmp_path):
    p = _rollout(tmp_path, [_count(150000, 120000, 2000), _count(260000, 230000, 3000,
                                                                 reasoning=900), _reset()])
    u = trace.codex_session_usage(p)
    assert _read(u) == (30000, 230000, 3000, 2)
    assert u["reasoning_output_tokens"] == 900


def test_calls_after_the_overflow_are_added_to_what_came_before(tmp_path):
    # Codex adds each later call to the reset totals: the counts start again from 0.
    p = _rollout(tmp_path, [_count(150000, 120000, 2000), _count(260000, 230000, 3000), _reset(),
                            _count(40000, 30000, 500, total=WINDOW + 40500)])
    assert _read(trace.codex_session_usage(p)) == (40000, 260000, 3500, 3)


def test_every_overflow_is_carried(tmp_path):
    p = _rollout(tmp_path, [_count(100000, 80000, 1000), _reset(),
                            _count(50000, 40000, 500, total=WINDOW + 50500), _reset(),
                            _count(20000, 15000, 200, total=WINDOW + 20200)])
    assert _read(trace.codex_session_usage(p)) == (35000, 135000, 1700, 3)


def test_an_overflow_on_the_first_call_is_no_request(tmp_path):
    p = _rollout(tmp_path, [_reset()])
    assert _read(trace.codex_session_usage(p)) == (0, 0, 0, 0)


def test_a_session_without_an_overflow_reads_as_before(tmp_path):
    first, second = _count(1000, 800, 40), _count(2000, 1700, 90)
    p = _rollout(tmp_path, [first, second, second])     # a re-sent total is no request
    assert _read(trace.codex_session_usage(p)) == (300, 1700, 90, 2)


def test_the_ledger_prices_what_was_spent_before_the_overflow(tmp_path):
    p = _rollout(tmp_path, [_count(150000, 120000, 2000), _count(260000, 230000, 3000), _reset()])
    eff, priced_by = accounting.effective(trace.codex_session_usage(p))
    assert priced_by == "model"
    assert eff == 30000 + 230000 * 0.10 + 3000 * 6.0
