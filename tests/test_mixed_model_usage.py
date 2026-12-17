"""A session can use more than one model: the person switches with `/model`, a subagent runs on a
smaller one, or the agent sends its auxiliary calls to another. Price ratios differ by model (a
cache hit is 0.05x input on Opus 5.5 and 0.025x on Fable 5.2), so each model's tokens are priced
by that model, as `pricing.weights_for` asks, and not all of them by the model the session used
most. A reader that can tell its models apart says so in `by_model`."""
import json

import pytest

from tokeneconomizer import pricing, trace
from tokeneconomizer.plugin import accounting

OPUS, FABLE, HAIKU = "claude-opus-5-5", "claude-fable-5-2", "claude-haiku-5-5"
FIELDS = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens",
          "output_tokens")


def _part(cache_read, output=10, cache_write=0):
    return {"input_tokens": 100, "cache_read_input_tokens": cache_read,
            "cache_creation_input_tokens": cache_write, "output_tokens": output}


def _usage(model, by_model):
    totals = {k: sum(p[k] for p in by_model.values()) for k in FIELDS}
    return dict(totals, model=model, by_model=by_model)


def _per_model(usage):
    return sum(pricing.effective_tokens(dict(p, model=m or usage["model"]))
               for m, p in usage["by_model"].items())


def _sums_to_totals(usage):
    return all(sum(p[k] for p in usage["by_model"].values()) == usage[k] for k in FIELDS)


# ---- accounting ------------------------------------------------------------------------------
def test_each_models_tokens_are_priced_by_that_model():
    usage = _usage(OPUS, {OPUS: _part(10_000), FABLE: _part(40_000)})
    eff, priced_by = accounting.effective(usage)
    assert priced_by == "model"
    assert eff == (100 + 10_000 * 0.05 + 10 * 5.0) + (100 + 40_000 * 0.025 + 10 * 5.0)


def test_the_most_used_model_no_longer_prices_the_others():
    usage = _usage(OPUS, {OPUS: _part(10_000), FABLE: _part(40_000)})
    whole = pricing.effective_tokens({k: usage[k] for k in (*FIELDS, "model")})
    assert accounting.effective(usage)[0] < whole


def test_a_part_without_a_model_is_priced_as_the_sessions_model():
    usage = _usage(FABLE, {FABLE: _part(1000), None: _part(1000)})
    assert accounting.effective(usage)[0] == 2 * (100 + 1000 * 0.025 + 10 * 5.0)


def test_a_part_on_an_unpriced_model_is_priced_on_the_fallback_curve():
    usage = _usage(OPUS, {OPUS: _part(1000), "acme-coder-9": _part(1000)})
    eff, priced_by = accounting.effective(usage)
    assert priced_by == "fallback"
    assert eff == (100 + 1000 * 0.05 + 10 * 5.0) + pricing.effective_tokens(
        _part(1000), weights=accounting.FALLBACK_WEIGHTS)


def test_one_hour_cache_writes_stay_with_their_model():
    opus = dict(_part(0, cache_write=1000), cache_creation_1h_input_tokens=1000)
    usage = _usage(OPUS, {OPUS: opus, HAIKU: _part(0)})
    assert accounting.effective(usage)[0] == (100 + 1000 * 2.0 + 50) + (100 + 50)


def test_a_usage_without_the_split_is_priced_as_before():
    usage = dict(_part(10_000), model=OPUS)
    assert accounting.effective(usage) == (pricing.effective_tokens(usage), "model")


# ---- Claude Code -----------------------------------------------------------------------------
def _claude_line(mid, model, cache_read, output=10):
    return json.dumps({"type": "assistant", "message": {
        "id": mid, "model": model, "role": "assistant", "content": [],
        "usage": {"input_tokens": 100, "cache_read_input_tokens": cache_read,
                  "cache_creation_input_tokens": 0, "output_tokens": output}}})


def test_a_claude_session_splits_its_usage_by_model(tmp_path):
    main = tmp_path / "s1.jsonl"
    # Two requests on Opus, then `/model` to Fable for one; the same message logged twice.
    main.write_text("\n".join([_claude_line("m1", OPUS, 10_000), _claude_line("m2", OPUS, 10_000),
                               _claude_line("m3", FABLE, 50_000, output=1),
                               _claude_line("m3", FABLE, 50_000)]) + "\n")
    sub = tmp_path / "s1" / "subagents"
    sub.mkdir(parents=True)
    (sub / "agent-1.jsonl").write_text(_claude_line("h1", HAIKU, 2000) + "\n")
    u = trace.claude_session_usage(str(main))
    assert u["model"] == OPUS and u["requests"] == 4
    assert set(u["by_model"]) == {OPUS, FABLE, HAIKU}
    assert u["by_model"][FABLE]["cache_read_input_tokens"] == 50_000
    assert u["by_model"][FABLE]["output_tokens"] == 10
    assert _sums_to_totals(u)
    assert accounting.effective(u)[0] == _per_model(u)


# ---- Copilot CLI -----------------------------------------------------------------------------
def test_a_copilot_session_keeps_its_per_model_metrics(tmp_path):
    def metrics(n, inp, cr):
        return {"requests": {"count": n}, "usage": {
            "inputTokens": inp, "outputTokens": 20, "cacheReadTokens": cr, "cacheWriteTokens": 0}}

    p = tmp_path / "events.jsonl"
    p.write_text(json.dumps({"type": "session.shutdown", "data": {"modelMetrics": {
        "claude-sonnet-4.5": metrics(3, 3000, 2000), "gpt-5.4": metrics(5, 5000, 4000)}}}) + "\n")
    u = trace.copilot_session_usage(str(p))
    assert u["model"] == "gpt-5.4"
    assert u["by_model"]["claude-sonnet-4.5"]["input_tokens"] == 1000
    assert u["by_model"]["gpt-5.4"]["cache_read_input_tokens"] == 4000
    assert _sums_to_totals(u)
    assert accounting.effective(u)[0] == _per_model(u)


# ---- Pi --------------------------------------------------------------------------------------
def _pi_usage(n):
    return {"input": n, "output": 2 * n, "cacheRead": 10 * n, "cacheWrite": 0,
            "totalTokens": 13 * n, "cost": {"total": n / 1000}}


def test_a_pi_session_splits_its_usage_by_model(tmp_path):
    def assistant(eid, parent, n, model, call=None):
        content = ([{"type": "toolCall", "id": call, "name": "subagent", "arguments": {}}]
                   if call else [{"type": "text", "text": "done"}])
        return {"type": "message", "id": eid, "parentId": parent, "message": {
            "role": "assistant", "model": model, "usage": _pi_usage(n), "content": content}}

    result = {"type": "message", "id": "r1", "parentId": "a1", "message": {
        "role": "toolResult", "toolCallId": "c1", "toolName": "subagent", "isError": False,
        "content": [{"type": "text", "text": "ok"}], "usage": _pi_usage(50)}}
    entries = [{"type": "session", "version": 3, "id": "pi-1", "cwd": "/w/r"},
               {"type": "message", "id": "u1", "parentId": None,
                "message": {"role": "user", "content": "fix it"}},
               assistant("a1", "u1", 100, "claude-sonnet-4-6", call="c1"), result,
               assistant("a2", "r1", 300, "gpt-5.4")]
    p = tmp_path / "session.jsonl"
    p.write_text("\n".join(json.dumps(e) for e in entries) + "\n")
    u = trace.pi_session_usage(str(p))
    # A tool's own model call names no model: it is priced as the session's model.
    assert set(u["by_model"]) == {"claude-sonnet-4-6", "gpt-5.4", None}
    assert u["by_model"]["gpt-5.4"]["input_tokens"] == 300
    assert _sums_to_totals(u)
    assert accounting.effective(u)[0] == _per_model(u)


# ---- opencode --------------------------------------------------------------------------------
def test_an_opencode_session_splits_its_usage_by_model(tmp_path):
    def reply(mid, model, read):
        return {"info": {"id": mid, "role": "assistant", "modelID": model, "cost": 0.001,
                         "tokens": {"input": 10, "output": 40, "reasoning": 0,
                                    "cache": {"read": read, "write": 0}}},
                "parts": [{"type": "text", "text": "ok"}]}

    p = tmp_path / "export.json"
    p.write_text(json.dumps({"info": {"id": "oc-1"}, "messages": [
        {"info": {"id": "u1", "role": "user"}, "parts": [{"type": "text", "text": "fix"}]},
        reply("m1", "gpt-5.6-sol", 1000), reply("m2", "gpt-5.6-sol", 1000),
        reply("m3", OPUS, 9000)]}))
    u = trace.opencode_session_usage(str(p))
    assert u["model"] == "gpt-5.6-sol"
    assert u["by_model"][OPUS]["cache_read_input_tokens"] == 9000
    assert _sums_to_totals(u)
    assert accounting.effective(u)[0] == _per_model(u)


# ---- Hermes ----------------------------------------------------------------------------------
def test_a_hermes_session_prices_its_auxiliary_model_on_its_own(tmp_path):
    def row(model, calls, fresh, cached):
        return {"session_id": "h1", "model": model, "task": "", "api_call_count": calls,
                "input_tokens": fresh, "output_tokens": 30, "cache_read_tokens": cached,
                "cache_write_tokens": 0, "reasoning_tokens": 0, "estimated_cost_usd": 0.01}

    p = tmp_path / "export.json"
    p.write_text(json.dumps({"info": {"id": "h1"}, "messages": [], "usage": [
        row(OPUS, 6, 400, 6000), row("gemini-3.5-flash", 2, 900, 0)]}))
    u = trace.hermes_session_usage(str(p))
    assert u["model"] == OPUS
    assert u["by_model"]["gemini-3.5-flash"]["input_tokens"] == 900
    assert _sums_to_totals(u)
    assert accounting.effective(u)[0] == _per_model(u)


@pytest.mark.parametrize("reader", [trace.copilot_session_usage, trace.opencode_session_usage,
                                    trace.hermes_session_usage])
def test_a_session_with_no_usage_has_no_split(tmp_path, reader):
    p = tmp_path / "missing.json"
    assert not reader(str(p)).get("by_model")
