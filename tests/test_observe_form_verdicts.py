"""What one observed run says about its form: `form_failed`, `form_worked`, `envfacts.typed_ok`.

Every environment-fact family decides by these three. A form failed when the run stopped at an
infrastructure error (the module, the command or the script missing, a usage error, permission
denied), but not when the runner started and rejected what it was given: a test label it could
not load, or an option it does not take. A form worked when it ran and, for a test run, when its
output shows tests running. It worked as typed when no `VAR=value` before it had to help."""
import pytest

from fixtures import write_codex_transcript
from tokeneconomizer.microskills import observe
from tokeneconomizer.microskills.envfacts import typed_ok

GENERIC = observe.GENERIC


def _obs(intent="run_interpreter", outcome="ran", *, tests_ran=False, label_err=False,
         env=False):
    o = observe.Observation(0, intent, "python", "python", "", "python")
    o.outcome, o.tests_ran, o.label_err, o.env = outcome, tests_ran, label_err, env
    return o


def _observed(tmp_path, command, output, exit_code=0):
    p = str(tmp_path / "t.jsonl")
    write_codex_transcript(p, [{"type": "command_execution", "command": command,
                                "aggregated_output": output, "exit_code": exit_code}])
    [o] = [o for o in observe.observe_task(p, GENERIC)["obs"] if o.intent == "run_tests"]
    return o


# ---- form_failed -----------------------------------------------------------------------------
@pytest.mark.parametrize("outcome", sorted(observe.FORM_ERRORS))
def test_an_infrastructure_error_is_a_failure_of_the_form(outcome):
    assert observe.form_failed(_obs("run_interpreter", outcome))
    assert observe.form_failed(_obs("package_tool", outcome))


@pytest.mark.parametrize("outcome", ["ran", None, *sorted(observe.NETWORK_ERRORS)])
def test_a_run_or_a_network_error_is_not(outcome):
    assert not observe.form_failed(_obs("run_interpreter", outcome))


@pytest.mark.parametrize("outcome", sorted(observe.FORM_ERRORS))
def test_a_label_the_runner_could_not_load_is_not(outcome):
    assert not observe.form_failed(_obs("run_tests", outcome, label_err=True))


def test_a_usage_error_is_not_when_a_test_runner_gives_it():
    assert not observe.form_failed(_obs("run_tests", "usage_error"))
    assert observe.form_failed(_obs("run_interpreter", "usage_error"))
    assert observe.form_failed(_obs("run_tests", "command_missing"))
    assert observe.form_failed(_obs("run_tests", "module_missing"))


# ---- form_worked and typed_ok ----------------------------------------------------------------
def test_a_command_that_ran_worked():
    assert observe.form_worked(_obs("run_interpreter", "ran"))
    assert observe.form_worked(_obs("package_tool", "ran"))


def test_a_test_run_worked_only_when_tests_ran():
    assert not observe.form_worked(_obs("run_tests", "ran"))
    assert observe.form_worked(_obs("run_tests", "ran", tests_ran=True))


@pytest.mark.parametrize("outcome", [None, "command_missing", "module_missing",
                                     "connection_refused"])
def test_a_command_that_did_not_run_did_not_work(outcome):
    assert not observe.form_worked(_obs("run_interpreter", outcome))
    assert not observe.form_worked(_obs("run_tests", outcome, tests_ran=True))


def test_a_form_helped_by_an_assignment_did_not_work_as_typed():
    assert typed_ok(_obs("run_tests", "ran", tests_ran=True))
    assert not typed_ok(_obs("run_tests", "ran", tests_ran=True, env=True))
    assert not typed_ok(_obs("run_tests", "ran", tests_ran=False))
    assert not typed_ok(_obs("run_interpreter", "command_missing"))


# ---- read off recorded runs ------------------------------------------------------------------
def test_a_passing_test_run_worked_as_typed(tmp_path):
    o = _observed(tmp_path, "pytest -q", "...\n3 passed in 0.10s\n")
    assert observe.form_worked(o) and typed_ok(o) and not observe.form_failed(o)


def test_a_run_whose_output_was_filtered_away_proves_nothing(tmp_path):
    o = _observed(tmp_path, "pytest -q 2>&1 | grep FAILED", "")
    assert o.outcome == "ran"
    assert not observe.form_worked(o) and not observe.form_failed(o)


def test_a_missing_runner_is_a_failure_of_the_form(tmp_path):
    o = _observed(tmp_path, "pytest -q", "bash: line 1: pytest: command not found\n", 127)
    assert o.outcome == "command_missing"
    assert observe.form_failed(o) and not observe.form_worked(o)


def test_a_label_the_runner_could_not_import_is_not_a_failure_of_the_form(tmp_path):
    o = _observed(tmp_path, "python tests/runtests.py widget.tests.test_parser",
                  "ModuleNotFoundError: No module named 'widget'\n", 1)
    assert o.outcome == "module_missing" and o.label_err
    assert not observe.form_failed(o)


def test_an_option_the_runner_does_not_take_is_not_a_failure_of_the_form(tmp_path):
    o = _observed(tmp_path, "python tests/runtests.py -k parser",
                  "usage: runtests.py [-h] [-v {0,1,2,3}] [module ...]\n"
                  "runtests.py: error: unrecognized arguments: -k\n", 2)
    assert o.outcome == "usage_error"
    assert not observe.form_failed(o)


def test_a_run_that_needed_an_assignment_worked_but_not_as_typed(tmp_path):
    o = _observed(tmp_path, "PYTHONPATH=src pytest -q", "...\n3 passed in 0.10s\n")
    assert o.env
    assert observe.form_worked(o) and not typed_ok(o)
