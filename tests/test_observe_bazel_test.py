"""`bazel test` is a test run, and Bazel's summary shows the tests ran.

`bazel` was among the build heads only, so `bazel test //...` was observed as a build with the
form `bazel`, the same as `bazel build //...`, while the loop guard counts it as a test run.
`bazel` now sits among the task heads too, as `make` does: `bazel test` is a test run and
`bazel build` a build, each with its own form. Bazel ends a test run with `Executed N out of M
tests: ...` (`TerminalTestResultNotifier`), counting cached results among those that pass."""
import pytest

from fixtures import write_codex_transcript
from tokeneconomizer.loopguard import turn
from tokeneconomizer.microskills import observe

GENERIC = observe.GENERIC

RAN = {
    "one passes": "//pkg:parser_test    PASSED in 0.3s\n\nExecuted 1 out of 1 test: "
                  "1 test passes.\n",
    "cached": "//pkg:a_test    (cached) PASSED in 0.3s\n//pkg:b_test    (cached) PASSED in 0.2s\n"
              "\nExecuted 0 out of 2 tests: 2 tests pass.\n",
    "one fails": "//pkg:a_test    PASSED in 0.3s\n//pkg:b_test    FAILED in 0.4s\n\n"
                 "Executed 2 out of 2 tests: 1 test passes and 1 fails locally.\n",
    "fail remotely": "Executed 3 out of 3 tests: 3 fail remotely.\n",
}
NONE_RAN = {
    "failed to build": "Executed 0 out of 1 test: 1 fails to build.\n",
    "skipped": "Executed 0 out of 2 tests: 2 were skipped.\n",
    "no targets": "ERROR: No test targets were found, yet testing was requested\n",
}


def _observed(tmp_path, command, output, code=0):
    p = str(tmp_path / "t.jsonl")
    write_codex_transcript(p, [{"type": "command_execution", "command": command,
                                "aggregated_output": output, "exit_code": code}])
    return observe.observe_task(p, GENERIC)["obs"]


@pytest.mark.parametrize("cmd", ["bazel test //...", "bazel test //pkg:parser_test",
                                 "bazel test --config=ci --test_output=errors //..."])
def test_bazel_test_is_a_test_run(cmd):
    [o] = observe.classify_command(cmd, vocab=GENERIC)
    assert (o.intent, o.form) == ("run_tests", "bazel test")
    assert turn.status_of_tests(cmd) == "own"


@pytest.mark.parametrize("cmd,form", [("bazel build //...", "bazel build"),
                                      ("bazel run //:app", "bazel"),
                                      ("bazel query //...", "bazel"),
                                      ("make test", "make test"), ("make build", "make build"),
                                      ("make", "make")])
def test_the_other_bazel_and_make_commands_are_builds(cmd, form):
    [o] = observe.classify_command(cmd, vocab=GENERIC)
    assert o.form == form
    assert o.intent == ("run_tests" if cmd == "make test" else "run_build")


@pytest.mark.parametrize("name", RAN)
def test_bazels_summary_shows_the_tests_ran(tmp_path, name):
    [o] = _observed(tmp_path, "bazel test //...", RAN[name])
    assert o.intent == "run_tests" and o.tests_ran


@pytest.mark.parametrize("name", NONE_RAN)
def test_a_run_that_ran_no_test_shows_none(tmp_path, name):
    [o] = _observed(tmp_path, "bazel test //...", NONE_RAN[name], 1)
    assert not o.tests_ran


def test_a_passing_run_shows_the_form_works(tmp_path):
    [o] = _observed(tmp_path, "bazel test //...", RAN["one passes"])
    assert observe.form_worked(o)


def test_a_missing_bazel_is_a_test_runner_missing(tmp_path):
    [o] = _observed(tmp_path, "bazel test //...", "bash: bazel: command not found\n", 127)
    assert (o.intent, o.outcome) == ("run_tests", "command_missing")
    assert observe.form_failed(o)


def test_the_generic_reading_alone_knows_bazel():
    assert observe.classify_command("bazel test //...", vocab=observe.PYTHON_GIT) == []
