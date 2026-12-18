"""The usage a tool reports on its Pi `toolResult` is counted in the session's usage.

A Pi tool that calls a model itself reports that usage on its own result message: pi-ai's
`ToolResultMessage` has an optional `usage`, "Usage from the tool execution itself", and Pi's
session stats add it to the session's totals (`AgentSession.getSessionStats` in
`packages/coding-agent/src/core/agent-session.ts`). The ledger read the assistant messages'
usage only, so a tool's model calls were left out of the session's tokens and cost."""
import json

from tokeneconomizer import trace
from tokeneconomizer.plugin import accounting


def _usage(n):
    return {"input": n, "output": 2 * n, "cacheRead": 10 * n, "cacheWrite": 0,
            "totalTokens": 13 * n, "cost": {"total": n / 1000}}


def _assistant(eid, parent, n, call=None, model="claude-sonnet-4-6"):
    content = ([{"type": "toolCall", "id": call, "name": "subagent",
                 "arguments": {"task": "find the parser tests"}}] if call
               else [{"type": "text", "text": "done"}])
    return {"type": "message", "id": eid, "parentId": parent, "message": {
        "role": "assistant", "model": model, "usage": _usage(n), "content": content}}


def _result(eid, parent, call, usage=None):
    m = {"role": "toolResult", "toolCallId": call, "toolName": "subagent",
         "content": [{"type": "text", "text": "tests/test_parser.py"}], "isError": False}
    if usage is not None:
        m["usage"] = usage
    return {"type": "message", "id": eid, "parentId": parent, "message": m}


def _session(tmp_path, entries):
    p = tmp_path / "session.jsonl"
    head = {"type": "session", "version": 3, "id": "pi-1", "cwd": "/w/acme/widget"}
    user = {"type": "message", "id": "u1", "parentId": None,
            "message": {"role": "user", "content": "fix the parser"}}
    p.write_text("\n".join(json.dumps(e) for e in [head, user, *entries]) + "\n")
    return str(p)


def _with_tool_usage(tmp_path, n=50):
    return _session(tmp_path, [_assistant("a1", "u1", 100, call="c1"),
                               _result("r1", "a1", "c1", usage=_usage(n)),
                               _assistant("a2", "r1", 100)])


def test_a_tools_own_usage_is_counted(tmp_path):
    u = trace.pi_session_usage(_with_tool_usage(tmp_path))
    assert u["input_tokens"] == 250
    assert u["cache_read_input_tokens"] == 2500
    assert u["output_tokens"] == 500
    assert u["cost_usd_vendor"] == 0.25


def test_a_tools_model_call_is_a_request(tmp_path):
    assert trace.pi_session_usage(_with_tool_usage(tmp_path))["requests"] == 3


def test_the_ledger_prices_it(tmp_path):
    eff, priced_by = accounting.effective(trace.pi_session_usage(_with_tool_usage(tmp_path)))
    assert priced_by == "model"
    assert eff == 250 + 2500 * 0.10 + 500 * 5.0


def test_its_one_hour_cache_writes_are_counted(tmp_path):
    usage = dict(_usage(10), cacheWrite=400, cacheWrite1h=300)
    p = _session(tmp_path, [_assistant("a1", "u1", 100, call="c1"),
                            _result("r1", "a1", "c1", usage=usage)])
    u = trace.pi_session_usage(p)
    assert u["cache_creation_input_tokens"] == 400
    assert u["cache_creation_1h_input_tokens"] == 300


def test_a_result_without_usage_adds_nothing(tmp_path):
    p = _session(tmp_path, [_assistant("a1", "u1", 100, call="c1"),
                            _result("r1", "a1", "c1"),
                            _assistant("a2", "r1", 100)])
    u = trace.pi_session_usage(p)
    assert (u["input_tokens"], u["output_tokens"], u["requests"]) == (200, 400, 2)


def test_the_model_is_still_the_one_the_agent_used_most(tmp_path):
    p = _session(tmp_path, [_assistant("a1", "u1", 100, call="c1", model="claude-opus-4-8"),
                            _result("r1", "a1", "c1", usage=_usage(500)),
                            _assistant("a2", "r1", 100, model="claude-opus-4-8")])
    assert trace.pi_session_usage(p)["model"] == "claude-opus-4-8"


def test_a_result_on_a_branch_the_person_left_is_not_counted(tmp_path):
    # The session's usage is its active branch's, tool results included.
    p = _session(tmp_path, [_assistant("a1", "u1", 100, call="c1"),
                            _result("r1", "a1", "c1", usage=_usage(50)),
                            _assistant("a2", "u1", 300)])
    u = trace.pi_session_usage(p)
    assert (u["input_tokens"], u["requests"]) == (300, 1)
