import importlib.util
import json
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "install_antigravity", ROOT / "scripts" / "install_antigravity.py"
)
installer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(installer)


def _plugin(path, name="tokeneconomizer", marker="new"):
    manifest = path / ".antigravity-plugin" / "plugin.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"name": name}), encoding="utf-8")
    (path / "marker.txt").write_text(marker, encoding="utf-8")
    return path


def test_install_without_agy_targets_global_plugin_folder(tmp_path, monkeypatch, capsys):
    source = _plugin(tmp_path / "bundle" / "tokeneconomizer")
    monkeypatch.setattr(installer, "_build_bundle", lambda _destination: source)
    monkeypatch.setattr(installer, "_agy", lambda: None)
    home = tmp_path / "home"
    monkeypatch.setattr(installer.Path, "home", staticmethod(lambda: home))

    installer.install()

    installed = home / ".gemini" / "config" / "plugins" / "tokeneconomizer"
    assert "agy was not found" in capsys.readouterr().out
    assert installer._target(None) == installed
    assert (installed / "marker.txt").read_text(encoding="utf-8") == "new"


def test_project_install_places_self_contained_plugin_in_workspace(tmp_path, monkeypatch):
    source = _plugin(tmp_path / "bundle" / "tokeneconomizer")
    monkeypatch.setattr(installer, "_build_bundle", lambda _destination: source)
    monkeypatch.setattr(installer, "_agy", lambda: None)
    workspace = tmp_path / "workspace"

    installer.install(workspace)

    installed = workspace / ".agents" / "plugins" / "tokeneconomizer"
    assert (installed / "marker.txt").read_text(encoding="utf-8") == "new"


def test_install_updates_only_a_token_economizer_plugin(tmp_path):
    source = _plugin(tmp_path / "bundle" / "tokeneconomizer", marker="updated")
    target = _plugin(tmp_path / "plugins" / "tokeneconomizer", marker="old")

    installer._replace_plugin(source, target)

    assert (target / "marker.txt").read_text(encoding="utf-8") == "updated"


def test_install_refuses_to_replace_another_plugin(tmp_path):
    source = _plugin(tmp_path / "bundle" / "tokeneconomizer")
    target = _plugin(tmp_path / "plugins" / "other-plugin", name="other-plugin")

    with pytest.raises(RuntimeError, match="Refusing to replace"):
        installer._replace_plugin(source, target)

    assert (target / "marker.txt").read_text(encoding="utf-8") == "new"


def test_antigravity_bundle_includes_native_plugin_components(tmp_path):
    plugin = installer._build_bundle(tmp_path / "bundle")
    manifest = json.loads(
        (plugin / ".antigravity-plugin" / "plugin.json").read_text(encoding="utf-8")
    )

    assert len(manifest["suggestedPrompts"]) <= 3
    assert (plugin / manifest["logo"]).is_file()
    assert (plugin / "hooks.json").is_file()
    assert (plugin / "agents" / "token-economizer-guide.md").is_file()
    assert (plugin / "rules" / "token-economizer.md").is_file()
    assert manifest["skills"] == "./antigravity-skills"
    for skill in ("te-status", "te-microskills", "te-config"):
        skill_file = plugin / "antigravity-skills" / skill / "SKILL.md"
        assert skill_file.is_file()
        assert f"name: {skill}" in skill_file.read_text(encoding="utf-8")
