"""PHPUnit's and CTest's summaries are read as a passing or failing run.

The loop guard counts `phpunit` and `ctest` as test runs, but its runner summaries did not know
theirs. A run whose exit status a later command replaces (`ctest; git status`, `phpunit | tail`)
is judged by the runner's summary, so a run of either was read by the last command's status or
by the output's error markers instead: a failing run counted as ended green, and a passing CTest
run behind a pipe as failed, its `0 tests failed` taken for a failure.

PHPUnit (`src/TextUI/Output/SummaryPrinter.php`; 9.6's `DefaultResultPrinter.php`) prints
`OK (3 tests, 5 assertions)` for a pass, `OK, but ...!` for a pass with skipped tests or issues,
and `FAILURES!` or `ERRORS!` above its `Tests: N, Assertions: N, ...` counts for a failure. CTest
(`Source/CTest/cmCTestTestHandler.cxx`) prints `N% tests passed, N tests failed out of N`, and
CMake's master branch `100% tests passed out of N` when none failed."""
import pytest

from tokeneconomizer import loopguard as guard
from tokeneconomizer.loopguard import turn

PHPUNIT_FAILURES = "FAILURES!\nTests: 3, Assertions: 5, Failures: 1.\n"
PHPUNIT_ERRORS = "ERRORS!\nTests: 3, Assertions: 2, Errors: 1.\n"
PHPUNIT_OK = "OK (3 tests, 5 assertions)\n"
PHPUNIT_OK_BUT = [
    "OK, but there were issues!\nTests: 3, Assertions: 5, Deprecations: 1.\n",
    "OK, but some tests were skipped!\nTests: 3, Assertions: 2, Skipped: 1.\n",
    "OK, but incomplete, skipped, or risky tests!\nTests: 3, Assertions: 2, Skipped: 1.\n",
]
CTEST_FAILED = ("67% tests passed, 1 tests failed out of 3\n\nTotal Test time (real) =   0.02 sec\n"
                "\nThe following tests FAILED:\n\t  2 - parser (Failed)\n")
CTEST_FAILED_ROUNDED = "100% tests passed, 1 tests failed out of 300\n"
CTEST_PASSED = ["100% tests passed, 0 tests failed out of 3\n\nTotal Test time (real) =   0.02 sec\n",
                "100% tests passed out of 3\n\nTotal Test time (real) =   0.02 sec\n"]


def _ends_green(cmd, output, exit_code):
    g = guard.TurnGuard(turn_key="t")
    g.fold("Edit", {"file_path": "/w/acme/widget/src/a.c", "old_string": "x", "new_string": "y"},
           "ok")
    g.fold("Bash", {"command": cmd}, output, exit_code)
    assert g.verifications == 1
    return g.resolved_proxy()


@pytest.mark.parametrize("output", [PHPUNIT_FAILURES, PHPUNIT_ERRORS, CTEST_FAILED,
                                    CTEST_FAILED_ROUNDED])
def test_a_failing_summary_is_read_as_failed(output):
    assert turn.runner_verdict(output) is True


@pytest.mark.parametrize("output", [PHPUNIT_OK, *PHPUNIT_OK_BUT, *CTEST_PASSED])
def test_a_passing_summary_is_read_as_passed(output):
    assert turn.runner_verdict(output) is False


@pytest.mark.parametrize("output", ["No tests executed!\n", "No tests were found!!!\n",
                                    "100% tests passed, 0 tests failed out of 0\n",
                                    "Test project /w/acme/widget/build\n"])
def test_a_run_of_no_tests_has_no_verdict(output):
    assert turn.runner_verdict(output) is None


@pytest.mark.parametrize("cmd,output", [
    ("vendor/bin/phpunit; git status --short", PHPUNIT_FAILURES + " M src/Parser.php\n"),
    ("ctest --test-dir build; git status --short", CTEST_FAILED + " M src/a.c\n"),
])
def test_a_failing_run_followed_by_another_command_does_not_end_green(cmd, output):
    assert turn.status_of_tests(cmd) == "mixed"
    assert not _ends_green(cmd, output, 0)


@pytest.mark.parametrize("cmd,output", [
    ("vendor/bin/phpunit 2>&1 | tail -3", PHPUNIT_ERRORS),
    ("ctest --test-dir build | tail -4", "67% tests passed, 1 tests failed out of 3\n\n"
                                         "Total Test time (real) =   0.02 sec\n"),
])
def test_a_failing_run_whose_status_a_pipe_replaced_does_not_end_green(cmd, output):
    assert turn.status_of_tests(cmd) == "hidden"
    assert not _ends_green(cmd, output, 0)


@pytest.mark.parametrize("cmd,output", [
    ("vendor/bin/phpunit; git status --short", PHPUNIT_OK_BUT[1]),
    ("ctest --test-dir build; git status --short", CTEST_PASSED[1]),
])
def test_a_passing_run_followed_by_another_command_ends_green(cmd, output):
    assert _ends_green(cmd, output, 0)


@pytest.mark.parametrize("cmd", ["ctest --test-dir build || true",
                                 "ctest --test-dir build | tail -3"])
def test_a_passing_ctest_run_whose_status_was_replaced_ends_green(cmd):
    # Its `0 tests failed` is not a failure, which the output's error markers took it for.
    assert turn.status_of_tests(cmd) == "hidden"
    assert _ends_green(cmd, CTEST_PASSED[0], 0)


def test_a_failing_run_with_its_own_status_is_read_as_before():
    assert not _ends_green("ctest --test-dir build", CTEST_FAILED, 8)
    assert _ends_green("vendor/bin/phpunit", PHPUNIT_OK, 0)
