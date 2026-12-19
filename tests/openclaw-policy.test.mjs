import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import { pathToFileURL } from "node:url";

const root = mkdtempSync(join(tmpdir(), "te-policy-"));
process.env.TOKENECONOMIZER_HOME = root;
after(() => rmSync(root, { recursive: true, force: true }));
writeFileSync(join(root, "config.json"), JSON.stringify({ microskills: "envfacts", toolprune: "auto" }));
const entry = process.env.TE_OPENCLAW_TEST_ENTRY;
const { default: plugin } = await import(entry ? pathToFileURL(entry) : "../plugin/openclaw/index.mjs");
const name = "calendar__list_events";
const id = "mcp:calendar:" + name;
const catalog = [name, "rare", "another"];
const context = (agentId, i) => ({ agentId, toolNames: catalog, sessionId: "session-" + i, runId: "run-" + i });
const input = { toolName: "dispatch_action", params: { id, args: { start: "private-date" } } };
const failure = "Invalid arguments for tool " + id;
const invalid = { ...input, toolCallId: "a", error: failure, result: { details: {
  error: failure + ". Input schema: " + JSON.stringify({ properties: { start_date: {} }, required: ["start_date"] }),
} } };
const success = { toolCallId: "b", toolName: input.toolName, params: { id, args: { start_date: "private-date" } },
  result: { details: { tool: { name, id, source: "mcp" }, result: { content: [] } } } };
const read = () => readFileSync(join(root, "openclaw", "observations.json"), "utf8");
function stats(agentId) {
  const scope = [process.env.OPENCLAW_STATE_DIR, process.env.OPENCLAW_PROFILE, agentId];
  return JSON.parse(read())[createHash("sha256").update(JSON.stringify(scope)).digest("hex")];
}
function register(agentPolicies, mode = "active", agents = Object.keys(agentPolicies)) {
  const hooks = {};
  plugin.register({
    pluginConfig: { agents, mode, agentPolicies, tools: [{ name, aliases: { start: "start_date" } }] },
    on: (hook, fn) => { hooks[hook] = fn; },
  });
  return hooks;
}
const search = (hooks, ctx) => hooks.before_tool_search?.({ toolNames: catalog }, ctx);
const prompt = (hooks, ctx) => hooks.before_prompt_build?.({}, {
  ...ctx, toolAuthority: { list: () => catalog, assertActive() {} },
});
async function train(hooks, agentId) {
  for (let i = 1; i <= 5; i++) {
    const ctx = context(agentId, i);
    await hooks.after_tool_call(invalid, ctx);
    await hooks.after_tool_call(success, ctx);
    await hooks.agent_end({ success: true }, ctx);
  }
}
async function repeated(hooks, ctx) {
  const event = { toolName: "lookup", params: { q: "private-search" } };
  for (let i = 1; i <= 3; i++) {
    await hooks.after_tool_call({ ...event, toolCallId: "failed-" + i, error: "private-error" }, ctx);
  }
  return hooks.before_tool_call?.(event, ctx);
}

test("explicit observers count attempts and timings without training or intervening", async () => {
  const hooks = register({
    observer: { mode: "observe", hints: true, corrections: true, placement: true, loopGuard: true },
    worker: { mode: "active" },
    extra: { mode: "active" },
  }, "active", ["observer", "worker"]);
  await train(hooks, "observer");
  const ctx = context("observer", 6);
  assert.equal(await hooks.before_tool_call(input, ctx), undefined);
  assert.equal(await repeated(hooks, ctx), undefined);
  assert.equal(await search(hooks, ctx), undefined);
  assert.equal(await hooks.before_prompt_build({}, {
    ...ctx, get toolAuthority() { throw new Error("observer accessed catalog"); },
  }), undefined);
  assert.equal(existsSync(join(root, "openclaw", "corrections.json")), false);
  await hooks.after_tool_call({
    toolName: "lookup", toolCallId: "x", result: {},
    get params() { throw new Error("read private arguments"); },
  }, ctx);
  await hooks.llm_output({ usage: { input: 24, output: 5 } }, ctx);
  const end = { durationMs: 42, success: true, get messages() { throw new Error("read messages"); } };
  await hooks.agent_end(end, ctx);
  await hooks.agent_end(end, ctx);
  const result = stats("observer");
  assert.equal(result.calls, 14);
  assert.equal(result.repeats, 2);
  assert.equal(result.learned, 0);
  assert.equal(result.tools, undefined);
  assert.equal(result.exposure, undefined);
  assert.equal(result.metrics.input, 24);
  assert.equal(result.metrics.output, 5);
  assert.equal(result.metrics.successMsReports, 1);
  assert.equal(result.metrics.successMs, 42);
  await hooks.after_tool_call(invalid, context("extra", 1));
  await hooks.agent_end(end, context("extra", 1));
  assert.equal(stats("extra"), undefined);
  assert.doesNotMatch(read(), /private-|start_date|calendar__list_events/);
});

test("per-agent switches are independent and exact protections only limit placement", async () => {
  const hooks = register({
    reader: { protectedTools: ["rare"], corrections: false, loopGuard: false },
    writer: { hints: false, placement: false },
    corrector: { mode: "correct" },
  });
  for (const agent of ["reader", "writer", "corrector"]) await train(hooks, agent);
  const reader = context("reader", 6);
  assert.deepEqual(await search(hooks, reader), { defer: ["another"], protect: ["rare"] });
  assert.match((await prompt(hooks, reader)).prependContext, /calendar__list_events/);
  assert.equal(await hooks.before_tool_call(input, reader), undefined);
  assert.equal(await repeated(hooks, reader), undefined);
  const writer = context("writer", 6);
  assert.equal(await search(hooks, writer), undefined);
  assert.equal(await prompt(hooks, writer), undefined);
  assert.equal(stats("writer").exposure, undefined);
  assert.deepEqual((await hooks.before_tool_call(input, writer)).params, success.params);
  assert.equal((await repeated(hooks, writer)).block, true);
  const corrector = context("corrector", 6);
  assert.equal(await search(hooks, corrector), undefined);
  assert.equal(await prompt(hooks, corrector), undefined);
  assert.equal(await repeated(hooks, corrector), undefined);
  assert.deepEqual((await hooks.before_tool_call(input, corrector)).params, success.params);
});

test("global observe caps active overrides", async () => {
  const hooks = register({ capped: { mode: "active" } }, "observe");
  const ctx = context("capped", 7);
  assert.equal(await hooks.before_tool_call?.(input, ctx), undefined);
  assert.equal(await repeated(hooks, ctx), undefined);
  assert.equal(await search(hooks, ctx), undefined);
  assert.equal(await prompt(hooks, ctx), undefined);
  await hooks.agent_end({ durationMs: 55, success: false }, ctx);
  assert.equal(stats("capped").metrics.failedMs, 55);
});

test("protect only matching candidates and respect disabled or shadow placement", async () => {
  const agentId = "protected";
  const ctx = context(agentId, 17);
  const names = { toolNames: ["rare"] };
  const hooks = register({ [agentId]: { protectedTools: ["rare", "absent"] } });
  assert.deepEqual(await hooks.before_tool_search(names, ctx), { protect: ["rare"] });
  for (const overrides of [{ shadow: true }, { toolprune: "propose" }, { toolprune: "off" }]) {
    writeFileSync(join(root, "config.json"), JSON.stringify(overrides));
    assert.equal(await hooks.before_tool_search(names, ctx), undefined);
  }
  writeFileSync(join(root, "config.json"), JSON.stringify({ toolprune: "auto" }));
  const disabled = register({ [agentId]: { protectedTools: ["rare"], placement: false } });
  assert.equal(await disabled.before_tool_search(names, ctx), undefined);
});

test("malformed description guard follows active policy and counts a veto once", async () => {
  const hooks = register({
    veto: { corrections: false },
    viewer: { mode: "observe" },
    noguard: { loopGuard: false },
    aliases: { mode: "correct" },
  });
  const event = { toolName: "tool_describe", toolCallId: "private-call",
    params: { id: id + " private-suffix" } };
  const ctx = context("veto", 31);
  const config = join(root, "config.json");
  const original = readFileSync(config);
  try {
    for (const opt of [{ loopguard: "off" }, { shadow: true }]) {
      writeFileSync(config, JSON.stringify(opt));
      assert.equal(await hooks.before_tool_call(event, ctx), undefined);
    }
    writeFileSync(config, JSON.stringify({ loopguard: "nudge" }));
    for (const id of ["viewer", "noguard", "aliases", "excluded"]) {
      assert.equal(await hooks.before_tool_call(event, context(id, 31)), undefined);
    }
    const blocked = await hooks.before_tool_call(event, ctx);
    assert.equal(blocked?.block, true);
    assert.deepEqual(await hooks.before_tool_call(event, ctx), blocked);
    await hooks.after_tool_call({ ...event, error: blocked.blockReason,
      result: { details: { status: "blocked" } } }, ctx);
    await hooks.agent_end({ success: true, durationMs: 65 }, ctx);
    assert.equal(stats("veto").metrics.block, 1);
    assert.equal(stats("veto").calls, 0);
    assert.doesNotMatch(read(), /private-suffix|private-call|calendar__list_events/);
  } finally {
    writeFileSync(config, original);
  }
});

test("only a current host lookup can repair a repeated server suffix on a description", async () => {
  const agentId = "describe";
  const ctx = context(agentId, 42);
  const target = "mcp:example-archive:example-archive__lookup";
  const params = { id: target + "-archive", includeRarelyNeededOutputSchema: true };
  const lookup = { id: params.id, status: "unknown", candidateId: target };
  const event = { toolName: "tool_describe", params, toolCallId: "private-description",
    toolDescriptionLookup: lookup };
  const hooks = register({
    [agentId]: {}, passive: { mode: "observe" }, limited: { mode: "correct" },
    noedit: { corrections: false }, unguarded: { loopGuard: false },
  });
  const config = join(root, "config.json");
  const original = readFileSync(config);
  try {
    for (const opt of [{ loopguard: "off" }, { shadow: true }]) {
      writeFileSync(config, JSON.stringify(opt));
      assert.equal(await hooks.before_tool_call(event, ctx), undefined);
    }
    writeFileSync(config, JSON.stringify({ loopguard: "nudge" }));
    for (const agent of ["passive", "limited", "noedit", "unguarded", "excluded"]) {
      assert.equal(await hooks.before_tool_call(event, context(agent, 42)), undefined);
    }
    for (const receipt of [undefined, { ...lookup, id: "old" }, { ...lookup, status: "found" },
      { ...lookup, status: "ambiguous" }, { ...lookup, candidateId: undefined }]) {
      assert.equal(await hooks.before_tool_call({ ...event, toolDescriptionLookup: receipt }, ctx), undefined);
    }
    assert.equal(await hooks.before_tool_call({ ...event, toolName: "dispatch_action" }, ctx), undefined);
    const expected = { params: { ...params, id: target } };
    assert.deepEqual(await hooks.before_tool_call(event, ctx), expected);
    assert.deepEqual(await hooks.before_tool_call(event, ctx), expected);
    assert.equal(event.params.id, target + "-archive");
    await hooks.after_tool_call({ ...event, ...expected, result: { details: { id: target } } }, ctx);
    await hooks.agent_end({ success: true, durationMs: 21 }, ctx);
    assert.equal(stats(agentId).metrics.correct, 1);
    assert.equal(stats(agentId).calls, 1);
    assert.doesNotMatch(read(), /example-archive|private-description/);
  } finally {
    writeFileSync(config, original);
  }
});

test("description repairs replace one id per attempt and keep discarded text out of observations", async () => {
  const hooks = register({ descriptions: {}, observer: { mode: "observe" }, disabled: { corrections: false } });
  const ctx = context("descriptions", 51);
  const target = "mcp:demo-archive:demo-archive__find";
  const runaway = ("-archive__findabcde" + "-find".repeat(12000)).slice(0, 59028 - target.length);
  const references = [target + "-archive", target];
  const descriptions = [
    { id: target + " private-detail" },
    { id: target + "-archive__find-x private-detail" },
    { id: target + runaway },
    { id: references.join(", ") + ". private-detail", references },
  ];
  for (const [index, description] of descriptions.entries()) {
    const event = { toolName: "tool_describe", toolCallId: "private-repair-" + index,
      params: { id: description.id },
      toolDescriptionLookup: { ...description, status: "unknown", candidateId: target } };
    assert.equal(await hooks.before_tool_call(event, context("observer", 51)), undefined);
    assert.equal((await hooks.before_tool_call(event, context("disabled", 51)))?.block, true);
    const decision = await hooks.before_tool_call(event, ctx);
    assert.deepEqual(decision, { params: { id: target } });
    await hooks.after_tool_call({ ...event, ...decision, result: { details: { id: target } } }, ctx);
  }
  await hooks.agent_end({ success: true, durationMs: 21 }, ctx);
  assert.equal(stats(ctx.agentId).metrics.correct, descriptions.length);
  assert.equal(stats(ctx.agentId).calls, descriptions.length);
  assert.doesNotMatch(read(), /demo-archive|private-repair|private-detail/);
});
