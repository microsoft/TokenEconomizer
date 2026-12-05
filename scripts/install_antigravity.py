#!/usr/bin/env python3
"""Install TokenEconomizer as a user-level or workspace-level Antigravity plugin."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import uuid


ROOT = Path(__file__).resolve().parents[1]
PLUGIN_NAME = "tokeneconomizer"


def _manifest(plugin_dir):
    for candidate in (plugin_dir / ".antigravity-plugin" / "plugin.json",
                     plugin_dir / "plugin.json"):
        try:
            with candidate.open(encoding="utf-8") as fh:
                data = json.load(fh)
        except FileNotFoundError:
            continue
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Invalid plugin manifest at {candidate}: {exc}") from exc
        if isinstance(data, dict):
            return data
    return {}


def _target(project):
    if project:
        return project.expanduser().resolve() / ".agents" / "plugins" / PLUGIN_NAME
    return Path.home() / ".gemini" / "config" / "plugins" / PLUGIN_NAME


def _check_version():
    if sys.version_info < (3, 10):
        raise SystemExit("TokenEconomizer needs Python 3.10 or newer.")


def _build_bundle(destination):
    subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "build_plugin.py"), "--out",
         str(destination)],
        check=True,
    )
    plugin_dir = destination / PLUGIN_NAME
    if _manifest(plugin_dir).get("name") != PLUGIN_NAME:
        raise RuntimeError(f"Built plugin manifest is missing or invalid: {plugin_dir}")
    return plugin_dir


def _validate_target(target):
    if target.is_symlink():
        raise RuntimeError(f"Refusing to replace a symlink: {target}")
    if target.exists() and _manifest(target).get("name") != PLUGIN_NAME:
        raise RuntimeError(
            f"Refusing to replace a directory that is not a {PLUGIN_NAME} plugin: {target}"
        )


def _replace_plugin(source, target):
    parent = target.parent
    parent.mkdir(parents=True, exist_ok=True)
    _validate_target(target)

    staging_root = Path(tempfile.mkdtemp(prefix=f".{PLUGIN_NAME}-install-", dir=parent))
    staged = staging_root / PLUGIN_NAME
    backup = None
    try:
        shutil.copytree(source, staged)
        if target.exists():
            backup = parent / f".{PLUGIN_NAME}-backup-{uuid.uuid4().hex}"
            os.replace(target, backup)
        try:
            os.replace(staged, target)
        except OSError:
            if backup is not None:
                os.replace(backup, target)
                backup = None
            raise
        if backup is not None:
            shutil.rmtree(backup)
    finally:
        if staging_root.exists():
            shutil.rmtree(staging_root)


def _agy():
    return shutil.which("agy")


def install(project=None):
    target = _target(project)
    _validate_target(target)
    agy = _agy()

    with tempfile.TemporaryDirectory(prefix="tokeneconomizer-antigravity-") as temp:
        plugin_dir = _build_bundle(Path(temp) / "bundle")
        if agy:
            subprocess.run([agy, "plugin", "validate", "--strict", str(plugin_dir)],
                           check=True)
        _replace_plugin(plugin_dir, target)

    print(f"Installed {PLUGIN_NAME} to {target}")
    if agy and project is None:
        subprocess.run([agy, "plugin", "enable", PLUGIN_NAME], check=True)
    else:
        if not agy:
            print("agy was not found; no CLI is required for installation.")
        print("Open Antigravity > Customizations > Installed, enable TokenEconomizer,")
        print("then start a new conversation.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--project", type=Path,
        help="install only in this workspace (under .agents/plugins/)",
    )
    args = parser.parse_args(argv)
    _check_version()
    install(args.project)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"TokenEconomizer install failed: {exc}", file=sys.stderr)
        sys.exit(1)
