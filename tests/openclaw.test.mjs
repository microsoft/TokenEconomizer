import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import { pathToFileURL } from "node:url";

const root = mkdtempSync(join(tmpdir(), "te-openclaw-"));
process.env.TOKENECONOMIZER_HOME = root;
after(() => rmSync(root, { recursive: true, force: true }));
const entry = process.env.TE_OPENCLAW_TEST_ENTRY;
const { default: plugin } = await import(entry ? pathToFileURL(entry) : "../plugin/openclaw/index.mjs");

const name = "calendar__list_events";
const aliases = { start: "start_date", end: "end_date" };
const original = { id: name, args: { start: "private-date", end: "private-end" } };
const fixed = { id: name, args: { start_date: "private-date", end_date: "private-end" } };
const fullId = "mcp:calendar:" + name;
const success = { details: {
  tool: { source: "mcp", id: fullId, name },
  result: { content: [{ type: "text", text: "private-result" }] },
} };
const error = 'Invalid arguments for tool "' + fullId + '": private-error';
const schema = { properties: { start_date: {}, end_date: {} }, required: ["start_date", "end_date"] };
const invalid = { error, result: { details: {
  status: "error", error: error + ". Input schema: " + JSON.stringify(schema),
} } };

function host(agentId, mode = "correct", tools = [{ name, aliases }]) {
  const handlers = {};
  plugin.register({
    pluginConfig: { agents: [agentId], mode, tools },
    on: (hook, fn) => { handlers[hook] = fn; },
  });
  const call = (hook, runId, params, extra, agent = agentId) =>
    handlers[hook]?.({ toolName: "dispatch_action", params, runId, ...extra },
                      { agentId: agent, runId });
  return {
    before: (run, params, agent) => call("before_tool_call", run, params, {}, agent),
    after: (run, params, extra) => call("after_tool_call", run, params, extra),
  };
}

async function pair(h, run, params = original, corrected = fixed, failure = invalid) {
  await h.after(run, params, failure);
  await h.after(run, corrected, { result: success });
}

test("observe, reload and opt in to an exact correction, then retire it on rejection", async () => {
  const h = host("reader", "observe");
  for (let i = 0; i < 4; i++) await pair(h, "private-run-" + i);
  assert.equal(await h.before("observe", original), undefined);
  const live = host("reader");
  assert.equal(await live.before("other", original, "writer"), undefined);
  assert.equal(await live.before("other", { ...original, args: { ...original.args, end_date: "x" } }), undefined);
  const current = { ...original, args: { start: "new", end: "values" } };
  assert.deepEqual((await live.before("apply", current))?.params,
    { id: name, args: { start_date: "new", end_date: "values" } });
  assert.equal(current.args.start, "new");
  const write = live.after("apply", fixed, invalid);
  assert.equal(await live.before("immediately", original), undefined);
  await write;
  assert.equal(await live.before("later", original), undefined);
});

test("retries in one run count once; unrelated, incomplete or failed outcomes teach nothing", async () => {
  const h = host("separate");
  for (let i = 0; i < 5; i++) {
    await pair(h, "same");
    await h.after("miss" + i, original, invalid);
    await h.after("different" + i, fixed, { result: success });
    await h.after("miss" + i, fixed, {});
    await h.after("miss" + i, fixed, { result: { isError: true } });
  }
  assert.equal(await h.before("still-learning", original), undefined);
  for (let i = 0; i < 2; i++) await pair(h, "next" + i);
  assert.equal(await h.before("three", original), undefined);
  await pair(h, "four");
  assert.deepEqual((await h.before("ready", original))?.params, fixed);
});

test("a failed hybrid MCP id only learns the configured registered name", async () => {
  const h = host("names");
  const wrong = { ...fixed, id: "mcp:" + name };
  for (let i = 0; i < 4; i++) {
    await pair(h, "name" + i, wrong, { ...fixed, id: "mcp:calendar:" + name },
      { error: "Unknown tool id: mcp:" + name });
  }
  assert.deepEqual((await h.before("use", wrong))?.params, { ...fixed, id: fullId });
  assert.equal(await h.before("other", { ...wrong, id: "mcp:other__list_events" }), undefined);
  assert.equal(await h.before("unrelated", original), undefined);
  const withAliases = { ...original, id: wrong.id };
  const authorized = { ...original, id: fullId };
  assert.deepEqual((await h.before("aliased", withAliases))?.params, authorized);
  await h.after("aliased", authorized, { error: "Unknown tool id: " + fullId });
  assert.equal(await h.before("after-removal", wrong), undefined);
});

test("a hybrid id and incorrect fields need independent evidence", async () => {
  const h = host("both");
  const wrong = { ...original, id: "mcp:" + name };
  for (let i = 0; i < 4; i++) {
    await h.after("both" + i, wrong, { error: "Unknown tool id: " + wrong.id });
    await pair(h, "both" + i);
  }
  assert.deepEqual((await h.before("use", wrong))?.params, { ...fixed, id: fullId });
});

test("unrelated successes, incomplete schemas and lookalike tools cannot promote a rule", async () => {
  const h = host("control");
  const wrong = { ...fixed, id: "mcp:" + name };
  for (let i = 0; i < 4; i++) {
    await pair(h, "invalid" + i, original, fixed, { error });
    await h.after("error" + i, original, invalid);
    await h.after("error" + i, fixed, { result: { details: {
      ...success.details, result: { content: [], isError: true },
    } } });
    await h.after("unknown" + i, wrong, { error: "Unknown tool id: " + wrong.id });
    await h.after("unknown" + i, fixed, { result: { details: {
      ...success.details, tool: { source: "openclaw", name },
    } } });
  }
  assert.equal(await h.before("check", original), undefined);
  assert.equal(await h.before("check", wrong), undefined);
});

test("global disable, side calls, changed aliases and missing Python fail open", async () => {
  const h = host("switches");
  for (let i = 0; i < 4; i++) await pair(h, "switch" + i);
  const changed = host("switches", "correct", [{ name, aliases: { start: "other" } }]);
  assert.equal(await changed.before("new", original), undefined);
  const old = process.env.TE_PYTHON;
  try {
    process.env.TE_SIDECALL = "1";
    assert.equal(await h.before("side", original), undefined);
    delete process.env.TE_SIDECALL;
    writeFileSync(join(root, "config.json"), '{"enabled":false}');
    assert.equal(await h.before("off", original), undefined);
    writeFileSync(join(root, "config.json"), '{}');
    assert.deepEqual((await h.before("on", original))?.params, fixed);
    process.env.TE_PYTHON = join(root, "missing");
    assert.equal(await h.before("missing", original), undefined);
    await h.after("unavailable", fixed, invalid);
  } finally {
    if (old) process.env.TE_PYTHON = old;
    else delete process.env.TE_PYTHON;
  }
  assert.equal(await h.before("recovered", original), undefined);
  assert.equal(await host("switches").before("reload", original), undefined);
});

test("agent-only observation includes new direct and dispatched tools exactly once", async () => {
  const handlers = {};
  plugin.register({
    pluginConfig: { agents: ["sample-reader"] },
    on: (hook, fn, options) => {
      assert.equal(options?.matcher, undefined);
      handlers[hook] = fn;
    },
  });
  assert.deepEqual(Object.keys(handlers), ["after_tool_call"]);
  const emit = (call, toolName, params = {}, extra = {}, agentId = "sample-reader") =>
    handlers.after_tool_call({ toolName, params, toolCallId: call, ...extra },
                             { agentId, runId: "private-run" });
  await Promise.all([
    emit("not-selected", "private-direct", {}, {}, "other"),
    emit("direct", "private-direct", { value: "private-value" }, { result: {} }),
    emit("direct", "private-direct", { value: "private-value" }, { result: {} }),
    emit("tool_call:wrapper:private-tool:1", "private-tool", {}, invalid),
    emit("wrapper", "dispatch_action", { id: "mcp:" + name, args: {} },
         { error: "Unknown tool id: private-tool" }),
    emit("retry", "dispatch_action", { id: name, args: {} }, { result: success }),
    emit("failed", "private-direct", {}, { result: { isError: true } }),
    emit("a", "dispatch_action", { id: "openclaw:a:query" }, invalid),
    emit("missing", "dispatch_action", { id: "openclaw:a:query" }),
    emit("b", "dispatch_action", { id: "openclaw:b:query" },
         { result: { details: { result: { content: [] } } } }),
    emit("failed-wrapper", "dispatch_action", { id: "third" },
         { result: { details: { result: { isError: true } } } }),
  ]);
  const data = JSON.parse(readFileSync(join(root, "openclaw", "observations.json"), "utf8"));
  const [stats] = Object.values(data);
  assert.equal(Object.keys(data).length, 1);
  assert.equal(stats.calls, 8);
  assert.equal(stats.direct, 2);
  assert.equal(stats.dispatch, 6);
  assert.equal(stats.incomplete, 1);
  assert.equal(stats.error, 2);
  assert.equal(stats.unknown, 1);
  assert.equal(stats.recoveries, 1);
  assert.equal(Object.keys(stats.tools).length, 5);
});

test("no call values, output, error text or raw identifiers on disk", () => {
  const files = readdirSync(root, { recursive: true, withFileTypes: true })
    .filter((f) => f.isFile());
  assert.ok(files.length);
  for (const f of files) {
    const path = join(f.parentPath ?? f.path, f.name);
    assert.doesNotMatch(readFileSync(path, "utf8"), /private-|calendar__list_events/);
  }
});
