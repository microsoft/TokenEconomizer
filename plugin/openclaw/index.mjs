import { execFile } from "node:child_process";
import { createHash } from "node:crypto";
import { fileURLToPath } from "node:url";
import { checkArguments } from "./arguments.mjs";
import { createLoopGuard, descriptionOnly } from "./loopguard.mjs";

const bootstrap = fileURLToPath(new URL("../scripts/te_bootstrap.py", import.meta.url));
const digest = value => createHash("sha256").update(JSON.stringify(value)).digest("hex");
const disabled = () => [process.env.TE_DISABLE, process.env.TE_SIDECALL]
  .some(v => /^(1|true|yes|on)$/i.test(v?.trim() ?? ""));
const record = x => x !== null && typeof x === "object" && !Array.isArray(x);

const scopeOf = ctx => digest([process.env.OPENCLAW_STATE_DIR, process.env.OPENCLAW_PROFILE, ctx.agentId]);
const blocked = event => event.result?.details?.status === "blocked" ||
  event.result?.details?.result?.details?.status === "blocked";

// Policies can narrow the global mode. An override never admits an agent.
function agentPolicy(config, id) {
  const policies = config.agentPolicies;
  const legacy = policies === undefined;
  if (!legacy && !record(policies)) return;
  const overrides = !legacy && Object.hasOwn(policies, id) ? policies[id] : {};
  if (!record(overrides)) return;
  const modes = ["observe", "correct", "active"];
  const ceiling = config.mode ?? "observe";
  const requested = Object.hasOwn(overrides, "mode") ? overrides.mode : ceiling;
  const descriptions = ceiling === "active" && requested === "describe-only";
  const mode = requested === "describe-only" ? "observe" :
    modes[Math.min(modes.indexOf(ceiling), modes.indexOf(requested))];
  const { protectedTools = [] } = overrides;
  if (!mode || !Array.isArray(protectedTools) || !protectedTools.every(s => typeof s === "string")) return;
  const active = mode === "active";
  const corrections = mode !== "observe" && (overrides.corrections ?? true) === true;
  return {
    descriptions: descriptions && overrides.corrections === true,
    passive: !legacy && mode === "observe",
    corrections,
    argumentChecks: active && corrections ? overrides.argumentChecks : undefined,
    learnCorrections: legacy || corrections,
    hints: active && (overrides.hints ?? true) === true,
    loopGuard: active && (overrides.loopGuard ?? true) === true,
    placement: active && (overrides.placement ?? true) === true,
    protectedTools: new Set(protectedTools),
  };
}

// Count one model-facing attempt, even if dispatch_action also emitted a
// synthetic tool_call:<outer>:<name>:<n> event for its inner execution.
function observation(event, ctx, passive) {
  const run = event.runId ?? ctx.runId;
  const call = event.toolCallId ?? ctx.toolCallId;
  if (!run || !call || !event.toolName || /^tool_call:.+:[^:]+:\d+$/.test(call)) return;
  const dispatch = event.toolName === "dispatch_action";
  const rawId = dispatch ? event.params?.id : event.toolName;
  const id = typeof rawId === "string" ? rawId : event.toolName;
  const result = event.result;
  const details = result?.details;
  const nested = dispatch ? details?.result : undefined;
  const error = event.error || details?.error;
  const failed = error || result?.isError || details?.status === "error" ||
    nested?.isError || nested?.details?.status === "error";
  const kind = /^Unknown tool id:/i.test(error) ? "unknown" :
    /^Invalid arguments for tool\b/i.test(error) ? "invalid" :
    failed ? "error" : result == null || (dispatch && nested == null) ? "incomplete" : "ok";
  // Preserve provider identity. Only combine the MCP shorthand and full id
  // when the namespace in the registered name agrees with the server.
  const resolved = dispatch && typeof details?.tool?.id === "string" ? details.tool.id : id;
  const short = resolved.startsWith("mcp:") ? resolved.slice(4) : resolved;
  const name = /^[^:]+__[^:]+$/.test(short) ? "mcp:" + short.split("__")[0] + ":" + short : resolved;
  const attempt = {
    scope: scopeOf(ctx), run: digest(run), call: digest(call), tool: digest(name),
    kind, route: dispatch ? "dispatch" : "direct",
  };
  if (passive) return { ...attempt, passive: true };
  const args = dispatch ? event.params?.args : event.params;
  return {
    ...attempt,
    shape: digest([kind === "unknown" ? id : name, record(args) ? Object.keys(args).sort() : []]),
    verifiedMcp: dispatch && details?.tool?.source === "mcp" && details.tool.id === name,
  };
}

// A macOS gateway may put the system Python 3.9 first. The shared launcher
// probes versioned executables when there is no explicit interpreter.
function hook(payload) {
  const explicit = process.env.TE_PYTHON;
  const [command, args] = explicit || process.platform === "win32"
    ? [explicit || "python", ["-I", "-B", bootstrap, "hook"]]
    : ["/bin/sh", [fileURLToPath(new URL("../scripts/te-hook", import.meta.url))]];
  return new Promise(resolve => {
    const child = execFile(command, [...args, "--host", "openclaw"],
      { timeout: 2500, maxBuffer: 160 * 1024, windowsHide: true, killSignal: "SIGKILL" },
      (err, stdout) => {
        if (err) return resolve({});
        try { resolve(JSON.parse(stdout) ?? {}); } catch { resolve({}); }
      });
    child.stdin.on("error", () => {});
    child.stdin.end(JSON.stringify(payload));
  }).catch(() => ({}));
}

// The error text sent to the model can be truncated. Use the dispatcher's
// complete validation diagnostic. A different successful query in the same
// run is never authority to infer a mapping from its values.
function inputSchema(details) {
  const marker = ". Input schema: ";
  const message = details?.error;
  if (typeof message !== "string" || !message.includes(marker)) return;
  try {
    const schema = JSON.parse(message.slice(message.indexOf(marker) + marker.length));
    if (record(schema.properties) && Array.isArray(schema.required)) return schema;
  } catch {
    // A partial diagnostic cannot establish a field name.
  }
}

function rejectsAliases(details, pairs) {
  const schema = inputSchema(details);
  return schema && pairs.every(([from, to]) => !Object.hasOwn(schema.properties, from) &&
    Object.hasOwn(schema.properties, to) && schema.required.includes(to));
}

// Only exact configured names and their full MCP ids are valid retry targets.
// "mcp:server__tool" is a common hybrid of the two presentations.
function match(event, ctx, config) {
  const run = event.runId ?? ctx.runId;
  if (event.toolName !== "dispatch_action" || !run) return;
  const { id, args = {} } = event.params ?? {};
  if (typeof id !== "string" || !record(args)) return;
  for (const { name, aliases = {} } of config.tools ?? []) {
    const mcpId = name.includes("__") ? "mcp:" + name.split("__")[0] + ":" + name : null;
    const hybrid = mcpId && id === "mcp:" + name;
    if (id !== name && !hybrid && id !== mcpId) continue;
    const fields = Object.keys(args).sort();
    const pairs = fields.filter(k => Object.hasOwn(aliases, k)).map(k => [k, aliases[k]]);
    const mapped = fields.map(k => Object.hasOwn(aliases, k) ? aliases[k] : k);
    if (new Set(mapped).size !== fields.length) return;
    const scope = digest([process.env.OPENCLAW_STATE_DIR, process.env.OPENCLAW_PROFILE,
      ctx.agentId, name, Object.entries(aliases).sort(), [...mapped].sort()]);
    return { scope, run: digest(run), name, args, fields, mapped, pairs, hybrid, mcpId };
  }
}

export default {
  id: "tokeneconomizer",
  name: "TokenEconomizer",
  register(api) {
    const config = api.pluginConfig ?? {};
    const agents = Array.isArray(config.agents) ? config.agents : [];
    const policies = new Map(agents.map(id => [id, agentPolicy(config, id)]));
    const policyFor = ctx => ctx.agentId && !disabled() ? policies.get(ctx.agentId) : undefined;
    const pending = new Map();
    const writes = new Map();
    const retirements = new Set();
    const options = { matcher: ["dispatch_action"] };
    let warned = false;
    async function request(payload) {
      const result = await hook(payload);
      if (!warned && !Object.keys(result).length) {
        warned = true;
        api.logger?.warn("TokenEconomizer hook unavailable. Check Python 3.10+, TE_PYTHON and the state directory.");
      }
      return result;
    }

    // Do not spawn a process for each event in a parallel tool burst. Only
    // reduced observations reach the queue. No agent_end or transcript access.
    const queue = [];
    let draining;
    function observe(item) {
      if (queue.length >= 512) {
        if (!warned) api.logger?.warn("TokenEconomizer observation backlog full. Skipping events.");
        warned = true;
        return;
      }
      queue.push(item);
      draining ??= Promise.resolve().then(async () => {
        try {
          while (queue.length) await request({ op: "observe", events: queue.splice(0, 64) });
        } finally {
          draining = undefined;
        }
      });
      return draining;
    }

    // OpenClaw delivers observations asynchronously. A new attempt should
    // see a pending retirement before it consults the persisted evidence.
    function save(scope, run, shape, op) {
      const write = Promise.resolve(writes.get(scope)).then(async () => {
        if (op === "forget" || retirements.has(scope)) {
          const result = await request({ op: "forget", scope, shape, run });
          if (!result.retired) {
            retirements.add(scope);
            return;
          }
          retirements.delete(scope);
        }
        if (op === "confirm") await request({ op, scope, shape, run });
      });
      writes.set(scope, write);
      return write.finally(() => {
        if (writes.get(scope) === write) writes.delete(scope);
      });
    }

    function metric(kind, event, ctx, id, fields) {
      const run = event.runId ?? ctx.runId;
      if (!run || !id || !policyFor(ctx)) return;
      return observe({ op: "metrics", scope: scopeOf(ctx), run: digest(run),
        id: digest(id), kind, ...fields });
    }

    const active = config.mode === "active";
    const guard = active && createLoopGuard();
    const usage = new Map();
    const schemas = new Map();
    const prompted = new Set();

    async function correct(event, ctx) {
      const call = match(event, ctx, config);
      if (!call) return;
      const { scope, run, hybrid, mcpId, fields, mapped, pairs, args } = call;
      if ((!hybrid && !pairs.length) || writes.has(scope)) return;
      if (retirements.has(scope)) {
        await save(scope, run, digest(fields), "forget");
        return;
      }
      const idKey = digest("mcp-id");
      const fieldKey = digest(fields);
      const { learned } = await request({ op: "lookup", scope, run, shapes: [idKey, fieldKey] });
      if (!Array.isArray(learned)) return;
      const params = { ...event.params };
      if (hybrid) {
        if (!learned.includes(idKey)) return;
        params.id = mcpId;
      }
      if (pairs.length && learned.includes(fieldKey)) {
        params.args = Object.fromEntries(fields.map((k, i) => [mapped[i], args[k]]));
      }
      if (writes.has(scope) || retirements.has(scope)) return;
      if (params.id !== event.params.id || params.args !== event.params.args) return { params };
    }

    if (active || config.mode === "correct") {
      api.on("before_tool_call", async (event, ctx) => {
        const policy = policyFor(ctx);
        if (policy?.descriptions) {
          const repair = descriptionOnly(event, ctx);
          if (!repair || (await request({ op: "guard" })).intervene !== true) return;
          void metric("correct", event, ctx, event.toolCallId ?? ctx.toolCallId);
          return repair;
        }
        if (!policy || (!policy.corrections && !policy.loopGuard)) return;
        let edit = policy.corrections && config.tools?.length ? await correct(event, ctx) : undefined;
        let proposed = edit ? { ...event, ...edit } : event;
        if (policy.argumentChecks) {
          const checked = checkArguments(proposed, policy.argumentChecks);
          if (checked && (await request({ op: "guard" })).intervene === true) {
            if (checked.block) {
              void metric("block", event, ctx, event.toolCallId ?? ctx.toolCallId);
              return checked;
            }
            edit = checked;
            proposed = { ...event, ...edit };
          }
        }
        if (policy.loopGuard && guard.before(proposed, ctx, policy.corrections)) {
          const { intervene } = await request({ op: "guard" });
          if (typeof intervene !== "boolean") return;
          // Another call can make progress while we check the global settings.
          const decision = intervene && guard.before(proposed, ctx, policy.corrections);
          if (decision) {
            void metric(decision.block ? "block" : "correct", event, ctx, event.toolCallId ?? ctx.toolCallId);
            return decision;
          }
        }
        if (edit) void metric("correct", event, ctx, event.toolCallId ?? ctx.toolCallId);
        return edit;
      }, active ? undefined : options);
    }

    function identity(event, ctx) {
      const run = ctx.runId ?? event.runId;
      if (ctx.sessionId && run) {
        return { scope: scopeOf(ctx), session: digest(ctx.sessionId), run: digest(run) };
      }
    }

    function remember(event, item, policy) {
      const dispatch = event.toolName === "dispatch_action";
      const id = dispatch ? event.result?.details?.tool?.name ?? event.params?.id : event.toolName;
      if (typeof id !== "string") return;
      const name = id.split(":").at(-1);
      if (policy.placement && !policy.protectedTools.has(name)) {
        const key = item.scope + item.run;
        if (!usage.has(key) && usage.size >= 128) usage.delete(usage.keys().next().value);
        const used = usage.get(key) ?? new Set();
        if (used.size < 1024) used.add(digest(name));
        usage.set(key, used);
      }

      // Only a complete host validation schema can supply field labels. Never
      // save user-provided keys or values as text for a future prompt.
      if (!policy.hints || !dispatch || item.kind !== "invalid") return;
      const schema = inputSchema(event.result?.details);
      const fields = schema?.required;
      if (!fields?.length || fields.length > 16 ||
          !fields.every(f => typeof f === "string" && /^[A-Za-z_][A-Za-z0-9_.-]{0,63}$/.test(f) &&
            Object.hasOwn(schema.properties, f))) return;
      const index = item.scope + digest(name);
      if (!schemas.has(index) && schemas.size >= 256) schemas.delete(schemas.keys().next().value);
      schemas.set(index, fields);
    }

    if (active || config.agentPolicies !== undefined) {
      api.on("llm_output", (event, ctx) => {
        if (!policyFor(ctx)) return;
        const usage = {};
        for (const k of ["input", "output", "cacheRead", "cacheWrite"]) {
          const n = event.usage?.[k];
          if (Number.isSafeInteger(n) && n >= 0) usage[k] = n;
        }
        // Older hosts have no attempt id. Coalesce identical usage reports within a run.
        return metric("usage", event, ctx, event.attemptId ?? [event.sessionId, usage], { usage });
      });

      api.on("agent_end", async (event, ctx) => {
        const policy = policyFor(ctx);
        if (!policy) return;
        const { durationMs, success } = event;
        if (Number.isSafeInteger(durationMs) && durationMs >= 0 && typeof success === "boolean") {
          await metric("duration", event, ctx, event.runId ?? ctx.runId, { durationMs, success });
        }
        if (!policy.placement) return;
        const ids = identity(event, ctx);
        if (!ids) return;
        const key = ids.scope + ids.run;
        const used = [...(usage.get(key) ?? [])];
        usage.delete(key);
        if (success !== true || !Array.isArray(ctx.toolNames) || ctx.toolNames.length > 1024) return;
        const catalog = ctx.toolNames.filter(name => !policy.protectedTools.has(name));
        if (!catalog.length) return;
        await draining;
        await request({ op: "finish", ...ids, catalog, used });
      });
    }

    if (active) {
      api.on("before_prompt_build", async (event, ctx) => {
        if (!policyFor(ctx)?.hints) return;
        const ids = identity(event, ctx);
        const authority = ctx.toolAuthority;
        if (!ids || event.continuity?.state === "resumed" ||
            typeof authority?.list !== "function" || typeof authority.assertActive !== "function") return;
        const key = ids.scope + ids.session;
        if (prompted.has(key)) return;
        let catalog;
        try { catalog = authority.list(); } catch { return; }
        if (!Array.isArray(catalog) || catalog.length > 1024) return;
        const candidates = [];
        for (const name of catalog) {
          const fields = schemas.get(ids.scope + digest(name));
          if (fields) candidates.push({ name, fields });
        }
        const { context } = await request({ op: "render", ...ids, catalog, candidates });
        if (typeof context !== "string") return;
        try {
          ctx.hookInvocation?.assertActive();
          authority.assertActive();
        } catch { return; }
        if (prompted.size >= 256) prompted.delete(prompted.values().next().value);
        prompted.add(key);
        if (context) {
          void metric("hint", event, ctx, ids.session);
          return { prependContext: context };
        }
      }, { requiresToolAuthority: true });

      // Only a host that can defer the schema without revoking the tool
      // invokes this hook. Never substitute toolsAllow or edit global settings.
      api.on("before_tool_search", async (event, ctx) => {
        const policy = policyFor(ctx);
        if (!policy?.placement) return;
        const ids = identity(event, ctx);
        const names = event.toolNames;
        if (!ids || !Array.isArray(names) || !names.length || names.length > 1024) return;
        const catalog = names.filter(name => !policy.protectedTools.has(name));
        const protect = names.filter(name => policy.protectedTools.has(name));
        const { defer, placement } = await request({ op: "defer", ...ids, catalog });
        if (placement !== true || !Array.isArray(defer)) return;
        const allowed = defer.filter(n => catalog.includes(n));
        if (!allowed.length && !protect.length) return;
        try { ctx.hookInvocation?.assertActive(); } catch { return; }
        if (allowed.length) void metric("defer", event, ctx, ids.session);
        return { ...(allowed.length && { defer: allowed }), ...(protect.length && { protect }) };
      });
    }

    function learnCorrection(event, ctx) {
      const call = match(event, ctx, config);
      if (!call) return;
      const { scope, run, name, hybrid, mcpId, fields, pairs } = call;
      const key = run + scope;
      const { error, result } = event;
      const details = result?.details;
      const invalid = /^Invalid arguments for tool\b/i.test(error ?? "");
      const unknown = /^Unknown tool id:/i.test(error ?? "");
      if ((hybrid && unknown) || (!hybrid && invalid && pairs.length && rejectsAliases(details, pairs))) {
        // Only hashes survive the callback. Distinguish an id correction
        // from the subsequent field correction, even within one run.
        if (!pending.has(key) && pending.size >= 256) pending.delete(pending.keys().next().value);
        const shapes = pending.get(key) ?? new Set();
        if (shapes.size < 8) shapes.add(hybrid ? digest("mcp-id") : digest(fields));
        pending.set(key, shapes);
        return;
      }
      const target = details?.tool;
      const nested = details?.result;
      const ok = !error && !result?.isError && details?.status !== "error" &&
        target?.name === name && !nested?.isError && nested?.details?.status !== "error" &&
        Array.isArray(nested?.content);
      if ((ok && (hybrid || pairs.length)) || (!hybrid && (unknown || (invalid && !pairs.length)))) {
        pending.delete(key);
        return save(scope, run, digest(fields), "forget");
      }
      if (!ok || !pending.has(key)) return;
      const shapes = pending.get(key);
      pending.delete(key);
      if (target.source !== "mcp" || target.id !== mcpId) shapes.delete(digest("mcp-id"));
      return Promise.all([...shapes].map(shape => save(scope, run, shape, "confirm")));
    }

    api.on("after_tool_call", (event, ctx) => {
      const policy = policyFor(ctx);
      if (!policy || blocked(event)) return;
      const item = observation(event, ctx, policy.passive);
      if (item && policy.loopGuard) guard.after(event, ctx, item);
      if (item && (policy.hints || policy.placement)) remember(event, item, policy);
      const stats = item && observe(item);
      const correction = policy.learnCorrections && config.tools?.length && learnCorrection(event, ctx);
      if (stats || correction) return Promise.all([stats, correction]).then(() => undefined);
    });
  },
};
