"""`hatch test` is a test run.

Hatch 1.10 and later run the project's tests with `hatch test`, pytest in Hatch's own test
environment (`src/hatch/cli/test/__init__.py`). The observer read `hatch run pytest` as a test run
but not `hatch test`, which it did not observe at all, while the loop guard counts it
(`loopguard.turn.VERIFY_RE`). Its `-s`/`--show` only shows the environments and runs nothing;
click lets short flags combine (`-ps`), and what follows `--` goes to pytest (`-- -s` is pytest's)."""
import pytest

from fixtures import write_codex_transcript
from tokeneconomizer.loopguard import turn
from tokeneconomizer.microskills import EnvFactsDistiller, observe

GENERIC = observe.GENERIC
RUNS = ["hatch test", "hatch test tests/test_parser.py", "hatch test -c", "hatch test --cover -p",
        "hatch test -py 3.12", "hatch test -i py=3.11 -x feature=slow", "hatch test --all",
        "hatch test -- -s -k slow", "hatch test --retries 2 -r"]
NOT_RUNS = ["hatch test --show", "hatch test -s", "hatch test -ps", "hatch test --all --show",
            "hatch tests", "hatch build", "hatch env show"]


@pytest.mark.parametrize("vocab", [GENERIC, observe.PYTHON_GIT])
@pytest.mark.parametrize("cmd", RUNS)
def test_hatch_test_is_a_test_run(cmd, vocab):
    [o] = observe.classify_command(cmd, vocab=vocab)
    assert (o.intent, o.form) == ("run_tests", "hatch test")


@pytest.mark.parametrize("cmd", NOT_RUNS)
def test_a_hatch_command_that_runs_no_tests_is_not_one(cmd):
    assert not [o for o in observe.classify_command(cmd, vocab=GENERIC)
                if o.intent == "run_tests"]


@pytest.mark.parametrize("cmd", RUNS + NOT_RUNS)
def test_the_observer_and_the_loop_guard_agree(cmd):
    observed = any(o.intent == "run_tests" for o in observe.classify_command(cmd, vocab=GENERIC))
    assert observed == (turn.status_of_tests(cmd) is not None)


def test_the_form_keeps_how_hatch_was_called():
    [o] = observe.classify_command("~/.local/bin/hatch test -c", vocab=GENERIC)
    assert o.form == "~/.local/bin/hatch test"
    [o] = observe.classify_command("cd pkg && hatch test", vocab=GENERIC)
    assert o.form == "cd pkg && hatch test"


def test_hatch_run_is_read_as_before():
    [o] = observe.classify_command("hatch run pytest -q", vocab=GENERIC)
    assert (o.intent, o.form) == ("run_tests", "hatch run pytest")


def test_a_hatch_project_teaches_the_working_form(tmp_path):
    """Sessions where `pytest` is not on PATH and `hatch test` passes: the fact injected into the
    next session names `hatch test`."""
    def cmd(command, output, code):
        return {"type": "command_execution", "command": command,
                "aggregated_output": output, "exit_code": code}

    d = EnvFactsDistiller("acme/widget", vocab=GENERIC)
    for i in range(4):
        p = str(tmp_path / f"t{i}.jsonl")
        write_codex_transcript(p, [
            {"type": "file_change", "changes": [{"path": f"src/widget/m{i}.py", "kind": "update"}]},
            cmd("pytest -q", "bash: pytest: command not found", 127),
            cmd("hatch test", "....\n4 passed in 0.12s\n", 0)])
        d.render()
        d.update(p, iid=f"w-{i}", resolved=True)
    [fact] = [f for f in d.facts.values() if f.family == "form_repair"]
    assert fact.params["a"] == "pytest"
    assert fact.working_form() == "hatch test"
    assert "`pytest …` fails here with command not found; `hatch test …` works." in d.render()
