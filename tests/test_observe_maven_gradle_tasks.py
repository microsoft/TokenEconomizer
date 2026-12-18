"""A Maven or Gradle test run with options or other goals before `test` is a test run.

The observer read `mvn test` and `./gradlew test` as test runs only when `test` came first, so
`mvn -q test`, `mvn clean test`, `./gradlew clean test` or `./gradlew --offline test` read as a
call to the package tool or were not observed at all, and `./mvnw test` was not observed. The
loop guard counts all of them (`loopguard.turn.VERIFY_RE`), but not a Maven run told to skip the
tests (`-DskipTests`, `-Dmaven.test.skip=true`) or a Gradle run that leaves the test task out
(`-x test`)."""
import pytest

from fixtures import write_codex_transcript
from tokeneconomizer.loopguard import turn
from tokeneconomizer.microskills import observe

GENERIC = observe.GENERIC

RUNS = {
    "mvn -q test": "mvn test", "mvn -B test": "mvn test", "mvn -pl core test": "mvn test",
    "mvn -Dtest=ParserTest test": "mvn test", "mvn clean test": "mvn test",
    "mvn clean test -DskipTests=false": "mvn test", "./mvnw test": "mvnw test",
    "./mvnw -q clean test": "mvnw test", "./gradlew --offline test": "gradlew test",
    "./gradlew clean test": "gradlew test", "gradle -q test": "gradle test",
    "./gradlew :core:test": "gradlew test",
    "./gradlew test --tests com.acme.ParserTest": "gradlew test",
}
NOT_RUNS = ["mvn test -DskipTests", "mvn clean test -DskipTests", "mvn -D skipTests clean test",
            "mvn clean test -Dmaven.test.skip=true", "./mvnw test -DskipTests",
            "./gradlew build -x test", "./gradlew build --exclude-task test", "mvn clean install",
            "./gradlew testClasses", "./gradlew clean build"]


@pytest.mark.parametrize("cmd", RUNS)
def test_a_test_goal_or_task_after_others_is_a_test_run(cmd):
    [o] = observe.classify_command(cmd, vocab=GENERIC)
    assert (o.intent, o.form) == ("run_tests", RUNS[cmd])


@pytest.mark.parametrize("cmd", NOT_RUNS)
def test_a_run_that_skips_or_leaves_out_the_tests_is_not(cmd):
    assert not [o for o in observe.classify_command(cmd, vocab=GENERIC)
                if o.intent == "run_tests"]


@pytest.mark.parametrize("cmd", [*RUNS, *NOT_RUNS])
def test_the_observer_and_the_loop_guard_agree(cmd):
    observed = any(o.intent == "run_tests" for o in observe.classify_command(cmd, vocab=GENERIC))
    assert observed == (turn.status_of_tests(cmd) is not None)


@pytest.mark.parametrize("cmd,read", [("mvn test", ("run_tests", "mvn test")),
                                      ("./gradlew test", ("run_tests", "gradlew test")),
                                      ("mvn clean install", ("package_tool", "mvn")),
                                      ("mvn verify", ("run_build", "mvn verify")),
                                      ("./gradlew build -x test", ("run_build", "gradlew build"))])
def test_what_was_read_before_reads_as_before(cmd, read):
    [o] = observe.classify_command(cmd, vocab=GENERIC)
    assert (o.intent, o.form) == read


def test_the_python_vocabulary_does_not_read_maven():
    assert observe.classify_command("mvn -q test", vocab=observe.PYTHON_GIT) == []


def test_a_passing_run_shows_its_form_works(tmp_path):
    p = str(tmp_path / "t.jsonl")
    out = ("[INFO] -------------------------------------------------------\n"
           "[INFO]  T E S T S\n[INFO] Running com.acme.ParserTest\n"
           "[INFO] Tests run: 3, Failures: 0, Errors: 0, Skipped: 0\n[INFO] BUILD SUCCESS\n")
    write_codex_transcript(p, [{"type": "command_execution", "command": "mvn -q clean test",
                                "aggregated_output": out, "exit_code": 0}])
    [o] = observe.observe_task(p, GENERIC)["obs"]
    assert (o.intent, o.form) == ("run_tests", "mvn test")
    assert o.tests_ran and observe.form_worked(o)
