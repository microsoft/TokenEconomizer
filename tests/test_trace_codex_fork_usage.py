"""A forked Codex session is charged for what it spent, not for its parent's spend too.

`codex fork` (and the TUI's `/fork`) start a session from an earlier one. Codex copies the
parent's history into the fork's rollout, its `token_count` totals included, then writes a
`thread_settings_applied` event that carries the fork's own thread id, and the fork's totals go on
from the parent's (`ForkPersistence::Copied` in `core/src/session/mod.rs`; Codex's own test
`assert_copied_fork_persists_inherited_history`). Copied events keep their original owner's id
(`ThreadSettingsAppliedEvent.thread_id`), and the rollout's own `session_meta` is its first one
(`rollout/src/recorder.rs`). The ledger read the fork's last total, so a parent and its fork
together counted the parent's spend twice."""
import json

from tokeneconomizer import trace
from tokeneconomizer.plugin import accounting


def _meta(tid, forked_from=None):
    p = {"id": tid, "session_id": tid, "timestamp": "2026-12-18T10:00:00Z", "cwd": "/w/acme/widget"}
    if forked_from:
        p["forked_from_id"] = forked_from
    return {"type": "session_meta", "payload": p}


def _settings(tid):
    return {"type": "event_msg", "payload": {"type": "thread_settings_applied", "thread_id": tid,
            "thread_settings": {"model": "gpt-5.6-sol", "model_provider_id": "openai"}}}


def _count(inp, cached, out, total=None):
    return {"type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {
        "input_tokens": inp, "cached_input_tokens": cached, "output_tokens": out,
        "reasoning_output_tokens": 0, "total_tokens": inp + out if total is None else total},
        "model_context_window": 272000}}}


CTX = {"type": "turn_context", "payload": {"model": "gpt-5.6-sol"}}
PARENT = [_meta("P"), _settings("P"), CTX, _count(100000, 80000, 1000),
          _count(200000, 170000, 2000)]


def _fork(own, parent_lines, calls, forked_from="P"):
    return [_meta(own, forked_from=forked_from), *parent_lines, _settings(own), CTX, *calls]


def _usage(tmp_path, lines, name="rollout"):
    p = tmp_path / f"{name}.jsonl"
    p.write_text("\n".join(json.dumps(x) for x in lines) + "\n")
    u = trace.codex_session_usage(str(p))
    return (u["input_tokens"], u["cache_read_input_tokens"], u["output_tokens"], u["requests"])


FORK = _fork("F", PARENT, [_count(260000, 220000, 2600), _count(330000, 280000, 3300)])


def test_a_fork_is_charged_only_for_its_own_calls(tmp_path):
    assert _usage(tmp_path, FORK) == (20000, 110000, 1300, 2)


def test_a_parent_and_its_fork_add_up_to_what_was_spent(tmp_path):
    parent, fork = _usage(tmp_path, PARENT, "parent"), _usage(tmp_path, FORK, "fork")
    assert parent == (30000, 170000, 2000, 2)
    assert tuple(a + b for a, b in zip(parent, fork)) == (50000, 280000, 3300, 4)


def test_a_fork_that_made_no_call_spent_nothing(tmp_path):
    assert _usage(tmp_path, _fork("F", PARENT, [])) == (0, 0, 0, 0)


def test_a_fork_cut_short_inherits_only_what_it_copied(tmp_path):
    # `codex fork` from an earlier turn copies the history up to it, and its totals with it.
    fork = _fork("F", PARENT[:4], [_count(150000, 120000, 1500)])
    assert _usage(tmp_path, fork) == (10000, 40000, 500, 1)


def test_a_fork_of_a_fork_is_charged_only_for_its_own_calls(tmp_path):
    grandchild = _fork("G", FORK[1:], [_count(400000, 340000, 4000)], forked_from="F")
    assert _usage(tmp_path, grandchild) == (10000, 60000, 700, 1)


def test_an_overflow_the_parent_had_is_inherited_too(tmp_path):
    parent = [*PARENT, _count(0, 0, 0, total=272000), _count(50000, 40000, 500, total=322500)]
    fork = _fork("F", parent[1:], [_count(90000, 70000, 900, total=362900)])
    assert _usage(tmp_path, fork) == (10000, 30000, 400, 1)


def test_a_fork_without_its_own_settings_event_reads_as_before(tmp_path):
    # An older Codex wrote no `thread_settings_applied`: where the copy ends cannot be told.
    fork = [_meta("F", forked_from="P"), *PARENT[1:], CTX, _count(330000, 280000, 3300)]
    assert _usage(tmp_path, fork) == (50000, 280000, 3300, 3)


def test_a_session_that_is_not_a_fork_reads_as_before(tmp_path):
    session = [*PARENT, _settings("P"), _count(330000, 280000, 3300)]
    assert _usage(tmp_path, session) == (50000, 280000, 3300, 3)


def test_the_ledger_prices_the_forks_own_spend(tmp_path):
    p = tmp_path / "fork.jsonl"
    p.write_text("\n".join(json.dumps(x) for x in FORK) + "\n")
    eff, priced_by = accounting.effective(trace.codex_session_usage(str(p)))
    assert priced_by == "model"
    assert eff == 20000 + 110000 * 0.10 + 1300 * 6.0
