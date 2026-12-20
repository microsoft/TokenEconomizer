"""A long, productive turn is not a loop (#128): what the loop guard reads as a failure, an edit
and a verification, on the commands that report's turn ran."""
import pytest

from tokeneconomizer.loopguard.shell_edits import shell_edit_targets, shell_revert_targets
from tokeneconomizer.loopguard.turn import (TurnGuard, exit_status_covers, runner_verdict,
                                            status_of_tests)
from tokeneconomizer.plugin import hosts

# Printed by Playwright on Windows as it exits, after a passing run as after a failing one.
LIBUV = r"Assertion failed: !(handle->flags & UV_HANDLE_CLOSING), file src\win\async.c, line 76"


@pytest.mark.parametrize("cmd, covers", [
    ("npx playwright test spec.ts", True),
    ("cd apps/web && npx vitest run a.test.ts", True),
    ("cd apps/web; npx vitest run a.test.ts", True),
    ("cat apps/web/booking.ts", True),
    ("grep -rn BookingRequestError apps | head -20", True),
    ("git show HEAD:apps/web/booking.ts | sed -n '1,80p'", True),
    ("set -o pipefail; python repro.py | tail -5", True),
    ("python repro.py 2>&1 | tail -20", False),
    ("npm test; echo \"exit=$?\"", False),
    ("sed -i 's/a/b/' x.ts; npm test", False),
    ("make || true", False),
    ("SP=/tmp/x; cd $SP && python3 - <<'EOF'\nimport json\nprint('error outputs: 3')\nEOF",
     True),
    ("python3 - <<'EOF'\nprint(1)\nEOF\npython -m pytest -q | tail -3", False),
    ("python repro.py <<< y", True),
    ("python repro.py <<< \"y\"\npython -m pytest -q | tail -3", False),
    ("", False),
])
def test_an_exit_status_covers_a_command_unless_its_work_could_fail_unseen(cmd, covers):
    assert exit_status_covers(cmd) is covers


def _claude_success(cmd, stdout, **response):
    return {"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {"command": cmd},
            "tool_response": dict({"stdout": stdout, "stderr": "", "interrupted": False},
                                  **response)}


def test_a_claude_code_shell_success_exited_zero_where_that_status_covers_it():
    h = hosts.ClaudeCode()
    assert h.tool_call(_claude_success("npx playwright test spec.ts", LIBUV))[3] == 0
    assert h.tool_call(_claude_success("python repro.py 2>&1 | tail", "Traceback"))[3] is None
    assert h.tool_call(_claude_success("npm test", "", interrupted=True))[3] is None
    assert h.tool_call({"hook_event_name": "PostToolUse", "tool_name": "Read",
                        "tool_input": {"file_path": "/r/a.ts"}, "tool_response": "x"})[3] == 0


def test_green_playwright_runs_are_not_failures_whatever_libuv_prints():
    g = TurnGuard()
    for n in (7, 5):
        out = f"{LIBUV}\n  {n} passed (23.6s)"
        g.fold("Edit", {"file_path": "/r/apps/web/a.ts"}, "ok")
        g.fold("Bash", {"command": "npx playwright test spec.ts"}, out, 0)
        # Piped, the exit status is `tail`'s, and Playwright's own summary decides.
        g.fold("Bash", {"command": "npx playwright test spec.ts 2>&1 | tail -5"}, out, None)
    assert g.whole.error_outputs == 0 and g.whole.repeated_fail_sigs == 0
    assert g.resolved_proxy() and g.whole.test_runs == 4
    assert runner_verdict("  1 failed\n    [chromium] a.spec.ts:3:1\n  6 passed (20.1s)") is True


@pytest.mark.parametrize("summary, failed", [
    ("Passed!  - Failed:     0, Passed:    12, Skipped:     1, Total:    13, Duration: 1 s", False),
    ("Failed!  - Failed:     1, Passed:    11, Skipped:     1, Total:    13, Duration: 1 s", True),
    ("Test run summary: Passed!\n  total: 4\n  failed: 0\n  succeeded: 3\n  skipped: 1", False),
    ("Test run summary: Failed! - C:\\src\\Tests.dll (net10.0|x64)\r\n"
     "  total: 4\r\n  failed: 1\r\n  succeeded: 3\r\n  skipped: 0", True),
])
@pytest.mark.parametrize("suffix, exit_code", [(" | tee test.log", 0), ("; git diff", 0), ("; git diff", 1)])
def test_dotnet_summary_recovers_a_hidden_runner_verdict(summary, failed, suffix, exit_code):
    g = TurnGuard()
    assert runner_verdict(summary) is failed
    g.fold("Bash", {"command": "dotnet test" + suffix}, summary, exit_code)
    assert g.verifications == 1
    assert g.last_verify_failed is failed
    assert g.resolved_proxy() is not failed


@pytest.mark.parametrize("summary", [
    "Passed!  - Failed:     0, Passed:     0, Skipped:     1, Total:     1, Duration: 1 s",
    "No test matches the given testcase filter `Name=None` in C:\\src\\Tests.dll",
    "Warning: No test is available in C:\\src\\Tests.dll.",
    "Test run summary: Zero tests ran - C:\\src\\Tests.dll (net10.0|x64)",
    "Test run summary: Passed!\n  total: 0\n  failed: 0\n  succeeded: 0\n  skipped: 0",
])
def test_zero_dotnet_tests_do_not_overwrite_a_failed_verification(summary):
    g = TurnGuard()
    g.fold("Bash", {"command": "dotnet test"}, "error", 1)
    assert runner_verdict(summary) is None
    g.fold("Bash", {"command": "dotnet test --filter Name=None | tee test.log"}, summary, 0)
    assert g.verifications == 1 and g.last_verify_failed and not g.resolved_proxy()


def test_dotnet_summary_ignores_near_misses_and_prefers_any_failure():
    assert runner_verdict("Example: Passed! - Failed: 0, Passed: 2, Skipped: 0, Total: 2") is None
    assert runner_verdict("Test run summary: Passed!\n  total: 2\n  failed: 0") is None
    assert runner_verdict("Passed! - Failed: 0, Passed: 2, Skipped: 0, Total: 2\n"
                          "Failed! - Failed: 1, Passed: 1, Skipped: 0, Total: 2") is True


def test_source_read_through_the_shell_is_not_an_error_output_and_a_piped_crash_still_is():
    g = TurnGuard()
    src = '      if (!service) throw new BookingRequestError("unavailable", "Service not found");'
    for cmd in ("cat apps/web/booking.ts", "sed -n '1,80p' apps/web/booking.ts",
                "grep -rn BookingRequestError apps | head -20"):
        g.fold("Bash", {"command": cmd}, src, hosts.claude_success_code("Bash", {"command": cmd}))
    assert g.whole.error_outputs == 0
    cmd = "python repro.py 2>&1 | tail -3"
    g.fold("Bash", {"command": cmd}, "Traceback (most recent call last):\nValueError: x",
           hosts.claude_success_code("Bash", {"command": cmd}))
    assert g.whole.error_outputs == 1


def test_putting_back_a_file_the_turn_never_edited_is_not_an_edit():
    revert = "git checkout -q -- apps/web/AGENTS.md"
    assert shell_edit_targets(revert) == shell_revert_targets(revert) == ["AGENTS.md"]
    g = TurnGuard()
    for _ in range(4):                    # `next dev` keeps rewriting it; the agent puts it back
        g.fold("Bash", {"command": revert}, "", 0)
    assert g.whole.edit_churn == 0 and g.edits == 0
    g.fold("Edit", {"file_path": "/r/apps/web/page.tsx"}, "ok")
    g.fold("Bash", {"command": "git restore apps/web/page.tsx"}, "", 0)
    assert g.whole.edit_counts["page.tsx"] == 2 and g.edits == 2


def test_a_vitest_run_behind_dotenv_is_a_verification_and_a_test_run():
    cmd = "dotenv -e .env.local -- npx vitest run a.test.ts"
    assert status_of_tests(cmd) == "own"
    g = TurnGuard()
    g.fold("Bash", {"command": cmd}, " Tests  3 passed (3)", 0)
    g.fold("Bash", {"command": "npx vitest run b.test.ts"}, " Tests  2 passed (2)", 0)
    assert g.verifications == 2 and g.st.test_runs == 2


def test_successful_claude_edits_of_files_containing_assert_or_failed_are_not_errors():
    h = hosts.ClaudeCode()
    edit = {"hook_event_name": "PostToolUse", "tool_name": "Edit",
            "tool_input": {"file_path": "/r/README.md"},
            "tool_response": {"filePath": "/r/README.md", "oldString": "old",
                              "newString": "the failed case asserts the value",
                              "originalFile": "old\n",
                              "structuredPatch": [{"lines": ["+the failed case asserts the value"]}],
                              "replaceAll": False, "userModified": False}}
    write = {"hook_event_name": "PostToolUse", "tool_name": "Write",
             "tool_input": {"file_path": "/r/test_a.py"},
             "tool_response": {"type": "create", "filePath": "/r/test_a.py",
                               "content": "def test_x():\n    assert False, 'failed'\n",
                               "originalFile": None, "structuredPatch": []}}
    g = TurnGuard()
    for p in (edit, write, edit):
        name, args, text, code = h.tool_call(p)
        assert text == ""
        g.fold(name, args, text, code)
    assert g.whole.error_outputs == 0 and g.whole.repeated_fail_sigs == 0
    failure = {"hook_event_name": "PostToolUseFailure", "tool_name": "Edit",
               "tool_input": {"file_path": "/r/README.md"},
               "error": "Error: String to replace not found in file."}
    name, args, text, code = h.tool_call(failure)
    g.fold(name, args, text, code)
    assert g.whole.error_outputs == 1


SESSIONS = '[\n  {\n    "title": "x",\n    "state": "failed"\n  }\n]'


def test_a_successful_mcp_call_whose_data_says_failed_is_not_a_failure():
    """#437: a desktop-app mod polls an MCP tool whose rows carry `"state": "failed"`."""
    h = hosts.ClaudeCode()
    ok = {"hook_event_name": "PostToolUse", "tool_name": "mcp__ccd_session_mgmt__list_sessions",
          "tool_input": {"limit": 50}, "tool_response": [{"type": "text", "text": SESSIONS}]}
    g = TurnGuard()
    for _ in range(3):
        name, args, text, code = h.tool_call(ok)
        assert code == 0
        g.fold(name, args, text, code)
    assert g.whole.error_outputs == 0 and g.whole.repeated_fail_sigs == 0
    failure = {"hook_event_name": "PostToolUseFailure", "tool_name": ok["tool_name"],
               "tool_input": {"limit": 50}, "error": "Error: MCP server failed to respond"}
    name, args, text, code = h.tool_call(failure)
    assert code is None
    g.fold(name, args, text, code)
    assert g.whole.error_outputs == 1


def test_a_success_marked_as_an_error_is_still_read_by_its_markers():
    assert hosts.claude_success_code("mcp__x__y", {}, {"isError": True}) is None
    assert hosts.claude_success_code("mcp__x__y", {}, {"is_error": True}) is None
