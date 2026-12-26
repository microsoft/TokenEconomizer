"""Windows backslash paths are explicit paths, not bare commands.

`observe.is_bare` checked only for `/`, so `.venv\\Scripts\\python` and `C:\\Python312\\python.exe`
were treated as bare forms: `envfacts` would not learn them as repairs for a failing bare
`python` and treated a failing explicit Windows path as bare.
"""
import pytest

from fixtures import write_codex_transcript
from tokeneconomizer.microskills import EnvFactsDistiller, envfacts, observe


@pytest.mark.parametrize("form", [
    r".venv\Scripts\python",
    r".venv\Scripts\pytest",
    r"C:\Python312\python.exe",
    r"C:\Windows\py.exe -3 -m pytest",
    r"..\venv\Scripts\python -m pytest",
])
def test_windows_path_form_is_not_bare(form):
    assert not observe.is_bare(form)


@pytest.mark.parametrize("form, expected", [
    ("python", True),
    ("pytest", True),
    ("py -3.12 -m pytest", True),
    (".venv/bin/python", False),
    ("uv run pytest", False),
    ("conda run -n ml python", False),
])
def test_existing_bare_classification_unchanged(form, expected):
    assert observe.is_bare(form) is expected


def test_windows_python_path_repairs_bare_interpreter():
    assert envfacts._repairs(r".venv\Scripts\python", "python", "run_interpreter")
    assert envfacts._repairs(r"C:\Python312\python.exe", "python", "run_interpreter")


def test_envfacts_learns_windows_interpreter_repair(tmp_path):
    """Sessions where bare `python` fails with ModuleNotFoundError and `.venv\\Scripts\\python`
    succeeds: the learned fact names the Windows path that worked."""
    def cmd(command, output, code):
        return {"type": "command_execution", "command": command,
                "aggregated_output": output, "exit_code": code}

    d = EnvFactsDistiller("acme/widget")
    for i in range(4):
        p = str(tmp_path / f"t{i}.jsonl")
        write_codex_transcript(p, [
            {"type": "file_change", "changes": [{"path": f"pkg/m{i}.py", "kind": "update"}]},
            cmd("python -c \"import app\"", "ModuleNotFoundError: No module named 'app'", 1),
            cmd(r'.venv\Scripts\python -c "import app"', "ok", 0)])
        d.render()
        d.update(p, iid=f"w-{i}", resolved=True)
    block = d.render()
    assert r".venv\Scripts\python" in block
