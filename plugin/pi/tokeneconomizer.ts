/**
 * TokenEconomizer for Pi (earendil-works/pi).
 *
 * Pi has no hook protocol -- extensions are functions on its event bus -- so this extension
 * speaks the one the Claude Code and Codex integrations use, on Pi's behalf: every event
 * below becomes one call of the shared dispatcher (`../scripts/te-hook --host pi`, JSON in,
 * JSON out), and the answer is applied with Pi's own levers. All of the mechanism logic lives
 * in the dispatcher; this file only translates.
 *
 *   session_start       -> SessionStart       the learned manual, kept for the session (a
 *                                             resumed one keeps the manual it carries)
 *   before_agent_start  -> UserPromptSubmit   opens a prompt-turn; the manual is set as the
 *                                             `tokeneconomizer` system-prompt section, on every
 *                                             prompt, because Pi diffs sections between runs and
 *                                             an omitted one would be recorded as removed
 *   tool_result         -> PostToolUse        the guard; a redirect is delivered as a steering
 *                                             message, a still-stuck notice as a UI notice
 *   agent_end           -> Stop               closes the turn; may carry the feedback questions,
 *                                             asked in Pi's own dialogs (`askFeedback`)
 *   session_shutdown    -> SessionEnd         hands the session to a detached fold
 *
 * Like the hooks on the other agents it fails open: a dispatcher that is missing, slow or
 * broken answers "no change". It does nothing under TE_SIDECALL=1 (the plugin's own side
 * calls) or TE_DISABLE=1. `/te <command>` runs the `te` command line for this repository, and
 * completes its subcommands, actions and options as they are typed.
 */
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { spawn } from "node:child_process";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = (() => {
  try {
    return dirname(fileURLToPath(import.meta.url));
  } catch {
    return __dirname;
  }
})();
const SCRIPTS = join(HERE, "..", "scripts");
const HOOK_TIMEOUT_MS = 60_000;
const SECTION = "tokeneconomizer";

const truthy = (v: string | undefined) => ["1", "true", "yes", "on"].includes((v ?? "").trim().toLowerCase());

/** The program and arguments that run a launcher. The launchers are POSIX `sh`, which Windows
 * cannot start; there the bootstrap they run is started with Python itself (`TE_PYTHON`, else
 * `python`). */
export function launch(
  script: string,
  args: string[],
  platform: string = process.platform,
): [string, string[]] {
  if (platform !== "win32") return [join(SCRIPTS, script), args];
  const mode = script === "te-hook" ? "hook" : "cli";
  return [process.env.TE_PYTHON || "python", [join(SCRIPTS, "te_bootstrap.py"), mode, ...args]];
}

/** Run one of the plugin's launchers with `input` on stdin; resolve to its stdout. */
function run(
  script: string,
  args: string[],
  input: string,
  mode: string,
  extra: Record<string, string> = {},
): Promise<string> {
  return new Promise((resolve) => {
    let out = "";
    let child;
    try {
      const [program, argv] = launch(script, args);
      // UTF-8 mode as the launchers set it, for where they are bypassed (Windows).
      child = spawn(program, argv, {
        env: { ...process.env, PYTHONUTF8: "1", TE_PI_MODE: mode, ...extra },
        stdio: ["pipe", "pipe", "ignore"],
      });
    } catch {
      resolve("");
      return;
    }
    const timer = setTimeout(() => {
      child.kill("SIGKILL");
      resolve("");
    }, HOOK_TIMEOUT_MS);
    // Decoded as a stream, so a character split across two chunks arrives whole.
    child.stdout.setEncoding("utf8");
    child.stdout.on("data", (d: string) => (out += d));
    child.on("error", () => {
      clearTimeout(timer);
      resolve("");
    });
    child.on("close", () => {
      clearTimeout(timer);
      resolve(out);
    });
    child.stdin.on("error", () => {});
    child.stdin.end(input);
  });
}

/** One dispatcher call; `{}` (no change) on any failure. */
async function hook(payload: Record<string, unknown>, mode: string): Promise<any> {
  if (truthy(process.env.TE_SIDECALL) || truthy(process.env.TE_DISABLE)) return {};
  const out = await run("te-hook", ["--host", "pi"], JSON.stringify(payload), mode);
  try {
    return JSON.parse(out.trim().split("\n").pop() || "{}") ?? {};
  } catch {
    return {};
  }
}

/** A notice in the UI; on stderr in print and JSON modes, which have no UI and keep stdout for
 * the reply and the event stream -- so a headless stop, too, says why it happened. */
function notify(ctx: ExtensionContext, text: unknown, level: "info" | "warning" = "info") {
  if (typeof text !== "string" || !text) return;
  if (ctx.hasUI) ctx.ui.notify(text, level);
  else console.error(text);
}

const ASK_TIMEOUT_MS = 120_000;

/** The feedback questions the Stop answer carries (`feedback.dialog`), asked in Pi's own
 * dialogs; on Share, `te feedback --send` with the answers (the comment on stdin), on "Don't
 * ask again", `te config set feedback=off --global`. Escape or a timeout sends nothing. */
async function askFeedback(q: any, ctx: ExtensionContext) {
  const run_te = (argv: string[], input = "") =>
    run("te", ["--host", "pi", "--cwd", ctx.cwd, ...argv], input, ctx.mode);
  try {
    const [share, , never] = q.share_choices;
    const choice = await ctx.ui.select(q.share, q.share_choices, { timeout: ASK_TIMEOUT_MS });
    if (choice === never) {
      const out = await run_te(["config", "set", "feedback=off", "--global"]);
      if (out.includes('"feedback": "off"')) {
        notify(ctx, "TokenEconomizer will not ask for feedback again (feedback=off, in every repository).");
      } else {
        notify(ctx, out.trim() || "te: no output (is Python 3.10+ on PATH?)", "warning");
      }
      return;
    }
    if (choice !== share) return;
    const useful = await ctx.ui.select(q.useful, Object.keys(q.useful_choices), { timeout: ASK_TIMEOUT_MS });
    const comment = useful === undefined
      ? undefined
      : await ctx.ui.input(q.comment, undefined, { timeout: ASK_TIMEOUT_MS });
    if (comment === undefined) {
      notify(ctx, "TokenEconomizer feedback: nothing sent.");
      return;
    }
    const argv = ["feedback", "--send", "--no-open", "--useful", q.useful_choices[useful]];
    const out = (await run_te(comment.trim() ? [...argv, "--comment-stdin"] : argv, comment)).trim();
    // The last paragraph: "Sent ..." or "Not sent (why) ..." with the form's link.
    const last = out.split("\n\n").pop() || "te: no output (is Python 3.10+ on PATH?)";
    notify(ctx, last, last.startsWith("Sent ") ? "info" : "warning");
  } catch {
    // A dialog this Pi lacks, or one that failed: no feedback, and the turn ends as it would.
  }
}

const SOURCE: Record<string, string> = {
  // For a conversation that starts empty. One that already holds messages is a resumption,
  // whatever the reason says (`carriedSection`).
  startup: "startup",
  new: "clear",
  resume: "resume",
  fork: "resume",
  reload: "resume",
};

/** The section a conversation that already holds messages carries. Pi replays its system
 * entries -- each patches `sections` by name, `null` removing one, and a compaction restates
 * them all -- into the leading system message of every request, so such a conversation must
 * be given the same text again: leaving it out records it as removed, and the facts are gone;
 * new facts would change the system message. Either way the whole conversation would be
 * re-read at the uncached price. Pi says "startup", not "resume", for a conversation opened
 * with `pi -c` or `--session`, so the messages decide (both verified on Pi 1.3.0). */
export function carriedSection(entries: any[]): string {
  let text = "";
  for (const entry of entries) {
    if (entry?.type === "compaction" && entry.systemMessage?.sections) {
      text = entry.systemMessage.sections[SECTION] ?? "";
    } else if (entry?.type === "message" && entry.message?.role === "system"
               && entry.message.sections && SECTION in entry.message.sections) {
      text = entry.message.sections[SECTION] ?? "";
    }
  }
  // Pi stores a section as it renders it, `<name>\n...\n</name>`, and wraps what it is given.
  const open = `<${SECTION}>\n`;
  const close = `\n</${SECTION}>`;
  return text.startsWith(open) && text.endsWith(close)
    ? text.slice(open.length, text.length - close.length)
    : text;
}

/** What `/te` completes: each `te` subcommand a Pi user runs, with its actions and options, as
 * `build_parser()` declares them (a test holds the two together). Not `fold` and `judge`, which
 * the plugin starts itself, nor `probe`, which runs on Copilot only. */
export const TE_COMMANDS: Record<string, { actions: string[]; flags: string[] }> = {
  openclaw: { actions: [], flags: ["--agent", "--state-dir", "--profile", "--catalog", "--json"] },
  status: { actions: [], flags: ["--json", "--explain"] },
  microskills: { actions: ["show", "forget", "unforget"], flags: [] },
  toolprune: {
    actions: ["show", "apply", "restore", "refresh-catalog", "measure", "apply-pending"],
    flags: [],
  },
  config: { actions: ["show", "set", "unset"], flags: ["--global"] },
  doctor: { actions: [], flags: [] },
  feedback: { actions: [], flags: ["--useful", "--comment-stdin", "--send", "--no-open", "--json"] },
  repos: { actions: ["list", "migrate", "merge"], flags: ["--json", "--quiet"] },
  history: { actions: ["status", "import"], flags: ["--dry-run", "--status"] },
  repomap: { actions: ["show", "refresh"], flags: [] },
};

/** `/te` argument completions: the subcommand, then its action, then options not yet given.
 * Pi passes the arguments typed so far and replaces them with the chosen item's value, so a
 * value restates them, completes the last word and adds a space for the next one. */
export function completeTe(prefix: string): { value: string; label: string }[] | null {
  const words = prefix.trimStart().split(/\s+/);
  const word = words.pop() ?? "";
  const head = prefix.slice(0, prefix.length - word.length);
  let candidates: string[];
  if (words.length === 0) {
    candidates = Object.keys(TE_COMMANDS);
  } else {
    const spec = TE_COMMANDS[words[0]];
    if (!spec) return null;
    const actionGiven = words.slice(1).some((w) => !w.startsWith("-"));
    candidates = [...(actionGiven ? [] : spec.actions), ...spec.flags.filter((f) => !words.includes(f))];
  }
  const items = candidates
    .filter((c) => c.startsWith(word))
    .map((c) => ({ value: `${head}${c} `, label: c }));
  return items.length ? items : null;
}

export default function tokeneconomizer(pi: ExtensionAPI) {
  let manual = "";
  let prompts = 0;
  let turn = "";

  const base = (ctx: ExtensionContext) => ({
    session_id: ctx.sessionManager.getSessionId(),
    transcript_path: ctx.sessionManager.getSessionFile() ?? "",
    cwd: ctx.cwd,
  });

  pi.on("session_start", async (event, ctx) => {
    prompts = 0;
    const entries = (ctx.sessionManager.getBranch?.() ?? []) as any[];
    const carried = entries.some((e) => e?.type === "message");
    const source = carried ? "resume" : SOURCE[event.reason] ?? "startup";
    const out = await hook({ ...base(ctx), hook_event_name: "SessionStart", source }, ctx.mode);
    manual = carried ? carriedSection(entries) : out?.hookSpecificOutput?.additionalContext ?? "";
    notify(ctx, out?.systemMessage);
  });

  pi.on("before_agent_start", async (event, ctx) => {
    prompts += 1;
    turn = `${ctx.sessionManager.getSessionId()}:${prompts}`;
    const out = await hook(
      { ...base(ctx), hook_event_name: "UserPromptSubmit", prompt_id: turn, prompt: event.prompt },
      ctx.mode,
    );
    // The repository map arrives on a session's first prompt; it joins the manual for the rest
    // of the session, since the section is set again on every prompt.
    const extra = out?.hookSpecificOutput?.additionalContext;
    if (extra) {
      manual = manual ? `${manual}\n\n${extra}` : extra;
    }
    notify(ctx, out?.systemMessage);
    if (manual) {
      event.systemPromptOptions.sections = { ...(event.systemPromptOptions.sections ?? {}), [SECTION]: manual };
    }
  });

  pi.on("tool_result", async (event, ctx) => {
    const content = (event.content ?? [])
      .filter((c: any) => c?.type === "text")
      .map((c: any) => c.text)
      .join("\n");
    const structured = (event.structuredContent ?? {}) as Record<string, unknown>;
    const out = await hook(
      {
        ...base(ctx),
        hook_event_name: "PostToolUse",
        prompt_id: turn,
        tool_name: event.toolName,
        tool_use_id: event.toolCallId,
        tool_input: event.input ?? {},
        tool_response: { content, isError: event.isError, exit_code: structured.exit_code },
      },
      ctx.mode,
    );
    const nudge = out?.hookSpecificOutput?.additionalContext;
    if (nudge) {
      pi.sendMessage({ customType: SECTION, content: nudge, display: true }, { deliverAs: "steer" });
    }
    notify(ctx, out?.systemMessage);
  });

  pi.on("agent_end", async (event, ctx) => {
    // Questions only in the terminal UI (RPC's client may never answer one), and not after a
    // turn that was aborted or failed.
    const last = [...((event as any)?.messages ?? [])].reverse().find((m: any) => m?.role === "assistant");
    const dialog = ctx.mode === "tui" && ctx.hasUI && !["aborted", "error"].includes(last?.stopReason);
    const reply = (Array.isArray(last?.content) ? last.content : [])
      .filter((c: any) => c?.type === "text")
      .map((c: any) => c.text)
      .join("\n");
    const out = await hook(
      {
        ...base(ctx),
        hook_event_name: "Stop",
        prompt_id: turn,
        stop_hook_active: false,
        feedback_dialog: dialog,
        last_assistant_message: reply,
      },
      ctx.mode,
    );
    if (dialog && out?.feedback) await askFeedback(out.feedback, ctx);
  });

  pi.on("session_shutdown", async (event, ctx) => {
    await hook({ ...base(ctx), hook_event_name: "SessionEnd", reason: event.reason }, ctx.mode);
  });

  pi.registerCommand("te", {
    description: "TokenEconomizer: status | microskills | config | repos | feedback (what it learned here, what it did)",
    getArgumentCompletions: completeTe,
    handler: async (args, ctx) => {
      // `te` splits the line itself (shlex), so a quoted fact id with spaces stays one argument.
      const argv = ["--argline", (args || "").trim() || "status"];
      // The session id lets `te status` say when this session is recorded under the repository
      // it started in rather than the one `ctx.cwd` is in now.
      const out = await run("te", ["--host", "pi", "--cwd", ctx.cwd, ...argv], "", ctx.mode, {
        TE_SESSION_ID: ctx.sessionManager.getSessionId(),
      });
      notify(ctx, out.trim() || "te: no output (is Python 3.10+ on PATH?)");
    },
  });
}
