import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { pathToFileURL } from "node:url";

const entry = process.env.TE_OPENCLAW_TEST_ENTRY;
const { createLoopGuard } = await import(entry
  ? new URL("./loopguard.mjs", pathToFileURL(entry)) : "../plugin/openclaw/loopguard.mjs");

const ctx = { agentId: "private-agent", runId: "private-run" };
const direct = { toolName: "private-read", params: { list: [1, 2], query: "private-query" } };
const dispatch = {
  toolName: "dispatch_action",
  params: { id: "private-id", args: { filters: [{ from: 1, to: 2 }], active: true } },
};

function finish(guard, event, call, kind = "error", context = ctx) {
  guard.after({ ...event, toolCallId: call }, context, {
    call: createHash("sha256").update(call).digest("hex"), kind,
  });
}

test("three distinct failures block only the identical direct call until progress", () => {
  const guard = createLoopGuard();
  for (const id of ["one", "two", "three"]) {
    assert.equal(guard.before(direct, ctx), undefined);
    finish(guard, direct, id);
  }
  const decision = guard.before(direct, ctx);
  assert.equal(decision.block, true);
  assert.match(decision.blockReason, /three times/);
  assert.doesNotMatch(JSON.stringify(decision), /private-/);
  assert.equal(guard.before({ ...direct, toolName: "other" }, ctx), undefined);
  assert.equal(guard.before({ ...direct, params: { ...direct.params, list: [2, 1] } }, ctx), undefined);
  assert.equal(guard.before({ ...direct, params: { ...direct.params, query: "new" } }, ctx), undefined);
  assert.equal(guard.before(direct, { ...ctx, runId: "next" }), undefined);
  assert.equal(guard.before(direct, { ...ctx, agentId: "other" }), undefined);
  assert.equal(guard.before(direct, {}), undefined);
  assert.equal(guard.before({ ...direct, runId: "other-run" }, ctx), undefined);
  assert.equal(guard.before({ ...direct, runId: ctx.runId }, { agentId: ctx.agentId }).block, true);
  assert.equal(createLoopGuard().before(direct, ctx), undefined);
  finish(guard, dispatch, "different-failure", "invalid");
  assert.deepEqual(guard.before(direct, ctx), decision);
  finish(guard, dispatch, "progress", "ok");
  assert.equal(guard.before(direct, ctx), undefined);
});

test("dispatch_action includes the exact id and all JSON values, independent of object order", () => {
  const guard = createLoopGuard();
  const reordered = { ...dispatch, params: {
    args: { active: true, filters: [{ to: 2, from: 1 }] }, id: dispatch.params.id,
  } };
  finish(guard, dispatch, "one", "unknown");
  finish(guard, reordered, "two", "invalid");
  assert.equal(guard.before(dispatch, ctx), undefined);
  finish(guard, dispatch, "three", "error");
  assert.equal(guard.before(reordered, ctx).block, true);
  assert.equal(guard.before({ ...dispatch, params: { ...dispatch.params, id: "other" } }, ctx), undefined);
  const changed = { ...dispatch.params.args, filters: [{ from: 1, to: "2" }] };
  assert.equal(guard.before({ ...dispatch, params: { ...dispatch.params, args: changed } }, ctx), undefined);
  assert.equal(guard.before({ toolName: dispatch.params.id, params: dispatch.params.args }, ctx), undefined);
});

test("duplicate, nested, incomplete and blocked completions neither count nor clear failures", () => {
  const guard = createLoopGuard();
  const blocked = { ...direct, error: "blocked", result: { details: { status: "blocked" } } };
  finish(guard, direct, "a");
  finish(guard, direct, "b");
  finish(guard, direct, "a");
  finish(guard, direct, "tool_call:wrapper:private-read:1");
  finish(guard, direct, "missing", "incomplete");
  finish(guard, blocked, "veto");
  assert.equal(guard.before(direct, ctx), undefined);
  finish(guard, direct, "c");
  assert.equal(guard.before(direct, ctx).block, true);
  assert.equal(guard.before({ ...direct, toolCallId: "tool_call:wrapper:private-read:2" }, ctx), undefined);
  finish(guard, blocked, "blocked-again", "ok");
  finish(guard, { ...dispatch, result: { details: { result: blocked.result } } }, "inner", "ok");
  assert.equal(guard.before(direct, ctx).block, true);
  finish(guard, direct, "progress", "ok");
  for (const id of ["a", "b", "c"]) finish(guard, direct, id);
  assert.equal(guard.before(direct, ctx), undefined);
});

test("malformed input fails open and old failures are evicted", () => {
  const guard = createLoopGuard();
  const cycle = {};
  cycle.self = cycle;
  for (const [i, params] of [cycle, { x: 1n }, { x: undefined }].entries()) {
    const bad = { ...direct, params };
    for (const id of ["a", "b", "c"]) finish(guard, bad, id + i);
    assert.equal(guard.before(bad, ctx), undefined);
  }
  for (const id of ["one", "two", "three"]) finish(guard, direct, id);
  assert.equal(guard.before({ ...direct, params: cycle }, ctx), undefined);
  assert.equal(guard.before(direct, ctx).block, true);
  for (let i = 0; i < 64; i++) finish(guard, { ...direct, params: { i } }, String(i));
  assert.equal(guard.before(direct, ctx), undefined);
  for (const id of ["four", "five", "six"]) finish(guard, direct, id);
  assert.equal(guard.before(direct, ctx).block, true);
  for (let i = 0; i < 128; i++) finish(guard, direct, "a", "error", { ...ctx, runId: String(i) });
  assert.equal(guard.before(direct, ctx), undefined);
});

test("active registration blocks a fourth call, honors global settings and omits vetoes from stats", async t => {
  const home = mkdtempSync(join(tmpdir(), "te-openclaw-guard-"));
  const env = { ...process.env };
  const vars = ["HOME", "TOKENECONOMIZER_HOME", "OPENCLAW_STATE_DIR", "TE_DISABLE", "TE_SIDECALL",
    "TE_SHADOW", "TE_LOOPGUARD", "TE_SPIRAL", "TE_PYTHON"];
  t.after(() => {
    for (const key of vars) {
      if (key in env) process.env[key] = env[key];
      else delete process.env[key];
    }
    rmSync(home, { recursive: true, force: true });
  });
  for (const key of vars) if (key !== "TE_PYTHON") delete process.env[key];
  process.env.HOME = process.env.TOKENECONOMIZER_HOME = process.env.OPENCLAW_STATE_DIR = home;

  const { default: plugin } = await import(entry ? pathToFileURL(entry) : "../plugin/openclaw/index.mjs");
  const hooks = {};
  plugin.register({
    pluginConfig: { agents: [ctx.agentId], mode: "active" },
    on: (hook, fn, options) => {
      if (hook === "before_tool_call") assert.equal(options?.matcher, undefined);
      hooks[hook] = fn;
    },
  });
  const before = (context = ctx) =>
    hooks.before_tool_call({ ...dispatch, toolCallId: "next" }, context);
  const fail = toolCallId => hooks.after_tool_call({
    ...dispatch, toolCallId, error: "Unknown tool id: private-id",
  }, ctx);
  await Promise.all([fail("one"), fail("two")]);
  assert.equal(await before(), undefined);
  const pending = fail("three");
  const decision = await before();
  await pending;
  assert.equal(decision?.block, true);
  assert.doesNotMatch(JSON.stringify(decision), /private-/);
  assert.equal(await before({ ...ctx, agentId: "another" }), undefined);
  await hooks.after_tool_call({
    ...dispatch, toolCallId: "next", error: decision.blockReason,
    result: { details: { status: "blocked", deniedReason: "plugin-before-tool-call" } },
  }, ctx);
  const stats = readFileSync(join(home, "openclaw", "observations.json"), "utf8");
  assert.doesNotMatch(stats, /private-/);
  const [agent] = Object.values(JSON.parse(stats));
  assert.equal(agent.calls, 3);
  assert.equal(agent.unknown, 3);

  process.env.TE_SHADOW = "1";
  assert.equal(await before(), undefined);
  delete process.env.TE_SHADOW;
  writeFileSync(join(home, "config.json"), '{"loopguard":"off"}');
  assert.equal(await before(), undefined);
  writeFileSync(join(home, "config.json"), "{}");
  assert.deepEqual(await before(), decision);
  process.env.TE_PYTHON = join(home, "missing-python");
  assert.equal(await before(), undefined);
});

test("guard malformed MCP descriptions on the first attempt without guessing a target", () => {
  const guard = createLoopGuard();
  const id = "mcp:example:example__lookup";
  const describe = id => ({ toolName: "tool_describe", toolCallId: "describe", params: { id } });
  const runaway = (id + "-lookup".repeat(9000)).slice(0, 59028);
  assert.equal(runaway.length, 59028);
  const dynamicName = Array.from({ length: 60 }, (_, i) => "field_" + i).join("_");
  const prefix = "mcp:example:" + ("example__" + dynamicName).slice(0, 81);
  const cycle = prefix + "abcdefghijklmnopqrstuvwxy".repeat(4);
  for (const bad of [id + " private-suffix", id + "\nmore", id.repeat(2), runaway, cycle]) {
    const event = describe(bad);
    const result = guard.before(event, ctx);
    assert.equal(result?.block, true);
    assert.match(result.blockReason, /tool_search/);
    assert.doesNotMatch(result.blockReason, /example|private-/);
    assert.equal(result.params, undefined);
    assert.equal(event.params.id, bad);
    assert.equal(guard.before({ ...event, toolName: "dispatch_action" }, ctx), undefined);
    assert.equal(guard.before(event, {}), undefined);
  }
  const server = "s".repeat(30);
  const maxName = server + "__" + "a".repeat(32);
  const maxId = "mcp:" + server + ":" + maxName;
  for (const valid of [id, " " + id + " ", id + "-archive", "example__lookup",
    "mcp:team name:team-name__list", "client:other:search", maxId, maxId + "a", prefix,
    id + dynamicName, "openclaw:example:" + runaway, "client:client:" + runaway]) {
    assert.equal(guard.before(describe(valid), ctx), undefined);
  }
});

test("catalog evidence takes precedence over format and corrections stay within one MCP server", () => {
  const guard = createLoopGuard();
  const target = "mcp:example-archive:example-archive__lookup";
  const describe = (id, candidateId = target, status = "unknown") => ({
    toolName: "tool_describe", toolCallId: "describe", params: { id },
    toolDescriptionLookup: { id, status, candidateId },
  });
  for (const status of ["found", "ambiguous"]) {
    const event = describe(target + "a".repeat(90), target, status);
    assert.equal(guard.before(event, ctx, true), undefined);
    event.toolDescriptionLookup.id = "stale";
    assert.equal(guard.before(event, ctx, true)?.block, true);
  }
  const other = "mcp:example-archive:other__lookup";
  const large = target + Array.from({ length: 60 }, (_, i) => "_field" + i).join("");
  for (const pair of [
    [target + "-different"], [target + "-archive-archive"], [target + "archive"],
    [target + "-archive", "mcp:other:other__lookup"], [other + "-archive", other],
    [large + "-archive", large], [target + "-archive", target + "-archive"],
    ["mcp:one-archive:one-archive__-archive", "mcp:one-archive:one-archive__"],
    ["other:one-archive:one-archive__lookup-archive", "other:one-archive:one-archive__lookup"],
  ]) {
    assert.equal(guard.before(describe(...pair), ctx, true), undefined);
  }
});

test("repair trailing prose and repeated server fragments only with one current description target", () => {
  const guard = createLoopGuard();
  const target = "mcp:demo-archive:demo-archive__find_by_key";
  const repeated = "-archive__find_by_key";
  const runaway = (repeated + "abcde" + "-find_by_key".repeat(6000)).slice(0, 59028 - target.length);
  const event = tail => {
    const id = target + tail;
    return {
      toolName: "tool_describe", params: { id, includeRarelyNeededOutputSchema: true },
      toolDescriptionLookup: { id, status: "unknown", candidateId: target },
    };
  };
  for (const tail of [" more details", "\nextra text", repeated + "-x some details", runaway]) {
    const request = event(tail);
    assert.deepEqual(guard.before(request, ctx, true), { params: { ...request.params, id: target } });
    assert.equal(request.params.id, target + tail);
    assert.equal(guard.before(request, ctx, false)?.block, true);
    assert.equal(guard.before({ ...request, toolName: "dispatch_action" }, ctx, true), undefined);
    const lookup = request.toolDescriptionLookup;
    for (const status of ["found", "ambiguous"]) {
      const handled = { ...request, toolDescriptionLookup: { ...lookup, status } };
      assert.equal(guard.before(handled, ctx, true), undefined);
    }
    for (const receipt of [undefined, { ...lookup, id: target }, { ...lookup, candidateId: undefined },
      { ...lookup, candidateId: "mcp:other:other__find_by_key" }]) {
      assert.equal(guard.before({ ...request, toolDescriptionLookup: receipt }, ctx, true)?.block, true);
    }
  }
  for (const tail of [" detail mcp:other:other__list", " other__list", " " + target,
    repeated + "-x other__list", repeated + "-x mcp:other:other__list",
    "-other__find_by_key-x details", "-archive__list-x details", "-archive details",
    repeated + "abcde" + "-other".repeat(100), runaway + " mcp:other:other__list",
    " details " + "x".repeat(65536), runaway + "-find_by_key".repeat(1000)]) {
    assert.equal(guard.before(event(tail), ctx, true)?.block, true);
  }
  for (const tail of [" ", repeated, repeated + "-x", repeated + "abcde-find_by_key"]) {
    assert.equal(guard.before(event(tail), ctx, true), undefined);
  }
});

test("only coalesce two description references confirmed for the same current target", () => {
  const guard = createLoopGuard();
  const target = "mcp:demo-archive:demo-archive__find";
  const variant = target + "-archive";
  const other = "mcp:demo-archive:demo-archive__list";
  function request(first, second, references = [first, second], ending = ". Some details") {
    const id = first + ", " + second + ending;
    return {
      toolName: "tool_describe", params: { id, includeRarelyNeededOutputSchema: true },
      toolDescriptionLookup: { id, status: "unknown", candidateId: target, references },
    };
  }
  for (const event of [
    request(variant, target), request(target, variant), request(target, target),
    request(variant, target, [variant, target], "."),
  ]) {
    const expected = { params: { ...event.params, id: target } };
    assert.deepEqual(guard.before(event, ctx, true), expected);
    assert.equal(guard.before({ ...event, toolName: "dispatch_action" }, ctx, true), undefined);
    assert.equal(guard.before(event, ctx, false)?.block, true);
    const lookup = event.toolDescriptionLookup;
    for (const status of ["found", "ambiguous"]) {
      const handled = { ...event, toolDescriptionLookup: { ...lookup, status } };
      assert.equal(guard.before(handled, ctx, true), undefined);
    }
    for (const receipt of [undefined, { ...lookup, references: undefined }, { ...lookup, id: target },
      { ...lookup, candidateId: other }]) {
      assert.equal(guard.before({ ...event, toolDescriptionLookup: receipt }, ctx, true)?.block, true);
    }
  }
  for (const event of [
    request(variant, variant), request(target, other), request("mcp:other:other__find", target),
    request(target, variant, [target]), request(target, variant, [variant, target]),
    request(target, other, [target, target]), request(target, target, [target, target, target]),
    request(target, variant, [target, variant], ". Also check " + other),
    request(variant, target, [variant, target], ".extra"),
  ]) {
    assert.equal(guard.before(event, ctx, true)?.block, true);
  }
});
