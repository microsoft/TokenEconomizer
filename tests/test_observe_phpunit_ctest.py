"""A PHPUnit or CTest run is a run of tests that ran.

The observer counts `phpunit` and `ctest` as test runs, but read neither runner's summary, so
such a run never showed that its form works. PHPUnit (`src/TextUI/Output/SummaryPrinter.php`)
sums up a clean pass as `OK (3 tests, 5 assertions)`, and anything else as `Tests: 3,
Assertions: 5, ...` below `FAILURES!`, `ERRORS!` or `OK, but ...!`. CTest
(`Source/CTest/cmCTestTestHandler.cxx`) prints `67% tests passed, 1 tests failed out of 3`, or
`100% tests passed out of 3` on CMake's master branch. The loop guard already reads all of these
(`loopguard.turn.runner_verdict`)."""
import pytest

from fixtures import write_codex_transcript
from tokeneconomizer.loopguard import turn
from tokeneconomizer.microskills import EnvFactsDistiller, observe

GENERIC = observe.GENERIC

PHPUNIT = {
    "ok": "PHPUnit 11.5.0 by Sebastian Bergmann.\n\n...  3 / 3 (100%)\n\n"
          "OK (3 tests, 5 assertions)\n",
    "one test": "OK (1 test, 1 assertion)\n",
    "ok, but": "OK, but some tests were skipped!\nTests: 3, Assertions: 2, Skipped: 1.\n",
    "failures": "FAILURES!\nTests: 3, Assertions: 5, Failures: 1.\n",
    "errors": "ERRORS!\nTests: 3, Assertions: 2, Errors: 1.\n",
}
CTEST = {
    "passed": "Test project /w/acme/widget/build\n    Start 1: parser\n"
              "1/1 Test #1: parser ...........   Passed    0.01 sec\n\n"
              "100% tests passed, 0 tests failed out of 1\n",
    "passed, master": "100% tests passed out of 3\n",
    "failed": "67% tests passed, 1 tests failed out of 3\n",
    "all failed": "0% tests passed, 2 tests failed out of 2\n",
}


def _observed(tmp_path, command, output, code=0):
    p = str(tmp_path / "t.jsonl")
    write_codex_transcript(p, [{"type": "command_execution", "command": command,
                                "aggregated_output": output, "exit_code": code}])
    return [o for o in observe.observe_task(p, GENERIC)["obs"] if o.intent == "run_tests"]


@pytest.mark.parametrize("name", PHPUNIT)
def test_a_phpunit_summary_shows_the_tests_ran(tmp_path, name):
    [o] = _observed(tmp_path, "vendor/bin/phpunit", PHPUNIT[name])
    assert o.tests_ran


@pytest.mark.parametrize("name", CTEST)
def test_a_ctest_summary_shows_the_tests_ran(tmp_path, name):
    [o] = _observed(tmp_path, "ctest --test-dir build", CTEST[name])
    assert o.tests_ran


@pytest.mark.parametrize("command,output", [("vendor/bin/phpunit", PHPUNIT["ok"]),
                                            ("ctest --test-dir build", CTEST["passed"])])
def test_a_passing_run_shows_the_form_works(tmp_path, command, output):
    [o] = _observed(tmp_path, command, output)
    assert observe.form_worked(o)


@pytest.mark.parametrize("output", [*PHPUNIT.values(), *CTEST.values()])
def test_the_observer_reads_what_the_loop_guard_reads(output):
    assert turn.runner_verdict(output) is not None


@pytest.mark.parametrize("output", [
    "No tests executed!\n",
    "OK (0 tests, 0 assertions)\n",
    "Tests: 0, Assertions: 0.\n",
    "No tests were found!!!\n",
    "100% tests passed, 0 tests failed out of 0\n",
    "OK\n",
    "OK (skipped=1)\n",
    "Tests:       0 total\n",
])
def test_a_run_of_no_tests_shows_none(tmp_path, output):
    [o] = _observed(tmp_path, "vendor/bin/phpunit", output)
    assert not o.tests_ran


def test_a_php_run_teaches_the_working_form(tmp_path):
    """Sessions where `phpunit` is not on PATH and the project's own runs the tests: the fact
    injected into the next session names the form that works."""
    def cmd(command, output, code):
        return {"type": "command_execution", "command": command,
                "aggregated_output": output, "exit_code": code}

    d = EnvFactsDistiller("acme/widget", vocab=GENERIC)
    for i in range(4):
        p = str(tmp_path / f"t{i}.jsonl")
        write_codex_transcript(p, [
            {"type": "file_change", "changes": [{"path": f"src/M{i}.php", "kind": "update"}]},
            cmd("phpunit", "bash: phpunit: command not found", 127),
            cmd("vendor/bin/phpunit", PHPUNIT["ok"], 0)])
        d.render()
        d.update(p, iid=f"w-{i}", resolved=True)
    [fact] = [f for f in d.facts.values() if f.family == "form_repair"]
    assert fact.params["a"] == "phpunit"
    assert fact.working_form() == "vendor/bin/phpunit"
    assert "`phpunit …` fails here with command not found; `vendor/bin/phpunit" in d.render()
