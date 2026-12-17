"""Bazel's test summary is read as a passing or failing run.

The loop guard counts `bazel test` as a test run, but its runner summaries did not know Bazel's.
A run whose exit status a later command replaces (`bazel test //...; git status`, `bazel test
//... | tail -1`) is judged by the runner's summary, so a failing Bazel run was read by the last
command's status or the output's error markers instead, and a turn that ended on one counted as
ended green. Bazel ends a test run with `Executed N out of M tests: ...`
(`src/main/java/com/google/devtools/build/lib/runtime/TerminalTestResultNotifier.java`): `N
tests pass`, `N fail locally`, `N fail remotely`, `N fail to build`, `N were skipped`, joined
with `and`; N executed is 0 when every result came from Bazel's cache."""
import pytest

from tokeneconomizer import loopguard as guard
from tokeneconomizer.loopguard import turn

FAILING = {
    "fails locally": "//pkg:a_test    PASSED in 0.3s\n//pkg:b_test    FAILED in 0.4s\n\n"
                     "Executed 2 out of 2 tests: 1 test passes and 1 fails locally.\n",
    "fail remotely": "Executed 3 out of 3 tests: 3 fail remotely.\n",
    "fails to build": "Executed 0 out of 1 test: 1 fails to build.\n",
    "several": "Executed 3 out of 4 tests: 1 test passes, 1 fails to build, 1 fails locally "
               "and 1 was skipped.\n",
}
PASSING = {
    "one": "//pkg:parser_test    PASSED in 0.3s\n\nExecuted 1 out of 1 test: 1 test passes.\n",
    "cached": "//pkg:a_test    (cached) PASSED in 0.3s\n//pkg:b_test    (cached) PASSED in 0.2s\n"
              "\nExecuted 0 out of 2 tests: 2 tests pass.\n",
}
NO_VERDICT = [
    "Executed 2 out of 3 tests: 2 tests pass and 1 was skipped.\n",
    "Executed 0 out of 2 tests: 2 were skipped.\n",
    "Executed 1 out of 2 tests: 1 test passes.\n",
    "INFO: Build completed successfully, 4 total actions\n",
]


def _ends_green(cmd, output, exit_code):
    g = guard.TurnGuard(turn_key="t")
    g.fold("Edit", {"file_path": "/w/acme/widget/pkg/b.cc", "old_string": "x",
                    "new_string": "y"}, "ok")
    g.fold("Bash", {"command": cmd}, output, exit_code)
    assert g.verifications == 1
    return g.resolved_proxy()


@pytest.mark.parametrize("name", FAILING)
def test_a_failing_summary_is_read_as_failed(name):
    assert turn.runner_verdict(FAILING[name]) is True


@pytest.mark.parametrize("name", PASSING)
def test_a_summary_where_every_target_passed_is_read_as_passed(name):
    assert turn.runner_verdict(PASSING[name]) is False


@pytest.mark.parametrize("output", NO_VERDICT)
def test_a_run_not_every_target_of_which_passed_has_no_verdict(output):
    assert turn.runner_verdict(output) is None


@pytest.mark.parametrize("name", FAILING)
def test_a_failing_run_followed_by_another_command_does_not_end_green(name):
    cmd = "bazel test //...; git status --short"
    assert turn.status_of_tests(cmd) == "mixed"
    assert not _ends_green(cmd, FAILING[name] + " M pkg/b.cc\n", 0)


@pytest.mark.parametrize("name", FAILING)
def test_a_failing_run_whose_status_a_pipe_replaced_does_not_end_green(name):
    cmd = "bazel test //... 2>&1 | tail -1"
    assert turn.status_of_tests(cmd) == "hidden"
    assert not _ends_green(cmd, FAILING[name].splitlines()[-1] + "\n", 0)


@pytest.mark.parametrize("name", PASSING)
def test_a_passing_run_still_ends_green(name):
    assert _ends_green("bazel test //...; git status --short", PASSING[name], 0)
    assert _ends_green("bazel test //... 2>&1 | tail -3", PASSING[name], 0)


def test_a_run_with_its_own_status_is_read_as_before():
    assert not _ends_green("bazel test //...", FAILING["fails locally"], 3)
    assert _ends_green("bazel test //...", PASSING["one"], 0)
