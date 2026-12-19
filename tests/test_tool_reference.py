"""Run the portable description lookup helper from the installed plugin layout."""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


def test_repair_description_id_in_bundle(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("needs Node.js")
    root = Path(__file__).resolve().parents[1]
    subprocess.run([sys.executable, str(root / "scripts" / "build_plugin.py"), "--out",
                    str(tmp_path / "market")], check=True, capture_output=True)
    subprocess.run([node, "--input-type=module", "-"], cwd=tmp_path / "market" / "tokeneconomizer",
                   check=True, text=True, input=r"""
import assert from "node:assert/strict";
import { repairDescriptionId as repair } from "./shared/tool-reference.mjs";

function check(candidateId, tail, expected, parts) {
  const id = candidateId + tail;
  const lookup = Object.freeze({ id, status: "unknown", candidateId });
  assert.equal(repair(id, lookup, parts), expected);
  for (const status of ["found", "ambiguous", "error", undefined]) {
    assert.equal(repair(id, { ...lookup, status }, parts), undefined);
  }
  assert.equal(repair(id, { ...lookup, id: "another request" }, parts), undefined);
  assert.equal(repair(id, { ...lookup, candidateId: "other" }, parts), undefined);
  assert.equal(repair(id, undefined, parts), undefined);
}

for (const name of ["weather", "weather.daily", "mcp:example:example__daily"]) {
  check(name, " extra detail", name);
  check(name, "\nsecond line", name);
  for (const tail of ["", " ", "-typo", " other__tool", " other.find", " mcp:other:tool", " detail: x"]) {
    check(name, tail, undefined);
  }
}
const target = "notes-archive__find_by_key";
const parts = { namespaceSuffix: "archive", localName: "find_by_key" };
const repeated = "-archive__find_by_key";
const runaway = (repeated + "extra" + "-find_by_key".repeat(6000)).slice(0, 59028 - target.length);
for (const tail of ["-archive", repeated + "-x some details", runaway]) {
  check(target, tail, target, parts);
  check(target, tail, undefined);
  check(target, tail, undefined, { ...parts, localName: "find" });
}
for (const tail of [repeated, "-archive-archive", "-archive__other-x details",
                    repeated + "-x other__tool", runaway + " mcp:other:tool",
                    repeated + "-different".repeat(80), " " + "x".repeat(65536)]) {
  check(target, tail, undefined, parts);
}
check("notes-archive.find", "-archive", "notes-archive.find",
      { namespaceSuffix: "archive", localName: "find", separator: "." });
check("x".repeat(257), " extra", undefined);
check("", " extra", undefined);
assert.equal(repair(null, null), undefined);
""")
