"""`make` with its options or variables before the `test` target is a test run.

The observer read `make test` as a test run only when `test` came right after `make`, so `make
-j8 test`, `make -C build test` or `make V=1 test` read as a build with the form `make`, while the
loop guard counts each of them (`loopguard.turn.VERIFY_RE`, `tests/test_loopguard_make_options.py`).
make's options that choose where it runs and which makefile it reads (`-C`, `-f`,
`--directory`, `--file`) stay in the form, as a `cd` does; the others (`-j8`, `-k`, `V=1`) do not.
`make check` stays a build, as before."""
import pytest

from fixtures import write_codex_transcript
from tokeneconomizer.loopguard import turn
from tokeneconomizer.microskills import EnvFactsDistiller, observe

GENERIC = observe.GENERIC

RUNS = {
    "make -j8 test": "make test", "make -j 4 test": "make test", "make -k test": "make test",
    "make V=1 test": "make test", "make -j$(nproc) test": "make test",
    "make -C build test": "make -C build test", "make -Cbuild test": "make -Cbuild test",
    "make --directory=build test": "make --directory=build test",
    "make -f ci.mk test": "make -f ci.mk test",
    "make -s -C build V=1 test": "make -C build test",
    "cd app && make -j4 test": "cd app && make test",
}
BUILDS = ["make", "make -C build", "make install", "make clean test", "make -C build all",
          "make -j8 all"]


@pytest.mark.parametrize("cmd", RUNS)
def test_options_before_the_test_target_make_a_test_run(cmd):
    [o] = observe.classify_command(cmd, vocab=GENERIC)
    assert (o.intent, o.form) == ("run_tests", RUNS[cmd])
    assert turn.status_of_tests(cmd) is not None


@pytest.mark.parametrize("cmd", BUILDS)
def test_another_first_target_is_a_build(cmd):
    [o] = observe.classify_command(cmd, vocab=GENERIC)
    assert o.intent == "run_build"
    assert turn.status_of_tests(cmd) is None


@pytest.mark.parametrize("cmd,read", [("make test", ("run_tests", "make test")),
                                      ("make check", ("run_build", "make check")),
                                      ("make -j8 check", ("run_build", "make")),
                                      ("make build", ("run_build", "make build"))])
def test_what_was_read_before_reads_as_before(cmd, read):
    [o] = observe.classify_command(cmd, vocab=GENERIC)
    assert (o.intent, o.form) == read


def test_the_python_vocabulary_is_unchanged():
    assert observe.classify_command("make -j8 test", vocab=observe.PYTHON_GIT) == []


def test_a_project_tested_from_its_build_folder_teaches_the_working_form(tmp_path):
    """Sessions where `pytest` is not on PATH and `make -C build test` passes: the fact injected
    into the next session names `make -C build test`."""
    def cmd(command, output, code):
        return {"type": "command_execution", "command": command,
                "aggregated_output": output, "exit_code": code}

    d = EnvFactsDistiller("acme/widget", vocab=GENERIC)
    for i in range(4):
        p = str(tmp_path / f"t{i}.jsonl")
        write_codex_transcript(p, [
            {"type": "file_change", "changes": [{"path": f"src/widget/m{i}.py", "kind": "update"}]},
            cmd("pytest -q", "bash: pytest: command not found", 127),
            cmd("make -j4 -C build test", "....\n4 passed in 0.21s\n", 0)])
        d.render()
        d.update(p, iid=f"w-{i}", resolved=True)
    [fact] = [f for f in d.facts.values() if f.family == "form_repair"]
    assert fact.params["a"] == "pytest"
    assert fact.working_form() == "make -C build test"
    assert "`pytest …` fails here with command not found; `make -C build test …` works." in d.render()
