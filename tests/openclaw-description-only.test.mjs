import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import { pathToFileURL } from "node:url";

const root = mkdtempSync(join(tmpdir(), "te-describe-only-"));
process.env.TOKENECONOMIZER_HOME = root;
after(() => rmSync(root, { recursive: true, force: true }));
const config = join(root, "config.json");
const settings = { microskills: "envfacts", toolprune: "auto", loopguard: "nudge" };
writeFileSync(config, JSON.stringify(settings));
const entry = process.env.TE_OPENCLAW_TEST_ENTRY;
const { default: plugin } = await import(entry ? pathToFileURL(entry) : "../plugin/openclaw/index.mjs");

const name = "sample__find";
const target = "mcp:sample:" + name;
const policy = { mode: "describe-only", corrections: true, loopGuard: false, hints: false, placement: false };
function register(mode = "active") {
  const hooks = {};
  plugin.register({
    pluginConfig: {
      mode, agents: ["reader", "viewer", "disabled"],
      agentPolicies: {
        reader: policy, viewer: { mode: "observe" }, disabled: { ...policy, corrections: false },
      },
      tools: [{ name, aliases: { start: "start_date" } }],
    },
    on: (hook, fn) => { hooks[hook] = fn; },
  });
  return hooks;
}
const context = (runId, agentId = "reader") => ({
  agentId, runId, sessionId: "session-" + runId, toolNames: [name, "rare"],
});
function describe(id, toolCallId = "synthetic-description") {
  return {
    toolName: "tool_describe", toolCallId,
    params: { id, includeRarelyNeededOutputSchema: true },
    toolDescriptionLookup: { id, status: "unknown", candidateId: target },
  };
}
function stats() {
  const scope = [process.env.OPENCLAW_STATE_DIR, process.env.OPENCLAW_PROFILE, "reader"];
  const raw = readFileSync(join(root, "openclaw", "observations.json"), "utf8");
  assert.doesNotMatch(raw, /sample__find|synthetic-description|synthetic-detail/);
  return JSON.parse(raw)[createHash("sha256").update(JSON.stringify(scope)).digest("hex")];
}

test("describe-only canonicalizes verified MCP descriptions once per call and preserves flags", async () => {
  const hooks = register();
  const ctx = context("repairs");
  for (const [i, id] of [name + " synthetic-detail", target + "\nsynthetic-detail"].entries()) {
    const event = describe(id, "synthetic-description-" + i);
    const expected = { params: { ...event.params, id: target } };
    assert.deepEqual(await hooks.before_tool_call(event, ctx), expected);
    assert.deepEqual(await hooks.before_tool_call(event, ctx), expected);
    assert.equal(event.params.id, id);
    await hooks.after_tool_call({ ...event, ...expected, result: { details: { id: target } } }, ctx);
  }
  await hooks.agent_end({ success: true, durationMs: 16 }, ctx);
  const result = stats();
  assert.equal(result.calls, 2);
  assert.equal(result.metrics.correct, 2);
  assert.equal(result.metrics.block ?? 0, 0);
});

test("describe-only recognizes bounded retry, unused field and placeholder annotations", async () => {
  const hooks = register();
  const ctx = context("annotations");
  const suffixes = [
    "_shortaftererror", "_brief_after_error", "_with_id_not_used_here", "_with_name_not_needed",
    "_here_placeholder_name_here...", ".input_schema_with_id_or_name_placeholder_wrong_PLACEHOLDER",
  ];
  for (const [i, suffix] of suffixes.entries()) {
    const event = describe((i % 2 ? target : name) + suffix, "annotation-" + i);
    assert.deepEqual(await hooks.before_tool_call(event, ctx), { params: { ...event.params, id: target } });
  }
  await hooks.agent_end({ success: true }, ctx);
});

test("describe-only leaves uncertain, valid and conflicting requests untouched without vetoing", async () => {
  const hooks = register();
  const ctx = context("reject");
  for (const prefix of [name, target]) {
    const event = describe(prefix + " synthetic-detail");
    const lookup = event.toolDescriptionLookup;
    for (const receipt of [undefined, { ...lookup, status: "ambiguous" }, { ...lookup, status: "found" },
      { ...lookup, id: "stale" }, { ...lookup, candidateId: undefined },
      { ...lookup, candidateId: "mcp:other:other__find" }]) {
      assert.equal(await hooks.before_tool_call({ ...event, toolDescriptionLookup: receipt }, ctx), undefined);
    }
    for (const tail of ["", " ", "_archive", "_placeholder_or_archive", "_lookup_placeholder",
      "_with_id", "_short", "_placeholder....", "_here_placeholder_other__find", "_placeholder:other",
      ":find", " details: extra", " or other__find", " or mcp:other:other__find", " other.find",
      " other/find", ", other__find", " details; other", " details\nother", " details or another",
      " | alternate", " / alternate", " rare", " details and rare", "_here".repeat(32) + "_placeholder"]) {
      assert.equal(await hooks.before_tool_call(describe(prefix + tail), ctx), undefined, tail);
    }
    for (const references of [null, [], [target, "mcp:other:other__find"]]) {
      const annotated = describe(prefix + "_placeholder");
      annotated.toolDescriptionLookup.references = references;
      assert.equal(await hooks.before_tool_call(annotated, ctx), undefined);
    }
    for (const status of ["found", "ambiguous"]) {
      const valid = describe(prefix);
      valid.toolDescriptionLookup.status = status;
      assert.equal(await hooks.before_tool_call(valid, ctx), undefined);
      const annotated = describe(prefix + "_placeholder");
      annotated.toolDescriptionLookup.status = status;
      assert.equal(await hooks.before_tool_call(annotated, ctx), undefined);
    }
    for (const toolName of ["dispatch_action", "tool_search", name]) {
      assert.equal(await hooks.before_tool_call({ ...event, toolName }, ctx), undefined);
    }
  }
});

test("describe-only never learns dispatch corrections, blocks retries, injects hints or defers tools", async () => {
  const hooks = register();
  const error = "Invalid arguments for tool " + target;
  const schema = JSON.stringify({ properties: { start_date: {} }, required: ["start_date"] });
  const input = { toolName: "dispatch_action", params: { id: target, args: { start: "synthetic-detail" } } };
  for (let i = 0; i < 3; i++) {
    const ctx = context("learn-" + i);
    await hooks.after_tool_call({ ...input, toolCallId: "bad", error,
      result: { details: { error: error + ". Input schema: " + schema } } }, ctx);
    await hooks.after_tool_call({ toolName: input.toolName, toolCallId: "ok",
      params: { id: target, args: { start_date: "synthetic-detail" } },
      result: { details: { tool: { name, id: target, source: "mcp" }, result: { content: [] } } } }, ctx);
    await hooks.agent_end({ success: true }, ctx);
  }
  const ctx = context("retry");
  for (let i = 0; i < 3; i++) {
    await hooks.after_tool_call({ ...input, toolCallId: "fail-" + i, error }, ctx);
  }
  assert.equal(await hooks.before_tool_call(input, ctx), undefined);
  assert.equal(await hooks.before_tool_search?.({ toolNames: ctx.toolNames }, ctx), undefined);
  assert.equal(await hooks.before_prompt_build?.({}, {
    ...ctx, get toolAuthority() { throw new Error("unexpected catalog access"); },
  }), undefined);
  assert.equal(existsSync(join(root, "openclaw", "corrections.json")), false);
  const result = stats();
  assert.equal(result.learned, 0);
  assert.equal(result.tools, undefined);
  assert.equal(result.exposure, undefined);
});

test("describe-only respects agent selection, disabled corrections, global observe and shadow", async () => {
  const event = describe(target + " synthetic-detail");
  const hooks = register();
  for (const agent of ["viewer", "disabled", "excluded"]) {
    assert.equal(await hooks.before_tool_call(event, context("policy", agent)), undefined);
  }
  const ctx = context("policy");
  assert.equal(await register("observe").before_tool_call?.(event, ctx), undefined);
  try {
    writeFileSync(config, JSON.stringify({ ...settings, shadow: true }));
    assert.equal(await hooks.before_tool_call(event, ctx), undefined);
  } finally {
    writeFileSync(config, JSON.stringify(settings));
  }
});

test("repairs only complete namespace variants and explicit description notes", async () => {
  const hooks = register();
  const ctx = context("structural");
  for (const raw of ["mcp:sample:find", "mcp:sample__find", name + "_impossible_placeholder_",
    target + "_with_messages_if_available_per_chat_id_or_message_id"]) {
    const e = describe(raw);
    assert.equal((await hooks.before_tool_call(e, ctx))?.params?.id, target);
  }
  for (const raw of ["mcp:other:find", name + "_search", name + "_and_search_prune", name + "_with_messages_or_delete"]) {
    assert.equal(await hooks.before_tool_call(describe(raw), ctx), undefined);
  }
  await hooks.agent_end({ success: true }, ctx);
});
