"""`cargo nextest run` is a test run.

cargo-nextest runs a Rust project's tests with `cargo nextest run`, or its visible alias `cargo
nextest r` (`cargo-nextest/src/dispatch/app.rs`), and sums a run up as `Summary [ 0.021s] 14 tests
run: 14 passed, 177 skipped`. The loop guard counts it as a test run (`loopguard.turn.VERIFY_RE`);
the observer read it as a call to the package tool `cargo`, so its runs never showed that the
form works. `cargo nextest list` and `archive` run no tests."""
import pytest

from fixtures import write_codex_transcript
from tokeneconomizer.loopguard import turn
from tokeneconomizer.microskills import observe

GENERIC = observe.GENERIC
PASSED = ("    Starting 3 tests across 1 binary\n"
          "        PASS [   0.004s] widget parser::tests::parses_empty\n"
          "        PASS [   0.004s] widget parser::tests::parses_one\n"
          "        PASS [   0.005s] widget parser::tests::parses_two\n"
          "────────────\n     Summary [   0.006s] 3 tests run: 3 passed, 0 skipped\n")
FAILED = ("        FAIL [   0.005s] widget parser::tests::parses_two\n"
          "────────────\n     Summary [   0.006s] 3 tests run: 2 passed, 1 failed, 0 skipped\n")


def _observed(tmp_path, command, output, code=0):
    p = str(tmp_path / "t.jsonl")
    write_codex_transcript(p, [{"type": "command_execution", "command": command,
                                "aggregated_output": output, "exit_code": code}])
    return observe.observe_task(p, GENERIC)["obs"]


@pytest.mark.parametrize("cmd,form", [
    ("cargo nextest run", "cargo nextest run"),
    ("cargo nextest r", "cargo nextest run"),
    ("cargo nextest run --workspace", "cargo nextest run"),
    ("cargo nextest run -E 'test(parser)'", "cargo nextest run"),
    ("~/.cargo/bin/cargo nextest run", "cargo nextest run"),
    ("cd crates/core && cargo nextest run", "cd crates/core && cargo nextest run"),
])
def test_cargo_nextest_run_is_a_test_run(cmd, form):
    [o] = observe.classify_command(cmd, vocab=GENERIC)
    assert (o.intent, o.form) == ("run_tests", form)
    assert turn.status_of_tests(cmd) is not None


@pytest.mark.parametrize("cmd", ["cargo nextest list", "cargo nextest archive --archive-file a.tar",
                                 "cargo nextest", "cargo nextest show-config test-groups"])
def test_a_nextest_command_that_runs_no_tests_is_not_one(cmd):
    assert not [o for o in observe.classify_command(cmd, vocab=GENERIC)
                if o.intent == "run_tests"]


@pytest.mark.parametrize("cmd,read", [("cargo test", ("run_tests", "cargo test")),
                                      ("cargo build", ("run_build", "cargo build")),
                                      ("cargo add serde", ("package_tool", "cargo"))])
def test_the_other_cargo_commands_read_as_before(cmd, read):
    [o] = observe.classify_command(cmd, vocab=GENERIC)
    assert (o.intent, o.form) == read


def test_the_python_vocabulary_does_not_read_cargo():
    assert observe.classify_command("cargo nextest run", vocab=observe.PYTHON_GIT) == []


@pytest.mark.parametrize("output,code", [(PASSED, 0), (FAILED, 100)])
def test_its_summary_shows_the_tests_ran(tmp_path, output, code):
    [o] = _observed(tmp_path, "cargo nextest run", output, code)
    assert o.intent == "run_tests" and o.tests_ran


def test_a_passing_run_shows_its_form_works(tmp_path):
    [o] = _observed(tmp_path, "cargo nextest run", PASSED)
    assert observe.form_worked(o)
