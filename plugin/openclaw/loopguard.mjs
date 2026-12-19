import { createHash } from "node:crypto";

const digest = value => createHash("sha256").update(JSON.stringify(value)).digest("hex");
const blockReason = "This exact tool call failed three times in this run. " +
  "Check the tool name and schema, change the input, or try a different approach.";

// Dynamic catalogs can exceed the bundle's 64-character name limit. Look for
// a short cycle with at least 64 consecutive matches in a bounded prefix.
function malformedDescription(event) {
  if (event.toolName !== "tool_describe" || typeof event.params?.id !== "string") return false;
  const id = event.params.id.slice(0, 256).trim();
  const prefix = /^mcp:([A-Za-z][A-Za-z0-9_-]{0,29}):/.exec(id);
  if (!prefix) return false;
  const name = id.slice(prefix[0].length);
  if (!name.startsWith(prefix[1] + "__")) return false;
  if (/[\s:]/.test(name)) return true;
  for (let period = 1; period <= 32 && period + 64 <= name.length; period++) {
    let matches = 0;
    for (let i = period; i < name.length; i++) {
      matches = name[i] === name[i - period] ? matches + 1 : 0;
      if (matches >= 64) return true;
    }
  }
  return false;
}

function runKey(event, ctx) {
  const run = event.runId ?? ctx.runId;
  const call = event.toolCallId ?? ctx.toolCallId;
  if (!ctx.agentId || !run || !event.toolName || /^tool_call:.+:[^:]+:\d+$/.test(call)) return;
  return digest([process.env.OPENCLAW_STATE_DIR, process.env.OPENCLAW_PROFILE, ctx.agentId, run]);
}

// Compare JSON values, not just field names. Keep list order, ignore object
// insertion order, and include the whole dispatch_action envelope (id and args).
function ordered(value) {
  if (value === null || typeof value === "boolean" || typeof value === "string" ||
      Number.isFinite(value)) return value;
  if (Array.isArray(value)) return value.map(ordered);
  if (typeof value !== "object" || ![null, Object.prototype].includes(Object.getPrototypeOf(value))) {
    throw new TypeError("Non-JSON tool input");
  }
  return Object.fromEntries(Object.keys(value).sort().map(key => [key, ordered(value[key])]));
}

function fingerprint(event) {
  try {
    return digest([event.toolName, ordered(event.params)]);
  } catch {
    // Malformed or cyclic input is not evidence that two requests are equal.
    return undefined;
  }
}

export function createLoopGuard() {
  // A registration can outlive many runs. Retain only digests and small counts.
  const runs = new Map();
  function after(event, ctx, item) {
    // A veto also yields an after_tool_call with an error on OpenClaw 2026.12.8.
    if (!item?.call || !["ok", "unknown", "invalid", "error"].includes(item.kind)) return;
    const details = event.result?.details;
    if (details?.status === "blocked" ||
        (event.toolName === "dispatch_action" && details?.result?.details?.status === "blocked")) return;
    const key = runKey(event, ctx);
    if (!key) return;
    const state = runs.get(key) ?? { seen: new Set(), failures: new Map() };
    const { seen, failures } = state;
    if (seen.has(item.call)) return;
    runs.delete(key);
    if (runs.size >= 128) runs.delete(runs.keys().next().value);
    runs.set(key, state);
    if (seen.size >= 256) seen.delete(seen.values().next().value);
    seen.add(item.call);
    if (item.kind === "ok") {
      // A successful step may have fixed the cause of an earlier failure.
      failures.clear();
      return;
    }
    const input = fingerprint(event);
    if (!input) return;
    const count = failures.get(input) ?? 0;
    failures.delete(input);
    if (failures.size >= 64) failures.delete(failures.keys().next().value);
    failures.set(input, Math.min(3, count + 1));
  }

  function before(event, ctx) {
    const key = runKey(event, ctx);
    if (!key) return;
    if (malformedDescription(event)) {
      return {
        block: true,
        blockReason: "Malformed tool id. Use tool_search and copy one exact id into tool_describe.",
      };
    }
    const state = runs.get(key);
    if (state?.failures.size && state.failures.get(fingerprint(event)) === 3) {
      return { block: true, blockReason };
    }
  }

  return { after, before };
}
