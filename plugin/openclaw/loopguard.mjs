import { createHash } from "node:crypto";
import { repairDescriptionId } from "../shared/tool-reference.mjs";

const digest = value => createHash("sha256").update(JSON.stringify(value)).digest("hex");
const blockReason = "This exact tool call failed three times in this run. " +
  "Check the tool name and schema, change the input, or try a different approach.";

// Dynamic catalogs can exceed the bundle's 64-character name limit. Look for
// a short cycle with at least 64 consecutive matches in a bounded prefix.
function malformedDescription(raw) {
  const id = raw.slice(0, 256).trim();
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

function checkDescription(event, corrections) {
  if (event.toolName !== "tool_describe" || typeof event.params?.id !== "string") return;
  const id = event.params.id;
  const lookup = event.toolDescriptionLookup;
  const current = lookup?.id === id;
  if (current && (lookup.status === "found" || lookup.status === "ambiguous")) return;
  if (corrections && current && lookup.status === "unknown") {
    const candidate = lookup.candidateId;
    const match = typeof candidate === "string" && candidate.length <= 256 &&
      /^mcp:([A-Za-z][A-Za-z0-9_-]{0,29}):\1__([A-Za-z0-9_-]+)$/.exec(candidate);
    if (match) {
      const namespaceSuffix = /-([A-Za-z0-9_]+)$/.exec(match[1])?.[1];
      const repaired = repairDescriptionId(id, lookup, { namespaceSuffix, localName: match[2] });
      if (repaired) return { params: { ...event.params, id: repaired } };
    }
  }
  if (malformedDescription(id)) {
    return {
      block: true,
      blockReason: "Malformed tool id. Use tool_search and copy one exact id into tool_describe.",
    };
  }
}

function descriptionAnnotation(tail) {
  if (tail.length > 160 || !/^[._]/.test(tail)) return false;
  const note = tail.slice(1).toLowerCase().replace(/\.{1,3}$/, "");
  if (/^(?:short|brief)_?after_?(?:error|failure)$/.test(note)) return true;
  if (/^with_(?:id|name)_not_(?:used|needed)(?:_here)?$/.test(note)) return true;
  const words = note.split("_");
  return words.includes("placeholder") && words.every((word, i) =>
    /^(?:placeholder|here|input|output|schema|with|id|name|wrong)$/.test(word) ||
    (word === "or" && words[i - 1] === "id" && words[i + 1] === "name"));
}

export function descriptionOnly(event, ctx) {
  if (event.toolName !== "tool_describe" || !runKey(event, ctx)) return;
  const id = event.params?.id;
  const lookup = event.toolDescriptionLookup;
  if (typeof id !== "string" || id.length > 65536 || lookup?.id !== id || lookup.status !== "unknown") return;
  const target = lookup.candidateId;
  if (typeof target !== "string" || target.length > 256) return;
  const parts = /^mcp:([A-Za-z][A-Za-z0-9_-]{0,29}):(\1__([A-Za-z0-9_-]+))$/.exec(target);
  if (!parts) return;
  const ref = id.startsWith("mcp:") ? target : parts[2];
  if (!id.startsWith(ref) || id === ref) return;
  const tail = id.slice(ref.length);
  if (lookup.references === undefined && descriptionAnnotation(tail)) {
    return { params: { ...event.params, id: target } };
  }
  if (ref !== target && (!/^\s+\S/.test(tail) || lookup.references !== undefined)) return;
  if (lookup.references === undefined && /^\s/.test(tail)) {
    if (/[,;|/\n\r]|\b(?:or|oder|alternatively|alternativ)\b/i.test(tail.trimStart())) return;
    if (Array.isArray(ctx.toolNames)) {
      const words = new Set(tail.match(/[A-Za-z0-9_-]+/g));
      if (ctx.toolNames.some(name => words.has(name))) return;
    }
  }
  const normalized = target + tail;
  const repair = repairDescriptionId(normalized, { ...lookup, id: normalized }, {
    namespaceSuffix: /-([A-Za-z0-9_]+)$/.exec(parts[1])?.[1],
    localName: parts[3],
  });
  if (repair === target) return { params: { ...event.params, id: target } };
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

  function before(event, ctx, corrections = false) {
    const key = runKey(event, ctx);
    if (!key) return;
    const decision = checkDescription(event, corrections);
    if (decision?.block) return decision;
    const state = runs.get(key);
    const proposed = decision ? { ...event, ...decision } : event;
    if (state?.failures.size && state.failures.get(fingerprint(proposed)) === 3) {
      return { block: true, blockReason };
    }
    return decision;
  }

  return { after, before };
}
