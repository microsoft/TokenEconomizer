import json

import pytest

from tokeneconomizer import trace
from tokeneconomizer.plugin import accounting


def _reply(message_id, cache_read=0, **session_ids):
    return {"type": "assistant", **session_ids, "message": {
        "id": message_id, "model": "claude-opus-5-5",
        "content": [{"type": "text", "text": "ok"}],
        "usage": {"input_tokens": 1000, "cache_read_input_tokens": cache_read,
                  "cache_creation_input_tokens": 2000, "output_tokens": 500}}}


def _transcript(path, *entries):
    path.write_text("".join(json.dumps(entry) + "\n" for entry in entries), encoding="utf-8")
    return path


@pytest.mark.parametrize("copied_ids", [
    {"sessionId": "fork", "requestSessionId": "parent"},
    {"sessionId": "parent"},
])
def test_fork_charges_only_its_own_requests(tmp_path, copied_ids):
    parent = _transcript(tmp_path / "parent.jsonl",
                         _reply("msg_1", sessionId="parent"),
                         _reply("msg_2", 40000, sessionId="parent"))
    fork = _transcript(tmp_path / "fork.jsonl",
                       _reply("msg_1", **copied_ids),
                       _reply("msg_2", 40000, **copied_ids),
                       _reply("msg_3", 45000, sessionId="fork"))
    parent_usage = trace.claude_session_usage(parent)
    fork_usage = trace.claude_session_usage(fork)
    assert (parent_usage["requests"], accounting.effective(parent_usage)[0]) == (2, 14000)
    assert (fork_usage["requests"], accounting.effective(fork_usage)[0]) == (1, 8250)


def test_usage_keeps_requests_without_a_source_log_and_counts_subagents(tmp_path):
    main = _transcript(tmp_path / "main.jsonl",
                       _reply("msg_1", sessionId="main", requestSessionId="missing"),
                       _reply("msg_2"))
    subagents = tmp_path / "main" / "subagents"
    subagents.mkdir(parents=True)
    _transcript(subagents / "agent-1.jsonl", _reply("msg_3", sessionId="main"))

    assert trace.claude_session_usage(main, include_subagents=False)["requests"] == 2
    assert trace.claude_session_usage(main)["requests"] == 3
