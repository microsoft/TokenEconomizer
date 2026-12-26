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

for (const id of ["mcp:notes:find", "mcp:notes__find"]) {
  const lookup = {id, status: "unknown", candidateId: "mcp:notes:notes__find"};
  assert.equal(repair(id, lookup), lookup.candidateId);
  assert.equal(repair(id, {...lookup, status: "ambiguous"}), undefined);
  assert.equal(repair(id, {...lookup, references: []}), undefined);
  for (const bad of ["mcp:other:find", "mcp:notes:find_more", "mcp:notes:notes_find", "mcp:notes:find "]) {
    assert.equal(repair(bad, {...lookup, id: bad}), undefined);
  }
}

{
  const candidateId = "mcp:local-store:local-store__item_store_lookup";
  const parts = {namespaceSuffix: "store", localName: "item_store_lookup"};
  for (const tail of ["-store_lookup".repeat(4), "-store_lookup".repeat(5) + "-stor"]) {
    const id = candidateId + tail;
    assert.equal(repair(id, {id, status: "unknown", candidateId}, parts), candidateId);
    const bad = id + "-store_write";
    assert.equal(repair(bad, {id: bad, status: "unknown", candidateId}, parts), undefined);
  }
}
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
check("weather", " , other", undefined);
assert.equal(repair(null, null), undefined);

const alias = target + "-archive";
for (const refs of [[target, target], [target, alias], [alias, target]]) {
  for (const sep of [", ", ",", " ,  "]) {
    const id = refs.join(sep) + ". Describe this tool.";
    const evidence = Object.freeze({ id, status: "unknown", candidateId: target,
                                     references: Object.freeze(refs) });
    assert.equal(repair(id, evidence, parts), target);
    for (const end of [".", "..", ".other", ". /other.find"]) {
      const input = refs.join(sep) + end;
      assert.equal(repair(input, { ...evidence, id: input }, parts), end === "." ? target : undefined);
    }
    for (const references of [undefined, [], [target], [...refs, target], [target, "other"],
                              [alias, alias], [null, target]]) {
      assert.equal(repair(id, { ...evidence, references }, parts), undefined);
    }
    for (const status of ["found", "ambiguous"]) {
      assert.equal(repair(id, { ...evidence, status }, parts), undefined);
    }
    for (const changed of [id + " other__tool", id + ", " + target, id + " mcp:other:tool",
                           id + " other.find", id + "x".repeat(65536), refs.join(" or ")]) {
      assert.equal(repair(changed, { ...evidence, id: changed }, parts), undefined);
    }
    assert.equal(repair(id + "!", evidence, parts), undefined);
  }
}
function pair(first, second, candidateId, options) {
  const id = first + ", " + second;
  return repair(id, {id, status: "unknown", candidateId, references: [first, second]}, options);
}
assert.equal(pair("weather.daily", "weather.daily", "weather.daily"), "weather.daily");
assert.equal(pair(target, alias, target, parts), target);
assert.equal(pair(target, alias, target), undefined);
assert.equal(pair(target, "other__find", target, parts), undefined);
assert.equal(pair(alias, alias, target, parts), undefined);
assert.equal(pair(target, target + "-other", target, parts), undefined);
assert.equal(pair(target, target + "-archive-archive", target, parts), undefined);
assert.equal(pair(target, alias, target, { ...parts, localName: "other" }), undefined);
assert.equal(pair(target, target, ""), undefined);
""")
