"""`bin/rails test` is a test run.

Rails runs a project's tests with `bin/rails test [PATHS...]`, and the tests of one folder with
`bin/rails test:system`, `test:all`, `test:models` and the rest (railties'
`lib/rails/commands/test/test_command.rb`). The loop guard counts `rails test` as a test run
(`loopguard.turn.VERIFY_RE`); the observer did not observe it at all, so a Rails session's test
runs taught nothing, though their minitest summaries already read as tests that ran."""
import pytest

from fixtures import write_codex_transcript
from tokeneconomizer.loopguard import turn
from tokeneconomizer.microskills import EnvFactsDistiller, observe

GENERIC = observe.GENERIC
MINITEST = ("Running 3 tests in a single process\nRun options: --seed 4242\n\n# Running:\n\n...\n\n"
            "Finished in 0.012s, 250.0 runs/s, 250.0 assertions/s.\n"
            "3 runs, 3 assertions, 0 failures, 0 errors, 0 skips\n")


@pytest.mark.parametrize("cmd,form", [
    ("bin/rails test", "bin/rails test"),
    ("rails test", "rails test"),
    ("bin/rails test test/models/user_test.rb", "bin/rails test"),
    ("bin/rails test test/models/user_test.rb:12", "bin/rails test"),
    ("bin/rails test:system", "bin/rails test:system"),
    ("bin/rails test:all", "bin/rails test:all"),
    ("bundle exec rails test", "bundle exec rails test"),
    ("RAILS_ENV=test bin/rails test", "bin/rails test"),
    ("cd app && bin/rails test", "cd app && bin/rails test"),
])
def test_rails_test_is_a_test_run(cmd, form):
    [o] = observe.classify_command(cmd, vocab=GENERIC)
    assert (o.intent, o.form) == ("run_tests", form)
    assert turn.status_of_tests(cmd) is not None


@pytest.mark.parametrize("cmd", ["bin/rails server", "bin/rails db:migrate",
                                 "rails generate model User", "bin/rails tests",
                                 "bin/rails console"])
def test_the_other_rails_commands_are_not(cmd):
    assert observe.classify_command(cmd, vocab=GENERIC) == []
    assert turn.status_of_tests(cmd) is None


def test_the_python_vocabulary_does_not_read_ruby():
    assert observe.classify_command("bin/rails test", vocab=observe.PYTHON_GIT) == []


def test_a_passing_run_shows_its_form_works(tmp_path):
    p = str(tmp_path / "t.jsonl")
    write_codex_transcript(p, [{"type": "command_execution", "command": "bin/rails test",
                                "aggregated_output": MINITEST, "exit_code": 0}])
    [o] = observe.observe_task(p, GENERIC)["obs"]
    assert o.tests_ran and observe.form_worked(o)


def test_a_rails_app_teaches_the_working_form(tmp_path):
    """Sessions where `rails` is not on PATH and the app's `bin/rails test` passes: the fact
    injected into the next session names `bin/rails test`."""
    def cmd(command, output, code):
        return {"type": "command_execution", "command": command,
                "aggregated_output": output, "exit_code": code}

    d = EnvFactsDistiller("acme/widget", vocab=GENERIC)
    for i in range(4):
        p = str(tmp_path / f"t{i}.jsonl")
        write_codex_transcript(p, [
            {"type": "file_change", "changes": [{"path": f"app/models/m{i}.rb", "kind": "update"}]},
            cmd("rails test", "bash: rails: command not found", 127),
            cmd("bin/rails test", MINITEST, 0)])
        d.render()
        d.update(p, iid=f"w-{i}", resolved=True)
    [fact] = [f for f in d.facts.values() if f.family == "form_repair"]
    assert fact.params["a"] == "rails test"
    assert fact.working_form() == "bin/rails test"
    assert "`rails test …` fails here with command not found; `bin/rails test …` works." in d.render()
