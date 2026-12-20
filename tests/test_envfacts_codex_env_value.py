"""A Codex session runs every command through a shell wrapper (`/bin/bash -lc '<cmd>'` in
`codex exec --json`, `["bash", "-lc", "<cmd>"]` in a rollout). The variable a command sets is
read past that wrapper, as the command itself is, so Codex learns what Claude Code learns."""
import pytest

from tokeneconomizer.microskills import envfacts as ef, observe
from tokeneconomizer.trace.codex import _command_text
from fixtures import write_claude_transcript, write_codex_transcript

NEED = ("Traceback (most recent call last):\n  ...\nRuntimeError: settings are missing. Define "
        "the environment variable APP_SETTINGS before importing app.")
BAD = "python -c 'import app; app.run()'"
GOOD = "APP_SETTINGS=conf.dev python -c 'import app; app.run()'"
CLAIM = ("Code that imports the project needs `APP_SETTINGS` set here: "
         "`APP_SETTINGS=conf.dev` works.")


WRAPS = {
    "exec": lambda script: _command_text(["/bin/bash", "-lc", script]),
    "rollout": lambda script: _command_text(["bash", "-lc", script]),
    "zsh": lambda script: _command_text(["zsh", "-lc", script]),
}


def _codex(tmp_path, i, wrap, calls):
    items = [{"type": "file_change", "changes": [{"path": f"app/m{i}.py", "kind": "update"}]}]
    items += [{"type": "command_execution", "command": wrap(cmd), "aggregated_output": out,
               "exit_code": code} for cmd, out, code in calls]
    return write_codex_transcript(str(tmp_path / f"c{i}.jsonl"), items)


def _stream(paths):
    d = ef.EnvFactsDistiller("acme/app", vocab=observe.GENERIC)
    for i, p in enumerate(paths):
        d.render()
        d.update(p, iid=f"t{i}")
    return d, d.render()


@pytest.mark.parametrize("wrap", sorted(WRAPS))
def test_a_wrapped_command_that_sets_the_variable_is_read(tmp_path, wrap):
    p = _codex(tmp_path, 0, WRAPS[wrap], [(BAD, NEED, 1), (GOOD, "ran", 0)])
    env = observe.observe_task(p, observe.GENERIC)["env"]
    assert [c["sets"] for c in env] == [{}, {"APP_SETTINGS": "conf.dev"}]
    assert env[1]["ok"]


def test_a_codex_session_learns_the_variable_claude_code_learns(tmp_path):
    claude = [write_claude_transcript(str(tmp_path / f"a{i}.jsonl"), [
        ("Edit", {"file_path": f"/r/app/m{i}.py", "old_string": "a", "new_string": "b"}, "ok"),
        ("Bash", {"command": BAD}, NEED), ("Bash", {"command": GOOD}, "ran")]) for i in range(5)]
    codex = [_codex(tmp_path, i, WRAPS["exec"], [(BAD, NEED, 1), (GOOD, "ran", 0)])
             for i in range(5)]
    dc, rc = _stream(claude)
    dx, rx = _stream(codex)
    assert CLAIM in rc
    assert CLAIM in rx
    assert dx.facts["env_value:APP_SETTINGS"].state == dc.facts["env_value:APP_SETTINGS"].state


def test_a_value_exported_or_set_in_the_code_inside_the_wrapper_is_read(tmp_path):
    code = "import os; os.environ.setdefault(\"APP_SETTINGS\", \"conf.dev\"); import app"
    p = _codex(tmp_path, 0, WRAPS["exec"], [
        (BAD, NEED, 1), ("export APP_SETTINGS=conf.dev && " + BAD, "ran", 0),
        (f"python -c '{code}'", "ran", 0)])
    env = observe.observe_task(p, observe.GENERIC)["env"]
    assert [c["sets"] for c in env[1:]] == [{"APP_SETTINGS": "conf.dev"}] * 2


def test_a_value_that_failed_inside_the_wrapper_is_not_taken_to_work(tmp_path):
    bad_value = "APP_SETTINGS=conf.missing " + BAD
    codex = [_codex(tmp_path, i, WRAPS["exec"], [
        (BAD, NEED, 1), (bad_value, "Traceback (most recent call last):\nModuleNotFoundError: "
                                    "No module named 'conf.missing'", 1)]) for i in range(5)]
    d, rendered = _stream(codex)
    assert "env_value:APP_SETTINGS" not in d.facts
    assert "APP_SETTINGS" not in rendered


def test_an_unwrapped_command_is_read_as_before():
    ec = observe._env_calls(GOOD, "ran", True)
    assert ec == {"need": [], "sets": {"APP_SETTINGS": "conf.dev"}, "ok": True}
