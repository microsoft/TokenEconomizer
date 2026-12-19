import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import { pathToFileURL } from "node:url";

const root = mkdtempSync(join(tmpdir(), "te-active-"));
process.env.TOKENECONOMIZER_HOME = root;
after(() => rmSync(root, { recursive: true, force: true }));
const entry = process.env.TE_OPENCLAW_TEST_ENTRY;
const { default: plugin } = await import(entry ? pathToFileURL(entry) : "../plugin/openclaw/index.mjs");
const settings = { microskills: "envfacts", toolprune_protect: ["pinned_*"] };
const configure = overrides =>
  writeFileSync(join(root, "config.json"), JSON.stringify({ ...settings, ...overrides }));
configure({});
const name = "calendar__list_events";
const id = "mcp:calendar:" + name;
const catalog = [name, "private_unused", "tool_search", "pinned_example", "read", "weather"];
const context = (n, agentId = "sample") => ({
  agentId, sessionId: "private-session-" + n, runId: "private-run-" + n, toolNames: catalog,
});

function register() {
  const handlers = {};
  plugin.register({
    pluginConfig: { agents: ["sample", "second"], mode: "active" },
    on: (hook, fn, options) => {
      if (hook === "before_prompt_build") assert.equal(options.requiresToolAuthority, true);
      handlers[hook] = fn;
    },
  });
  return handlers;
}

const hooks = register();
const prepare = (ctx, names = catalog) => hooks.before_prompt_build({ prompt: "private-query" },
  { ...ctx, toolAuthority: { list: () => names, assertActive() {} } });
const decide = (ctx, names = catalog) => hooks.before_tool_search({ toolNames: names }, ctx);
const finish = (ctx, success = true) => hooks.agent_end({ success, messages: ["private-body"] }, ctx);
const error = "Invalid arguments for tool " + id;
const failure = { error, result: { details: { error: error + ". Input schema: " +
  JSON.stringify({ properties: { start_date: {} }, required: ["start_date"] }) } } };
const call = (ctx, toolCallId, args, extra) => hooks.after_tool_call({
  toolCallId, toolName: "dispatch_action", params: { id, args }, ...extra,
}, ctx);

test("active mode projects confirmed facts only into an authorized fresh session", async () => {
  for (let n = 1; n <= 4; n++) {
    const ctx = context(n);
    assert.equal(await prepare(ctx), undefined);
    await call(ctx, "failure", { from: "private-value" }, failure);
    await call(ctx, "success", { start_date: "private-value" }, {
      result: { details: { tool: { name, id }, result: { content: [] } } },
    });
  }
  assert.equal(await prepare(context(5), ["weather"]), undefined);
  assert.equal(await prepare(context(6, "second")), undefined);
  assert.equal(await prepare(context(7, "excluded")), undefined);
  assert.equal(await hooks.before_prompt_build({}, context(8)), undefined);
  const expired = { list: () => catalog, assertActive() { throw new Error("expired"); } };
  assert.equal(await hooks.before_prompt_build({}, { ...context(9), toolAuthority: expired }), undefined);
  const hint = (await prepare(context(9))).prependContext;
  assert.match(hint, /calendar__list_events/);
  assert.match(hint, /start_date/);
  assert.doesNotMatch(hint, /private-/);
  assert.equal(await prepare({ ...context(9), runId: "new-turn" }), undefined);
  configure({ shadow: true });
  assert.equal(await prepare(context(10)), undefined);
  configure({ microskills: "off" });
  assert.equal(await prepare(context(11)), undefined);
  configure({});
  await call(context(12), "rejected", { start_date: "private-value" }, failure);
  assert.equal(await prepare(context(13)), undefined);
});

test("only previously offered and never used optional tools can be deferred", async () => {
  const agent = n => context(n, "second");
  await finish(agent(0), false);
  for (let n = 1; n <= 5; n++) {
    const ctx = agent(n);
    assert.equal(await decide(ctx), undefined);
    await hooks.after_tool_call({ toolName: "weather", toolCallId: "a", result: {} }, ctx);
    await call(ctx, "b", {}, failure);
    await finish(ctx);
    await finish(ctx);
  }
  assert.equal(await decide({ ...agent(5), runId: "again" }), undefined);
  assert.equal(await decide(context(40, "excluded")), undefined);
  assert.equal(await decide(context(41)), undefined);
  const candidates = [...catalog, "brand_new"];
  assert.deepEqual(await decide(agent(6), candidates), { defer: ["private_unused"] });
  assert.equal(await decide(agent(6), ["brand_new"]), undefined);
  for (const overrides of [{ shadow: true }, { toolprune: "propose" }, { toolprune: "off" }]) {
    configure(overrides);
    assert.equal(await decide(agent(7)), undefined);
  }
  configure({});
  await hooks.after_tool_call({ toolCallId: "c", toolName: "private_unused", result: {} }, agent(8));
  await finish(agent(8));
  assert.equal(await decide(agent(9)), undefined);
  const file = readFileSync(join(root, "openclaw", "observations.json"), "utf8");
  assert.doesNotMatch(file, /private[_-]|calendar__list_events|start_date|weather/);
});

test("prompt threshold also needs distinct sessions and complete catalogs", async () => {
  configure({ toolprune_evidence: 3, toolprune_min_sessions: 2 });
  const ctx = { ...context(50), toolNames: ["rare"] };
  for (let i = 0; i < 4; i++) await finish({ ...ctx, runId: "different" + i });
  assert.equal(await decide(context(51), ["rare"]), undefined);
  await finish({ ...context(51), toolNames: ["rare"] });
  assert.deepEqual(await decide(context(52), ["rare"]), { defer: ["rare"] });
  assert.equal(await decide(context(53), ["rare", "invalid name"]), undefined);
  configure({});
});

test("count active interventions and usage without prompts, tool data or double counting", async () => {
  const agentId = "test-report";
  const local = {};
  plugin.register({
    pluginConfig: { agents: [agentId], mode: "active",
      tools: [{ name, aliases: { start: "start_date" } }] },
    on: (hook, fn) => { local[hook] = fn; },
  });
  const a = n => context(n, agentId);
  const input = { toolName: "dispatch_action", params: { id, args: { start: "secret-date" } } };
  for (let i = 1; i <= 4; i++) {
    await local.after_tool_call({ ...input, toolCallId: "bad", ...failure }, a(i));
    await local.after_tool_call({
      toolName: "dispatch_action", params: { id, args: { start_date: "secret-date" } },
      toolCallId: "corrected",
      result: { details: { tool: { name, id, source: "mcp" }, result: { content: [] } } },
    }, a(i));
    await local.agent_end({ success: true }, a(i));
  }
  await local.agent_end({ success: true }, a(5));
  const expired = { ...a(6), toolAuthority: { list: () => catalog, assertActive() {} },
    hookInvocation: { assertActive() { throw new Error("expired"); } } };
  assert.equal(await local.before_prompt_build({}, expired), undefined);
  const ctx = { ...a(6), toolAuthority: expired.toolAuthority };
  assert.ok((await local.before_prompt_build({}, ctx)).prependContext);
  assert.ok((await local.before_tool_search({ toolNames: catalog }, ctx)).defer.length);
  const call = { ...input, toolCallId: "new" };
  assert.equal((await local.before_tool_call(call, ctx)).params.args.start_date, "secret-date");
  const direct = { toolName: "weather", params: { key: "secret-field" } };
  for (let n = 0; n < 3; n++) {
    await local.after_tool_call({ ...direct, toolCallId: "t" + n, error: "secret-failure" }, ctx);
  }
  assert.ok((await local.before_tool_call({ ...direct, toolCallId: "blocked" }, ctx)).block);
  const event = { runId: ctx.runId, sessionId: ctx.sessionId, provider: "secret-host",
    model: "secret-model", assistantTexts: ["secret-chat"], get lastAssistant() {
      throw new Error("unexpected access");
    }, usage: { input: 20, cacheRead: 3, cacheWrite: 5, output: 4, extra: "secret-usage" } };
  await local.llm_output(event, context(6, "excluded"));
  await local.llm_output(event, ctx);
  await local.llm_output(event, ctx);
  await local.llm_output({ runId: "tool-free", sessionId: "fresh", usage: { output: 3 } }, { agentId });
  const file = readFileSync(join(root, "openclaw", "observations.json"), "utf8");
  assert.doesNotMatch(file, /secret-|test-report|tool-free|private-/);
  const rows = Object.values(JSON.parse(file)).filter(row => row.metrics?.usage);
  assert.equal(rows.length, 1);
  const m = rows[0].metrics;
  assert.deepEqual([m.input, m.cacheRead, m.cacheWrite, m.output, m.usage], [20, 3, 5, 7, 2]);
  assert.deepEqual([m.block, m.hint, m.correct, m.defer], [1, 1, 1, 1]);
});
