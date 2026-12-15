"""Explicit exchange between two machines using one git checkout."""
import json
from contextlib import contextmanager
from pathlib import Path

import pytest

from tokeneconomizer.microskills import EnvFactsDistiller
from tokeneconomizer.microskills.envfacts import EnvFact
from tokeneconomizer.plugin import portable
from tokeneconomizer.plugin import repos
from tokeneconomizer.plugin.store import Store
from test_live_hooks import env, repo, run_session, store_for, write_session  # noqa: F401
from test_microskills_forget import CLAIM, FID, env_state, learn, te  # noqa: F401

REPAIR = {"family": "form_repair", "intent": "run_tests", "failing_form": "pytest",
          "working_form": "python -m pytest", "error": "command_missing"}
OTHER = {"form_repair:run_tests:rspec": {
    "family": "form_repair", "intent": "run_tests", "failing_form": "rspec",
    "working_form": "bundle exec rspec", "error": "command_missing"}}


@pytest.fixture
def target(repo):
    return Path(repo) / ".tokeneconomizer" / "facts.json"


def put(target, facts):
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps({"version": 1, "facts": facts}), encoding="utf-8")


def read(target):
    return json.loads(target.read_text(encoding="utf-8"))["facts"]


def test_export_then_import_needs_local_evidence(env, repo, tmp_path, te, target, monkeypatch):
    learn(env, repo, tmp_path, ["s0", "s1", "s2"])
    assert te("microskills", "export")[0] == 0
    assert read(target) == {}  # promoted, but below the firing gate
    learn(env, repo, tmp_path, ["s3"])
    assert read(target) == {}  # folding never writes the file
    assert te("microskills", "export")[0] == 0
    assert read(target) == {FID: REPAIR}
    snapshot = Path(store_for(env, repo).path(
        "portable", f"export-{portable.paths.digest(str(Path(repo).resolve()))}.json"))
    assert snapshot.is_file()
    assert not list(Path(store_for(env, repo).path("mechanisms")).glob("export-*.json"))
    original = target.read_bytes()
    assert b"\r" not in original and original.endswith(b"\n")
    assert te("microskills", "export")[0] == 0 and target.read_bytes() == original

    env["TOKENECONOMIZER_HOME"] = str(tmp_path / "second")
    monkeypatch.setenv("TOKENECONOMIZER_HOME", env["TOKENECONOMIZER_HOME"])
    assert FID not in te("microskills")[1]
    assert te("microskills", "import")[0] == 0
    code, out = te("microskills")
    assert code == 0 and FID in out and "CANDIDATE" in out and "facts.json" in out
    state = Path(env_state(env, repo))
    fact = json.loads(state.read_text())["facts"][FID]
    assert fact["life"]["confirms"] == [] and fact["life"]["fire_den"] == 0
    assert fact["params"]["b_counts"] == {} and fact["params"]["source"] == "portable"
    assert store_for(env, repo).read("injection.json") is None
    assert not learn(env, repo, tmp_path, ["s0", "s1", "s2"])
    before = state.read_bytes()
    assert te("microskills", "import")[0] == 0 and state.read_bytes() == before
    assert not learn(env, repo, tmp_path, ["s3"])
    text = learn(env, repo, tmp_path, ["s4"])
    assert CLAIM in text and ".tokeneconomizer/facts.json" in text
    assert te("microskills", "forget", FID)[0] == 0
    assert te("microskills", "import")[0] == 0
    assert not learn(env, repo, tmp_path, ["s5"])
    assert FID in json.loads(state.read_text())["forgotten"]
    assert target.read_bytes() == original


def test_a_seed_can_connect_evidence_across_sessions(env, repo, tmp_path, te, target):
    put(target, {FID: REPAIR})
    assert te("microskills", "import")[0] == 0
    for i, (cmd, output, failed) in enumerate([
            ("pytest", "bash: pytest: command not found", True),
            ("pytest", "bash: pytest: command not found", True),
            ("jest", "3 passed", False),
            ("jest", "3 passed", False),
            ("python -m pytest", "3 passed", False)]):
        path = write_session(str(tmp_path / f"t{i}.jsonl"), [
            ("run tests", [("Bash", {"command": cmd}, output, failed)])])
        start = run_session(env, repo, f"s{i}", path)
        assert CLAIM not in str(start)
    inj = store_for(env, repo).read("injection.json")
    assert CLAIM in inj["rendered"] and "jest" not in inj["rendered"]
    assert inj["facts"][FID]["fire"] == "2/5"


def test_missing_runner_alone_never_recommends_an_untried_fix(env, repo, tmp_path, te, target):
    put(target, {FID: REPAIR})
    assert te("microskills", "import")[0] == 0
    for i in range(5):
        path = write_session(str(tmp_path / f"t{i}.jsonl"), [
            ("run tests", [("Bash", {"command": "pytest"}, "bash: pytest: command not found",
                            True)])])
        run_session(env, repo, f"s{i}", path)
    inj = store_for(env, repo).read("injection.json")
    assert not inj["facts"][FID]["inject"] and FID not in inj["rendered_ids"]
    assert "python -m pytest" not in inj["rendered"]
    assert "absent_tool:pytest" in inj["rendered_ids"]


def test_seed_promotes_when_failure_and_fix_are_in_different_sessions(
        env, repo, tmp_path, te, target):
    put(target, {FID: REPAIR})
    assert te("microskills", "import")[0] == 0
    for i in range(3):
        path = write_session(str(tmp_path / f"fail{i}.jsonl"), [
            ("run tests", [("Bash", {"command": "pytest"}, "bash: pytest: command not found",
                            True)])])
        run_session(env, repo, f"fail{i}", path)
    fact = json.loads(Path(env_state(env, repo)).read_text())["facts"][FID]
    assert fact["life"]["state"] == "ACTIVE"
    assert fact["params"]["b_counts"] == {}
    path = write_session(str(tmp_path / "fixed.jsonl"), [
        ("run tests", [("Bash", {"command": "python -m pytest"}, "3 passed", False)])])
    run_session(env, repo, "fixed", path)
    injection = store_for(env, repo).read("injection.json")
    assert CLAIM in injection["rendered"]
    assert injection["facts"][FID]["fire"] == "3/4"


def test_no_automatic_import_or_activation(env, repo, tmp_path, te, target, monkeypatch):
    put(target, {FID: REPAIR})
    env["TE_MICROSKILLS"] = "off"
    monkeypatch.setenv("TE_MICROSKILLS", "off")
    assert not learn(env, repo, tmp_path, ["s0"])
    assert FID not in te("microskills")[1]
    assert te("microskills", "import")[0] == 0
    assert not learn(env, repo, tmp_path, ["s1", "s2", "s3", "s4", "s5"])
    assert "CANDIDATE" in te("microskills")[1]
    assert store_for(env, repo).read("injection.json") is None


def test_export_preserves_teammates_and_drops_own_forgotten_fact(env, repo, tmp_path, te, target):
    # First export on a second machine has no baseline, and must still preserve its teammate's ID.
    put(target, OTHER)
    learn(env, repo, tmp_path, ["s0", "s1", "s2", "s3"])
    assert not Path(store_for(env, repo).path("portable")).exists()
    assert te("microskills", "export")[0] == 0
    assert read(target) == {FID: REPAIR, **OTHER}
    assert te("microskills", "forget", FID)[0] == 0
    assert te("microskills", "export")[0] == 0
    assert read(target) == OTHER


def test_retired_seed_is_not_exported_or_revived(env, repo, tmp_path, te, target):
    put(target, {FID: REPAIR})
    assert te("microskills", "import")[0] == 0
    learn(env, repo, tmp_path, ["s0", "s1", "s2", "s3"])
    assert te("microskills", "export")[0] == 0
    for i in range(6):
        path = write_session(str(tmp_path / f"ok{i}.jsonl"), [
            ("run tests", [("Bash", {"command": "pytest"}, "3 passed", False)])])
        run_session(env, repo, f"ok{i}", path)
    assert te("microskills", "import")[0] == 0
    assert "RETIRED" in te("microskills")[1]
    assert not store_for(env, repo).read("injection.json")["rendered"]
    assert te("microskills", "export")[0] == 0 and read(target) == {}


def test_concurrent_edits_are_not_overwritten(env, repo, tmp_path, te, target):
    learn(env, repo, tmp_path, ["s0", "s1", "s2", "s3"])
    assert te("microskills", "export")[0] == 0
    put(target, {FID: dict(REPAIR, working_form="uv run pytest")})
    edited = target.read_bytes()
    assert te("microskills", "export")[0] == 0 and target.read_bytes() == edited
    assert te("microskills", "forget", FID)[0] == 0
    code, out = te("microskills", "export")
    assert code == 1 and "conflict" in out and target.read_bytes() == edited


@pytest.mark.parametrize("bad", [
    {"version": 2, "facts": {}}, {"version": True, "facts": {}},
    {"version": 1, "facts": [], "claim": "untrusted"},
    {"version": 1, "facts": {**OTHER, "env_value:HF_TOKEN": {"good": "private"}}},
    *[{"version": 1, "facts": {**OTHER, FID: dict(REPAIR, **extra)}} for extra in [
        {"claim": "arbitrary text"}, {"error": "permission_denied"}, {"working_form": []},
        {"family": "env_value"}, {"intent": "build"},
        {"failing_form": "python -m pytest"},
        {"working_form": "/opt/bin/pytest"}, {"working_form": r"C:\Python\pytest.exe"},
        {"working_form": "/Users/alice/bin/pytest"}, {"working_form": "~/bin/pytest"},
        {"working_form": "PYTEST_ADDOPTS=-x pytest"},
        {"working_form": "pytest && echo private"}, {"working_form": "pytest | cat"},
        {"working_form": "$(pytest)"}, {"working_form": "python -m pytest\nother"},
        {"working_form": "uv run --env-file x pytest"},
    ]],
])
def test_invalid_file_neither_seeds_nor_gets_overwritten(bad, te, env, repo, target):
    target.parent.mkdir()
    target.write_text(json.dumps(bad))
    before = target.read_bytes()
    assert te("microskills", "import")[0] == 1
    assert te("microskills", "export")[0] == 1
    assert target.read_bytes() == before
    assert not list(Path(store_for(env, repo).base).rglob("*.json"))


@pytest.mark.parametrize("data", [
    b'{"version":1,"facts":{},"facts":{}}', b'{', b'\xff',
    b'[' * 1500 + b']' * 1500, b' ' * (portable.MAX_BYTES + 1),
])
def test_bad_input_is_preserved(data, te, target):
    target.parent.mkdir()
    target.write_bytes(data)
    assert te("microskills", "import")[0] == 1
    assert te("microskills", "export")[0] == 1
    assert target.read_bytes() == data


def test_failed_replace_leaves_original_and_fold_intact(env, repo, tmp_path, te, target,
                                                       monkeypatch):
    put(target, OTHER)
    learn(env, repo, tmp_path, ["s0", "s1", "s2", "s3"])
    original = target.read_bytes()
    replace = portable.os.replace

    def refuse(src, dst, **kwargs):
        if Path(dst).name == "facts.json":
            raise PermissionError("read-only checkout")
        return replace(src, dst, **kwargs)

    monkeypatch.setattr(portable.os, "replace", refuse)
    assert te("microskills", "export")[0] == 1
    assert target.read_bytes() == original and list(target.parent.iterdir()) == [target]
    assert CLAIM in learn(env, repo, tmp_path, ["s4"])
    assert store_for(env, repo).read("injection.json")["sessions"] == 5


def test_busy_store_does_not_import_or_export(te, target, monkeypatch):
    put(target, OTHER)
    before = target.read_bytes()
    lock = Store.locked

    @contextmanager
    def busy(store, name="state", **kwargs):
        if name == "mechanisms":
            yield False
        else:
            with lock(store, name, **kwargs) as got:
                yield got

    monkeypatch.setattr(Store, "locked", busy)
    assert te("microskills", "import")[0] == te("microskills", "export")[0] == 1
    assert target.read_bytes() == before


def test_export_projects_only_known_shapes(env, repo, te, target):
    layer = EnvFactsDistiller("acme/widget")
    for fid, family, params in [
        ("env_value:HF_TOKEN", "env_value", {"var": "HF_TOKEN", "good": {"private": 1}}),
        ("boundary:fetch", "boundary", {"hosts": {"internal.example": 1}}),
        (FID, "form_repair", {"intent": "run_tests", "a": "pytest",
                              "error_counts": {"command_missing": 5},
                              "b_counts": {"/opt/private/bin/pytest": 5}}),
    ]:
        fact = EnvFact(fid, family, False, params)
        fact.life.state = "ACTIVE"
        fact.life.fire_den = fact.life.fire_num = 5
        layer.facts[fid] = fact
    layer.save(store_for(env, repo).ensure("mechanisms"))
    assert te("microskills", "export")[0] == 0
    assert read(target) == {}


@pytest.mark.parametrize("link_parent", [True, False])
def test_links_are_refused(tmp_path, te, target, link_parent):
    outside = tmp_path / "elsewhere" / "facts.json"
    put(outside, OTHER)
    try:
        if link_parent:
            target.parent.symlink_to(outside.parent, target_is_directory=True)
        else:
            target.parent.mkdir()
            target.symlink_to(outside)
    except OSError:
        pytest.skip("symlinks unavailable")
    assert te("microskills", "import")[0] == te("microskills", "export")[0] == 1
    assert read(outside) == OTHER


def test_no_checkout_even_with_repo_override(tmp_path, te, monkeypatch):
    monkeypatch.setenv("TOKENECONOMIZER_REPO", "https://github.com/acme/widget")
    elsewhere = tmp_path / "plain"
    elsewhere.mkdir()
    for action in ("export", "import"):
        code, out = te("--cwd", str(elsewhere), "microskills", action)
        assert code == 1 and "git checkout" in out
    assert not list(elsewhere.iterdir())


def test_repos_migration_keeps_per_host_export_baseline(tmp_path):
    source = Store(str(tmp_path / "repos" / "old" / "claude"))
    destination = Store(str(tmp_path / "repos" / "new" / "claude"))
    source.write("portable/export-checkout.json", {FID: REPAIR})
    repos._take_learned(source, destination, "acme/widget")
    assert destination.read("portable/export-checkout.json") == {FID: REPAIR}
    assert not Path(source.path("portable")).exists()
