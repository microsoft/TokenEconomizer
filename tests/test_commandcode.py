"""Synthetic tests for the documented Command Code hook contract."""
import json

from tokeneconomizer.plugin import hosts, sidecall
from tokeneconomizer.plugin.hosts import CommandCode


def payload(**extra):
    return dict({"session_id": "session-1", "hook_event_name": "PostToolUse",
                 "tool_use_id": "call-1", "tool_name": "shell_command",
                 "tool_input": {"command": "pytest"},
                 "tool_response": "Exit code: 1\nFAILED"}, **extra)


def test_detection_and_sidecalls():
    assert isinstance(hosts.detect({}, {"COMMANDCODE_HOOK_EVENT": "Stop"}), CommandCode)
    assert isinstance(hosts.detect({}, {}, hint="commandcode"), CommandCode)
    assert hosts.default_host({"COMMANDCODE_SESSION_ID": "session-1"}) == "commandcode"
    assert "commandcode" in sidecall.NO_SIDE_CALLS
    assert sidecall._host_call("commandcode", None) is None


def test_tool_normalization():
    host = CommandCode()
    assert host.tool_call(payload()) == ("Bash", {"command": "pytest"},
                                        "Exit code: 1\nFAILED", 1)
    assert host.tool_call(payload(tool_name="read_file",
                                  tool_input={"absolute_path": "/repo/a.py"}))[:2] == (
        "Read", {"file_path": "/repo/a.py"})
    assert host.tool_call(payload(tool_name="write_file",
                                  tool_input={"file_path": "a.py", "content": "secret"}))[:2] == (
        "Write", {"file_path": "a.py"})


def test_context_never_blocks():
    host = CommandCode()
    for event in ("SessionStart", "PostToolUse"):
        assert host.context(event, "fact") == {
            "hookSpecificOutput": {"hookEventName": event, "additionalContext": "fact"}}
    assert host.notice("note") == {"systemMessage": "note"}


def test_spool_and_fold(tmp_path):
    host = CommandCode()
    env = {"TOKENECONOMIZER_HOME": str(tmp_path)}
    p = host.prepare(payload(transcript_path="/native/session.jsonl"), env)
    host.record_event(p)
    host.record_event(host.prepare(payload(hook_event_name="Stop"), env))
    path = host.transcript(p)
    assert path.endswith("commandcode-sessions/session-1.jsonl")
    normalized = host.mechanism_trace(path, str(tmp_path))
    rows = [json.loads(line) for line in open(normalized, encoding="utf-8")]
    assert rows[0]["message"]["content"][0]["name"] == "Bash"
    assert rows[1]["message"]["content"][0]["is_error"] is True
    assert host.prompt_count(path) is None
    assert host.session_usage(path) == {}
    host.settle(path)
    assert not (tmp_path / "commandcode-sessions/session-1.jsonl").exists()


def test_unsafe_session_id(tmp_path):
    host = CommandCode()
    p = host.prepare(payload(session_id="../escape"), {"TOKENECONOMIZER_HOME": str(tmp_path)})
    assert not host.session_id(p)
    host.record_event(p)
    assert not list(tmp_path.iterdir())
