"""Offline OpenClaw replay. Exercise the installed entry and real Python launcher."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js is required for OpenClaw")
def test_openclaw_hooks(tmp_path):
    subprocess.run([sys.executable, "scripts/build_plugin.py", "--openclaw", "--out", str(tmp_path)],
                   cwd=ROOT, check=True)
    package = tmp_path / "tokeneconomizer"
    entry = package / "openclaw" / "index.mjs"
    assert (package / "openclaw.plugin.json").exists()
    env = dict(os.environ, TE_OPENCLAW_TEST_ENTRY=str(entry), TE_PYTHON=sys.executable)
    for name in ("TE_SIDECALL", "TE_DISABLE", "TE_CORE_PATH"):
        env.pop(name, None)
    subprocess.run(["node", "--test", "tests/openclaw.test.mjs"], cwd=ROOT, env=env,
                   timeout=60, check=True)


def test_build_preserves_unrelated_directory(tmp_path):
    package = tmp_path / "tokeneconomizer"
    package.mkdir()
    original = package / "source.py"
    original.write_text("original")
    result = subprocess.run([sys.executable, "scripts/build_plugin.py", "--openclaw",
                             "--out", str(tmp_path)], cwd=ROOT, capture_output=True)
    assert result.returncode != 0
    assert original.read_text() == "original"
