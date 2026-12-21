"""An absent tool is contradicted by any working run of it, including one through a subcommand:
`make lint` runs `make` and `npm run build` runs `npm`, though their forms end in the subcommand.
Learned while the tool was missing, the fact retires once the tool works, and is not counted
as confirmed by the very runs that show it works."""
import pytest

from tokeneconomizer.microskills import GENERIC, envfacts as ef, observe
from fixtures import write_claude_transcript

MISSING = {
    "make": ("make", "Exit code 127\nbash: make: command not found"),
    "npm": ("npm ls", "Exit code 127\nbash: npm: command not found"),
}
WORKS = [
    ("make", "make lint", "clang-tidy src/*.c\nlint ok"),
    ("make", "make test", "./run_tests\n100% tests passed, 0 tests failed out of 12"),
    ("make", "/usr/bin/make lint", "clang-tidy src/*.c\nlint ok"),
    ("npm", "npm run build", "> app@1.0.0 build\n> tsc -p .\n"),
    ("npm", "npm test", "Tests:       4 passed, 4 total\n"),
]


def _edit(i):
    return ("Edit", {"file_path": f"/r/src/m{i}.c", "old_string": "a", "new_string": "b"}, "ok")


def _learned(tmp_path, tool):
    cmd, out = MISSING[tool]
    d = ef.EnvFactsDistiller("acme/app", vocab=GENERIC)
    for i in range(4):
        d.render()
        d.update(write_claude_transcript(str(tmp_path / f"a{i}.jsonl"),
                                         [_edit(i), ("Bash", {"command": cmd}, out)]), iid=f"a{i}")
    assert d.facts[f"absent_tool:{tool}"].state == "ACTIVE"
    return d


def _later(d, tmp_path, i, calls):
    d.render()
    d.update(write_claude_transcript(str(tmp_path / f"b{i}.jsonl"), [_edit(i)] + calls),
             iid=f"b{i}")


@pytest.mark.parametrize("tool,cmd,out", WORKS)
def test_a_subcommand_that_works_retires_the_absent_tool(tmp_path, tool, cmd, out):
    d = _learned(tmp_path, tool)
    _later(d, tmp_path, 9, [("Bash", {"command": cmd}, out)])
    assert d.last_digest["verdicts"][f"absent_tool:{tool}"][0] == "contradict"
    assert d.facts[f"absent_tool:{tool}"].state == "RETIRED"
    assert f"`{tool} …` fails here" not in d.render()


def test_working_runs_do_not_confirm_the_absent_tool(tmp_path):
    d = _learned(tmp_path, "make")
    f = d.facts["absent_tool:make"]
    confirms = len(f.life.confirms)
    for i in range(10, 14):
        _later(d, tmp_path, i, [("Bash", {"command": "make lint"}, "lint ok"),
                                ("Bash", {"command": "make test"}, "100% tests passed, 0 tests "
                                                                   "failed out of 12")])
        assert d.last_digest["verdicts"]["absent_tool:make"][0] != "confirm"
    assert len(f.life.confirms) == confirms


@pytest.mark.parametrize("tool,cmd,out", WORKS)
def test_the_fact_is_not_learned_where_a_subcommand_worked(tmp_path, tool, cmd, out):
    missing, err = MISSING[tool]
    d = ef.EnvFactsDistiller("acme/app", vocab=GENERIC)
    for i in range(4):
        d.render()
        d.update(write_claude_transcript(str(tmp_path / f"c{i}.jsonl"), [
            _edit(i), ("Bash", {"command": missing}, err), ("Bash", {"command": cmd}, out)]),
            iid=f"c{i}")
    assert f"absent_tool:{tool}" not in d.facts


def test_another_tool_working_still_confirms_it(tmp_path):
    """`make` is still missing: a session that ran another check without it does without it,
    and neither `ruff` nor `python -m pytest` running says anything about `make`."""
    d = _learned(tmp_path, "make")
    _later(d, tmp_path, 9, [("Bash", {"command": "ruff check ."}, "All checks passed!"),
                            ("Bash", {"command": "python -m pytest -q"}, "3 passed in 0.1s")])
    assert d.last_digest["verdicts"]["absent_tool:make"] == ("confirm", True, True)
    assert d.facts["absent_tool:make"].state == "ACTIVE"


def test_a_form_names_the_tool_it_runs_and_the_command_it_started():
    def tools(cmd):
        return [ef._tools_of(o) for o in observe.classify_command(cmd, vocab=GENERIC)]
    assert tools("make lint") == [{"lint", "make"}]
    assert tools("npm run build") == [{"build", "npm"}]
    assert tools("python -m pytest") == [{"pytest", "python"}]
    assert tools("npx ruff check .") == [{"ruff"}]
    assert tools(".venv/bin/ruff check .") == [{"ruff"}]
