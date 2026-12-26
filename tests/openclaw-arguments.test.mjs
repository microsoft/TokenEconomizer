import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import { pathToFileURL } from "node:url";

const root = mkdtempSync(join(tmpdir(), "te-arguments-"));
process.env.TOKENECONOMIZER_HOME = root;
after(() => rmSync(root, { recursive: true, force: true }));
const config = join(root, "config.json");
const configure = shadow => writeFileSync(config, JSON.stringify({ loopguard: "nudge", shadow }));
configure(false);
const entry = process.env.TE_OPENCLAW_TEST_ENTRY;
const { default: plugin } = await import(entry ? pathToFileURL(entry) : "../plugin/openclaw/index.mjs");

const search = {
  id: "mcp:sample:sample__search", fields: { terms: "string[]", limit: "integer" }, required: ["terms"],
};
const range = {
  id: "mcp:sample:sample__range", fields: { starts: "string[]", ends: "string[]" }, required: ["starts", "ends"],
};
const detail = {
  id: "mcp:sample:sample__detail", fields: { item_id: "string", limit: "integer" }, required: ["item_id"],
};
const searchRule = {
  id: search.id, aliases: { query: "terms", keywords: "terms" }, appendTo: { extra: "terms" },
  wrapStrings: ["terms"], integers: ["limit"],
};
const rules = [
  searchRule,
  { id: range.id, aliases: { from: "starts", to: "ends" }, wrapStrings: ["starts", "ends"], isoDates: ["starts", "ends"] },
  { id: detail.id, integers: ["limit"] },
];
const first = "synthetic-first";
const second = "synthetic-second";
const sensitive = /synthetic-|sample__|2031-02-03|9007199254740993/;
let serial = 0;
function dispatch(contract, args) {
  return {
    toolName: "dispatch_action", toolCallId: "synthetic-call-" + ++serial,
    params: { id: contract.id, args }, toolInputContract: contract,
  };
}
function register(t, { globalMode = "active", argumentChecks = rules, ...overrides } = {}) {
  const hooks = {};
  const ctx = { agentId: "reader-" + ++serial, runId: "synthetic-run-" + serial };
  plugin.register({
    pluginConfig: {
      mode: globalMode, agents: [ctx.agentId], agentPolicies: { [ctx.agentId]: { argumentChecks, ...overrides } },
    },
    on: (hook, fn) => { hooks[hook] = fn; },
  });
  let pending = false;
  const finish = async () => {
    if (pending) await hooks.agent_end({ success: true, durationMs: 16 }, ctx);
    pending = false;
  };
  t.after(finish);
  const before = async (event, context = ctx) => {
    const original = structuredClone(event);
    const decision = await hooks.before_tool_call?.(event, context);
    if (decision) pending = true;
    assert.deepEqual(event, original);
    return decision;
  };
  return { hooks, ctx, before, finish };
}
function blocked(decision) {
  assert.equal(decision?.block, true);
  assert.equal(decision.params, undefined);
  assert.match(decision.blockReason, /tool_describe/);
  assert.doesNotMatch(decision.blockReason, sensitive);
}

test("argument checks keep valid calls intact and require a unique rule and current dispatch contract", async t => {
  const { before } = register(t);
  const event = dispatch(search, { query: first });
  for (const input of [
    dispatch(search, { terms: [first], limit: 3 }), dispatch(detail, { item_id: "0007" }),
    { ...event, toolInputContract: undefined }, { ...event, toolInputContract: range },
    { ...event, toolInputContract: { ...search, required: ["unlisted"] } },
    { ...event, toolName: "tool_describe" }, { ...event, toolName: "sample__search" },
    { ...event, params: { args: event.params.args } },
    { ...event, params: { ...event.params, name: "another" } },
    { ...event, params: { ...event.params, toolId: "another" } },
    dispatch({ ...search, id: "mcp:other:other__search" }, event.params.args),
  ]) assert.equal(await before(input), undefined);
  const duplicate = register(t, { argumentChecks: [searchRule, searchRule] });
  assert.equal(await duplicate.before(event), undefined);
});

test("argument checks rename, wrap and append without mutating input or recording values", async t => {
  const { hooks, ctx, before, finish } = register(t);
  for (const query of [first, [first]]) {
    const event = dispatch(search, { query, extra: second, limit: "7" });
    const edit = await before(event);
    assert.deepEqual(edit, { params: { id: search.id, args: { terms: [first, second], limit: 7 } } });
    await hooks.after_tool_call({ ...event, ...edit, result: { details: { result: { content: [] } } } }, ctx);
  }
  const rejected = dispatch(detail, { limit: "7" });
  blocked(await before(rejected));
  await finish();
  const raw = readFileSync(join(root, "openclaw", "observations.json"), "utf8");
  assert.doesNotMatch(raw, sensitive);
  const scope = [process.env.OPENCLAW_STATE_DIR, process.env.OPENCLAW_PROFILE, ctx.agentId];
  const stats = JSON.parse(raw)[createHash("sha256").update(JSON.stringify(scope)).digest("hex")];
  assert.equal(stats.metrics.correct, 2);
  assert.equal(stats.metrics.block, 1);
  assert.equal(stats.calls, 2);
});

test("argument checks reject conflicting aliases and incomplete repairs as a whole", async t => {
  const { before } = register(t);
  for (const args of [
    { query: first, keywords: second }, { terms: first, query: second },
    { query: first, unknown: second }, { extra: second }, { query: first, extra: " " },
    { query: [first, 2], extra: second },
  ]) blocked(await before(dispatch(search, args)));
  const overlap = register(t, { argumentChecks: [{ ...searchRule, appendTo: { query: "terms" } }] });
  blocked(await overlap.before(dispatch(search, { query: first })));
});

test("argument checks preserve both timestamp offsets and never invent a missing time", async t => {
  const { before } = register(t);
  const from = "2031-02-03T08:30:00+02:00";
  const to = "2031-02-03T09:00:00Z";
  assert.deepEqual(await before(dispatch(range, { from, to })), {
    params: { id: range.id, args: { starts: [from], ends: [to] } },
  });
  const scalar = { ...range, fields: { starts: "string", ends: "string" } };
  assert.deepEqual(await before(dispatch(scalar, { from, to })), {
    params: { id: range.id, args: { starts: from, ends: to } },
  });
  for (const args of [{ from }, { to }, { from, to: "2031-02-03T09:00" }, { from: first, to },
    { from: "2031-02-31T12:00Z", to }, { starts: [from], ends: ["tomorrow"] }]) {
    const decision = await before(dispatch(range, args));
    blocked(decision);
    assert.match(decision.blockReason, /ISO 8601/);
  }
});

test("argument checks convert only exact safe unsigned integers and never supply a missing identifier", async t => {
  const { before } = register(t);
  const input = limit => dispatch(detail, { item_id: "0007", limit });
  assert.deepEqual(await before(input("0")), { params: { id: detail.id, args: { item_id: "0007", limit: 0 } } });
  for (const value of ["01", "1.5", "1e2", "-1", "9007199254740993"]) blocked(await before(input(value)));
  const decision = await before(dispatch(detail, { limit: "7" }));
  blocked(decision);
  assert.match(decision.blockReason, /item_id/);
  assert.match(decision.blockReason, /Optional: limit \(integer\)/);
});

test("argument checks stay inactive outside the selected active policy and in shadow mode", async t => {
  const repair = dispatch(search, { query: first });
  const missing = dispatch(detail, {});
  for (const options of [
    { globalMode: "observe" }, { globalMode: "correct" }, { mode: "observe" },
    { mode: "describe-only", corrections: true }, { corrections: false }, { argumentChecks: [] },
  ]) {
    const { before } = register(t, options);
    for (const event of [repair, missing]) assert.equal(await before(event), undefined);
  }
  const { before, ctx } = register(t);
  assert.equal(await before(repair, { ...ctx, agentId: "excluded" }), undefined);
  try {
    configure(true);
    for (const event of [repair, missing]) assert.equal(await before(event), undefined);
  } finally {
    configure(false);
  }
});

test("only opted-in read IDs can use a current structural alias and must still pass preflight", async t => {
  const { before } = register(t, { argumentChecks: [{ ...searchRule, repairId: true }] });
  const normal = register(t);
  const event = dispatch(search, { terms: ["one"] });
  for (const id of ["mcp:sample:search", "mcp:sample__search"]) {
    const call = { ...event, params: { ...event.params, id }, toolInputContract: { ...search, requestedId: id } };
    assert.deepEqual(await before(call), { params: event.params });
    assert.equal(await normal.before(call), undefined);
    assert.equal(await before({ ...call, toolInputContract: search }), undefined);
    assert.equal(await before({ ...call, params: { ...call.params, name: "another" } }), undefined);
    blocked(await before({ ...call, params: { id, args: {} } }));
    assert.deepEqual(await before({ ...call, params: { id, args: { query: "one" } } }), { params: event.params });
  }
  for (const id of ["mcp:other:search", "mcp:sample:search_more", "mcp:sample:search ", "mcp:sample:searc"]) {
    assert.equal(await before({ ...event, params: { ...event.params, id }, toolInputContract: { ...search, requestedId: id } }), undefined);
  }
});
