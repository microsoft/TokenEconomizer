"""Host adapters: one per coding agent whose hooks the live controller runs under.

Claude Code and Codex speak the same hook contract -- JSON on stdin with `session_id`,
`transcript_path`, `cwd`, `hook_event_name`, and `tool_name` / `tool_input` / `tool_response` per
tool call; JSON on stdout with `hookSpecificOutput.additionalContext`, `systemMessage`, and
`continue` / `stopReason`. The differences that matter here are few, and each is an attribute of
an adapter rather than a branch in a mechanism:

  * Turn identity. Claude Code stamps every event of a prompt-turn with `prompt_id`; Codex
    stamps `turn_id`; Cursor gives one `generation_id` per prompt.
  * Stopping. The plugin never stops a turn: the guard's last rung, on every agent and in every
    mode, is a notice telling the person how to (`stop_hint`). Claude Code's `{"continue":
    false}` from PostToolUse would halt its loop (verified on 2.1.286), but Codex's replaces the
    tool result and the model carries on, and Copilot's runs every call; the person decides.
  * Tool results. Claude Code's Bash `tool_response` is `{stdout, stderr, interrupted, ...}` with
    no exit code (verified), and a non-zero exit comes as `PostToolUseFailure` instead, so a
    success is read as 0 where that status covers the command (`claude_success_code`); Codex's
    command items carry one, and it is used when present.
  * The session log. Claude Code's transcript is read as-is; Codex's rollout is rewritten into
    exec-stream lines first (`trace.codex_rollout_to_exec`).

The GitHub Copilot CLI runs the same Claude-format hook file (PascalCase events, Claude-shaped
snake_case payloads), with differences each verified on 1.0.83 against a local scripted model
endpoint (docs/PLUGIN.md §3):

  * Context goes in a TOP-LEVEL `additionalContext`; `hookSpecificOutput` is ignored.
  * There is no turn identity and no `transcript_path` before Stop; the session log is always
    `<COPILOT_HOME>/session-state/<session_id>/events.jsonl`, which the trace seam already reads.
  * Tool names are Claude's (`Bash`, `Read`); a shell result is `tool_result.
    text_result_for_llm` ending in `<shellId: N completed with exit code X>`, and a failed tool
    fires `PostToolUseFailure` with an `error` string.
  * `continue: false` does not stop a turn (three of three calls ran).
  * `systemMessage` is never shown. What the TUI does show is a stdout line
    `{"type": "progress", "message": ...}` printed BEFORE the hook's final JSON object, which
    still applies (verified on SessionStart, UserPromptSubmit and PostToolUse). So a Copilot
    notice is carried as `PROGRESS` lines that `hook.main` writes ahead of the output.

`detect` picks the adapter from the payload: Codex's `turn_id`, or a transcript under `.codex/`
named `rollout-*`; Copilot's session-state transcript, or no transcript at all inside a Copilot
hook process; Claude Code otherwise. Each plugin hook file except Claude Code's also passes
`--host` explicitly, so detection is the fallback rather than the rule.
"""
import json
import os
import re
import shlex
import time

from .. import trace

_RESPONSE_KEYS = ("stdout", "stderr", "output", "aggregated_output", "formatted_output",
                  "content", "result", "error", "message", "text_result_for_llm")
_EXIT_RE = re.compile(r"(?im)^\s*(?:exit code|process exited with code)[:\s]+(-?\d+)")
# Copilot appends this line to every shell result.
_COPILOT_EXIT_RE = re.compile(r"<shellId: [^>]*?completed with exit code (-?\d+)>")
_PATCH_FILE_RE = re.compile(r"^\*\*\* (?:Update|Add|Delete) File:\s*(.+?)\s*$", re.M)
RESULT_CAP = 20000      # characters of a tool result the guard folds (errors live early)
# Notices a host shows as progress lines ahead of the hook's JSON (Copilot); `hook.main` writes
# them and removes the key, so it never reaches an agent as an output field.
PROGRESS = "_progress"


class FoldLater(Exception):
    """A finished session's log cannot be had now but may be later: it stays unfolded."""


def response_text(resp, cap=RESULT_CAP):
    """Best-effort text of a hook's `tool_response`, whatever shape the tool returned."""
    if resp is None:
        return ""
    if isinstance(resp, str):
        return resp[:cap]
    if isinstance(resp, list):
        return "\n".join(x.get("text", "") if isinstance(x, dict) else str(x)
                         for x in resp)[:cap]
    if isinstance(resp, dict):
        if "structuredPatch" in resp:
            return ""
        parts = []
        for k in _RESPONSE_KEYS:
            v = resp.get(k)
            if isinstance(v, str) and v:
                parts.append(v)
            elif isinstance(v, list):
                parts.append("\n".join(x.get("text", "") for x in v if isinstance(x, dict)))
        return "\n".join(parts)[:cap]
    return str(resp)[:cap]


def merge_outputs(*outputs):
    """Combine hook outputs: contexts and notices concatenate, the last stop decision wins."""
    out = {}
    for o in outputs:
        if not o:
            continue
        for k, v in o.items():
            if k == "systemMessage" and out.get(k):
                out[k] = out[k] + "\n" + v
            elif k == "additionalContext" and out.get(k):
                out[k] = out[k] + "\n\n" + v
            elif k == "additional_context" and out.get(k):
                out[k] = out[k] + "\n\n" + v
            elif k == PROGRESS:
                out[k] = list(out.get(k) or []) + list(v)
            elif k == "hookSpecificOutput" and out.get(k):
                a = out[k].get("additionalContext") or ""
                b = v.get("additionalContext") or ""
                out[k] = dict(out[k], **v)
                if a and b:
                    out[k]["additionalContext"] = a + "\n\n" + b
            else:
                out[k] = v
    return out


class Host:
    name = "?"
    # How a person stops a turn, for the loop guard's notice: in the agent's own UI, and in a
    # headless run (one prompt, so stopping the turn ends the run). Each agent's are verified
    # in its own terminal UI and headless mode (2026-10-21).
    interrupt = "Interrupt the agent to stop it."
    end_run = "Press Ctrl+C to end the run."
    # Whether context returned from UserPromptSubmit reaches the model (verified per host).
    prompt_context = False

    def session_id(self, p):
        return str(p.get("session_id") or "")

    def transcript(self, p):
        return p.get("transcript_path") or ""

    def cwd(self, p, env):
        return p.get("cwd") or env.get("CLAUDE_PROJECT_DIR") or os.getcwd()

    def env_session_id(self, env):
        """The session a `te` command runs inside, from its shell's environment ("" if none is
        named). `TE_SESSION_ID` is set by the Pi extension's `/te`."""
        return str(env.get("TE_SESSION_ID") or "")

    def turn_key(self, p):
        return ""

    def is_subagent(self, p):
        return bool(p.get("agent_id"))

    def context(self, event, text):
        return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}

    def notice(self, text):
        return {"systemMessage": text}

    def stop_hint(self, headless):
        return self.end_run if headless else self.interrupt

    def stopped_normally(self, p):
        return True

    def completed_at_end(self, p):
        """Whether a turn still open at SessionEnd finished normally (its Stop never came)."""
        return False

    # Whether the loop guard's still-stuck notice must also go through the model, because the
    # agent does not put hook messages where the person looks.
    relays_notices = False

    # Whether a person sees a `notice` given at SessionStart in the agent's own view, without the
    # model passing it on. The feedback ask (`feedback`) is made only where they do: it is not
    # worth a word of the model's context.
    start_notice_seen = False

    def start_notice_shown(self, env):
        """Whether a start notice reaches the person on this run (`start_notice_seen`, unless
        the run says otherwise)."""
        return self.start_notice_seen

    # How the feedback ask is made at the end of a turn (`feedback`): "model", the turn is
    # continued once (`continue_turn`) for the model to put the questions to the person, with
    # `question_tool` if it names one; "dialog", the Stop answer carries the questions for the
    # agent's own extension to show; "", not at all -- a start notice points to the command
    # instead, where one is seen (`start_notice_seen`).
    feedback_ask = ""
    question_tool = ""
    question_text = False              # whether `question_tool` takes a free-text answer
    command_note = ""                  # what the model must know on this agent to act on it

    def feedback_mode(self):
        return self.feedback_ask

    def can_ask(self, p):
        """Whether the turn this Stop ends is one to ask at the end of."""
        return self.stopped_normally(p)

    def awaits_reply(self, p):
        """Whether the turn ended on a question to the person, or with work still running
        (`awaits_reply`): no moment to ask them something else."""
        return awaits_reply(p)

    def continue_turn(self, text):
        """The Stop answer that has the model go on with `text` before the turn ends."""
        return {"decision": "block", "reason": text}

    # Whether a resumed conversation still carries the context its first SessionStart added, so
    # the plugin need not add it again (Claude Code 2.1.307 and Codex 0.163.0 replay it).
    keeps_start_context = True

    def relay(self, text):
        """What the model is asked, so that it passes `text` on to the person, word for word.
        The notice is the person's to act on: it does not change the model's task."""
        return ("TokenEconomizer, a plugin the user runs, has a notice for them, and their main "
                "view does not show plugin messages. Put this line, word for word, in your next "
                f"message to the user, and again in your final reply:\n\n{text}\n\nIt is for "
                "the user to act on; it does not change your task.")

    def headless(self, env, transcript=None):
        return False

    def tool_call(self, p):
        """(tool_name, args, result_text, exit_code_or_None) for a PostToolUse payload, or for
        a PostToolUseFailure one: Claude Code reports a call that failed -- a non-zero exit, a
        refused command, a file that is not there -- only there, with an `error` string
        ("Exit code 2\nls: cannot access ...") and no `tool_response` (2.1.299)."""
        args = p.get("tool_input") if isinstance(p.get("tool_input"), dict) else {}
        resp = _failure_response(p) or p.get("tool_response")
        return str(p.get("tool_name") or ""), args, response_text(resp), _exit_code(resp)

    # -- the finished session, in the shapes the mechanisms read --------------------------
    def mechanism_trace(self, transcript_path, workdir):
        """Path of a trace `trace.load_trajectory` reads, for the finished session."""
        return transcript_path if transcript_path and os.path.exists(transcript_path) else None

    def session_usage(self, transcript_path):
        raise NotImplementedError

    def prompt_count(self, transcript_path):
        """How many prompts the finished session ran; None where the log does not say."""
        return None

    def settle(self, transcript_path):
        """Wait, if this host needs to, until the finished session's log is complete."""

    def complete(self, transcript_path, session_id, cwd=None, session=None):
        """The log to fold the finished session from: `transcript_path`, unless this host can
        fetch a whole one where the copy it was sent holds nothing (`cwd`: where the session
        ran; `session`: its state). Raises `FoldLater` if a later fold may yet get it."""
        return transcript_path

    def last_active(self, transcript_path, session):
        """When a session that never said it ended last did anything (`session`: its state)."""
        return os.path.getmtime(transcript_path)

    def session_state(self, env):
        """What a session's state keeps from the environment of its first hook."""
        return {}

    def tool_usage(self, trace_path):
        return trace.tool_usage(trace_path)

    # Whether the agent keeps its sessions' logs where the plugin can read the ones from before
    # it was installed (`history`).
    keeps_history = False

    def history(self, env, extra_dirs=()):
        """The agent's own session logs, for importing a repository's earlier sessions:
        [{"session_id", "folder", "path", "mtime", "size"}]. Nothing, where the agent keeps none
        the plugin reads."""
        return []

    # -- the session-log details the history import reads ---------------------------------
    def log_head(self, path):
        """`{cwd, started, entrypoint?}` for a session log: the header the import filters on."""
        return trace.claude_log_head(path)

    def log_session_id(self, path):
        """The id of the session a log file holds: its name, `<session id>.jsonl`."""
        name = os.path.basename(path)
        return name[:-len(".jsonl")] if name.endswith(".jsonl") else None

    def safe_session_id(self, sid):
        return trace.claude_safe_session_id(sid)

    def prompt_turns(self, path):
        return trace.claude_prompt_turns(path)

    def turn_calls(self, turn_lines):
        return trace.claude_calls(turn_lines)

    def turn_interrupted(self, turn_lines):
        return trace.claude_turn_interrupted(turn_lines)

    def turn_answered(self, turn_lines):
        return trace.claude_turn_answered(turn_lines)

    def folder_matches(self, root, folder):
        """Does a log's folder name this repository's root, when the log's cwd is gone?"""
        return folder in {trace.claude_project_folder(root),
                          trace.claude_project_folder(os.path.realpath(root))}


def _history_rows(dirs, session_id):
    """`Host.history`'s rows for the logs filed as `<dir>/<folder>/<name>.jsonl`; a session filed
    in two of `dirs` is listed once, from the first. `session_id(path)` names a log's session."""
    out, seen, seen_dirs = [], set(), set()
    for d in dirs:
        real = os.path.realpath(d)
        if real in seen_dirs:
            continue
        seen_dirs.add(real)
        for folder, path, mtime, size in trace.claude_history_logs(d):
            sid = session_id(path)
            if sid in seen:
                continue
            seen.add(sid)
            out.append({"session_id": sid, "folder": folder, "path": path, "mtime": mtime,
                        "size": size})
    return out


def _extra_dirs(extra_dirs, name):
    """`history_dirs` as folders of logs: each is one, or holds one called `name`."""
    dirs = [os.path.expanduser(str(d)) for d in extra_dirs or ()]
    return [os.path.join(d, name) if os.path.isdir(os.path.join(d, name)) else d for d in dirs]


def _failure_response(p):
    """A PostToolUseFailure payload's `error` as a response; None for any other payload. A
    shell failure names its exit code ("Exit code 2"); other failures carry none."""
    if p.get("tool_response") is not None or p.get("tool_result") is not None or \
            p.get("error") is None:
        return None
    text = str(p.get("error"))
    m = _EXIT_RE.search(text[:400])
    return dict({"error": text, "result_type": "failure"},
                **({"exit_code": int(m.group(1))} if m else {}))


def _exit_code(resp):
    if isinstance(resp, dict):
        for k in ("exit_code", "exitCode", "returncode", "status_code"):
            v = resp.get(k)
            if isinstance(v, int) and not isinstance(v, bool):
                return v
        meta = resp.get("metadata")
        if isinstance(meta, dict) and isinstance(meta.get("exit_code"), int):
            return meta["exit_code"]
    text = resp if isinstance(resp, str) else next(
        (resp.get(k) for k in ("output", "text_result_for_llm")
         if isinstance(resp, dict) and isinstance(resp.get(k), str)), None)
    if text:
        m = _EXIT_RE.search(text[:400])
        if m:
            return int(m.group(1))
        m = _COPILOT_EXIT_RE.search(text[-400:])
        if m:
            return int(m.group(1))
    return None


def claude_success_code(name, args, resp=None):
    """The status the guard can infer from a successful Claude Code call. Claude Code
    reports a non-zero exit only as a failure (`PostToolUseFailure`, and `is_error` in its log)
    and gives a success no status, so the loop guard read the output's markers instead: a
    passing Playwright run whose exit prints libuv's "Assertion failed", or source read with
    `cat` that mentions an `Error`, counted as failing (#128). 0 when that status covers the work
    the command ran (`loopguard.exit_status_covers`); else None, and the markers decide."""
    from ..loopguard.state import canon_tool
    from ..loopguard.turn import exit_status_covers
    if isinstance(resp, dict) and resp.get("interrupted"):
        return None
    if canon_tool(name) == "bash":  # includes MCP tools configured as shells
        cmd = args.get("command") if isinstance(args, dict) else None
        return 0 if exit_status_covers(cmd) else None
    # A successful MCP call can list sessions whose state is "failed" (#437).
    if (name or "").startswith("mcp__"):
        if isinstance(resp, dict) and (resp.get("isError") or resp.get("is_error")):
            return 1
        return 0
    return None


class ClaudeCode(Host):
    name = "claude"
    interrupt = "Press Esc to interrupt it."       # 2.1.306: the running command is killed too
    # 2.1.306 showed a hook's `systemMessage` only in the detailed transcript (Ctrl+O). 2.1.337
    # shows a SessionStart, UserPromptSubmit or Stop hook's in the main view ("⎿ SessionStart:
    # startup says: ..."), and sends none of it to the model (2026-12-06, on a stub endpoint;
    # 2.1.348 the same with the feedback ask, 2026-12-15); a PostToolUse hook's is not
    # re-checked there, so the still-stuck notice is still relayed.
    # `claude -p` prints none; Claude's own reply is in the main view and in the output.
    relays_notices = True
    start_notice_seen = True
    # A Stop answer's `additionalContext` has Claude go on with it (2.1.329, 2.1.348; the next
    # Stop has `stop_hook_active`), shown as "Stop hook says: ..." where `decision: block`
    # shows its reason under "Stop hook reported a problem". AskUserQuestion shows a picker.
    feedback_ask = "model"
    question_tool = "AskUserQuestion"

    def continue_turn(self, text):
        return self.context("Stop", text)
    prompt_context = True

    def turn_key(self, p):
        return str(p.get("prompt_id") or "")

    def tool_call(self, p):
        name, args, text, code = super().tool_call(p)
        if (code is None and p.get("hook_event_name") != "PostToolUseFailure"
                and _failure_response(p) is None):
            code = claude_success_code(name, args, p.get("tool_response"))
        return name, args, text, code

    def env_session_id(self, env):
        # Claude Code exports its session id to the Bash tool's shell (seen on 2.1.304).
        return str(env.get("TE_SESSION_ID") or env.get("CLAUDE_CODE_SESSION_ID") or "")

    def headless(self, env, transcript=None):
        # Observed in a `claude -p` session's hook environment (2.1.285):
        # CLAUDE_CODE_SESSION_ATTENDED=0 and CLAUDE_CODE_ENTRYPOINT=sdk-cli. The attended flag
        # says what matters directly -- is a person watching -- so it wins when present.
        attended = str(env.get("CLAUDE_CODE_SESSION_ATTENDED", "")).strip()
        if attended in ("0", "1"):
            return attended == "0"
        return str(env.get("CLAUDE_CODE_ENTRYPOINT", "")).startswith("sdk")

    def mechanism_trace(self, transcript_path, workdir):
        """The session's log, followed by each of its subagents' (`<session>/subagents/`): the
        calls a subagent made are only there, and belong to the session that spawned it, as its
        tokens and tools do."""
        main = super().mechanism_trace(transcript_path, workdir)
        subs = trace.claude_subagent_files(main) if main else []
        if not subs:
            return main
        out = os.path.join(workdir, "claude_trace.jsonl")
        with open(out, "wb") as dst:
            for path in [main] + subs:
                try:
                    with open(path, "rb") as src:
                        data = src.read()
                except OSError:
                    continue
                dst.write(data if not data or data.endswith(b"\n") else data + b"\n")
        return out

    def session_usage(self, transcript_path):
        return trace.claude_session_usage(transcript_path)

    def prompt_count(self, transcript_path):
        return trace.claude_prompt_count(transcript_path)

    def tool_usage(self, trace_path):
        return trace.claude_tool_usage(os.path.realpath(trace_path))

    keeps_history = True

    def history(self, env, extra_dirs=()):
        """Every top-level log under `$CLAUDE_CONFIG_DIR/projects` (else `~/.claude/projects`)
        and the `extra_dirs` (each a `projects` folder, or a config folder holding one); a
        session filed in two of them is listed once, from the first."""
        return _history_rows([trace.claude_projects_dir(env),
                              *_extra_dirs(extra_dirs, "projects")], self.log_session_id)


_CODEX_SHELL = {"bash", "shell", "exec_command", "local_shell", "unified_exec",
                "container.exec", "exec"}


class Codex(Host):
    name = "codex"
    # 0.163.0: Esc interrupts the turn, but a command it started keeps running as a "background
    # terminal" until `/stop`. (`codex exec` prints no hook messages, so its notice goes unseen.)
    interrupt = "Press Esc to interrupt it, then /stop to end a command it left running."
    start_notice_seen = True           # the terminal UI shows it ("↳ Hook · ...")
    # 0.178.0: a Stop answer of `decision: block` continues the turn with `reason` (shown to the
    # person too, under "Blocked by hook"; the next Stop has `stop_hook_active`). Its
    # `request_user_input` tool is refused outside Plan mode unless an under-development
    # feature is on, and takes 2-3 options, so the model asks in a message instead.
    feedback_ask = "model"
    command_note = ("The command writes outside the workspace and uses the network: run it "
                    "with `sandbox_permissions` set to \"require_escalated\" and a one-line "
                    "justification, so that the user approves it.")

    def feedback_mode(self):
        return "" if os.name == "nt" else self.feedback_ask    # the command is POSIX sh

    def awaits_reply(self, p):
        # The model may ask in a `commentary` message, which the terminal UI folds away, and end
        # on a `final_answer` that is no question ("I'll wait for the new name ..."; gpt-5.5).
        return super().awaits_reply(p) or any(
            awaits_reply({"last_assistant_message": text})
            for text in _codex_turn_replies(self.transcript(p)))

    def turn_key(self, p):
        return str(p.get("turn_id") or "")

    def tool_call(self, p):
        name, args, text, code = super().tool_call(p)
        low = name.lower()
        if low in _CODEX_SHELL:
            cmd = args.get("command", args.get("cmd", ""))
            if isinstance(cmd, list):
                cmd = shlex.join(str(c) for c in cmd)
            return "bash", {"command": str(cmd or "")}, text, code
        if low == "apply_patch":
            patch = next((v for v in (args.get("input"), args.get("patch"), args.get("command"))
                          if isinstance(v, str)), "")
            paths = _PATCH_FILE_RE.findall(patch)
            return "apply_patch", {"path": paths[0] if paths else "", "paths": paths}, text, code
        return name, args, text, code

    def headless(self, env, transcript=None):
        # The rollout's first record names its front end: `source: "exec"`, originator
        # `codex_exec` under `codex exec`; `codex-tui` in the terminal UI (0.163.0). The hook's
        # payload and environment are the same in both.
        try:
            with open(transcript or "", encoding="utf-8") as fh:
                meta = (json.loads(fh.readline()) or {}).get("payload") or {}
        except (OSError, ValueError, AttributeError):
            return False
        return meta.get("source") == "exec" or str(meta.get("originator", "")) == "codex_exec"

    def mechanism_trace(self, transcript_path, workdir):
        out = os.path.join(workdir, "codex_exec_trace.jsonl")
        n = trace.codex_rollout_to_exec(transcript_path, out)
        return out if n is not None else None

    def session_usage(self, transcript_path):
        return trace.codex_session_usage(transcript_path)

    def prompt_count(self, transcript_path):
        return trace.codex_prompt_count(transcript_path)


class Pi(Host):
    """Pi (earendil-works/pi), through the extension in `plugin/pi/`.

    Pi has no hook protocol of its own -- extensions are TypeScript functions on its event
    bus -- so the extension speaks THIS one on Pi's behalf: it calls the same dispatcher with
    a Claude-shaped payload per event and applies the answer with Pi's own levers (a system
    prompt section, a steering message, a UI notice). What it sends:

      * `prompt_id`, which it numbers itself, for the turn identity Pi does not stamp;
      * `tool_response = {content, isError, exit_code}` -- Pi's bash result carries a real
        exit code in its structured content, which the ended-green proxy uses;
      * Pi's mode in `TE_PI_MODE` on the hook's environment: print / json / rpc are headless.

    omp (can1357/oh-my-pi), a fork, loads the same extension, so its sessions are this host's.
    """
    name = "pi"
    keeps_history = True
    prompt_context = True              # the extension appends it to the session's section
    start_notice_seen = True           # the extension shows it as a notification
    # 1.3.0: Esc aborts the turn and its command; Ctrl+C ends `pi -p`, but a command it started
    # runs on (detached) until it finishes.
    interrupt = "Press Esc to abort it."
    end_run = "Press Ctrl+C to end the run; a command it started runs on until it finishes."

    # 1.10.0: the extension shows the feedback questions with `ctx.ui.select` / `input` after
    # a turn's end, in the terminal UI only, and says so with `feedback_dialog` on its Stop.
    feedback_ask = "dialog"

    def turn_key(self, p):
        return str(p.get("prompt_id") or "")

    def can_ask(self, p):
        return p.get("feedback_dialog") is True

    def headless(self, env, transcript=None):
        return str(env.get("TE_PI_MODE", "")).strip() in ("print", "json", "rpc")

    def mechanism_trace(self, transcript_path, workdir):
        out = os.path.join(workdir, "pi_trace.jsonl")
        n = trace.pi_session_to_claude(transcript_path, out)
        return out if n is not None else None

    def prompt_count(self, transcript_path):
        return trace.pi_prompt_count(transcript_path)

    def session_usage(self, transcript_path):
        return trace.pi_session_usage(transcript_path)

    # -- the history import --------------------------------------------------------------
    def history(self, env, extra_dirs=()):
        """Every top-level log under `$PI_CODING_AGENT_DIR/sessions` (else
        `~/.pi/agent/sessions`), omp's `~/.omp/agent/sessions` and the `extra_dirs` (each a
        `sessions` folder, or an agent folder holding one). omp keeps a sub-agent's log in a
        folder named after its parent's, one level down, so none is listed."""
        home = env.get("HOME" if os.name != "nt" else "USERPROFILE") or os.path.expanduser("~")
        pi = env.get("PI_CODING_AGENT_DIR")
        return _history_rows([
            os.path.join(os.path.expanduser(pi) if pi else os.path.join(home, ".pi", "agent"),
                         "sessions"),
            os.path.join(home, ".omp", "agent", "sessions"),
            *_extra_dirs(extra_dirs, "sessions")], self.log_session_id)

    def log_head(self, path):
        return trace.pi_log_head(path)

    def log_session_id(self, path):
        return trace.pi_log_session_id(path)

    def prompt_turns(self, path):
        return trace.pi_prompt_turns(path)

    def folder_matches(self, root, folder):
        # Pi leaves a log where it was written when the directory moves, so a folder never says
        # more than the directory its log records.
        return False


class OpenCode(Host):
    """opencode (anomalyco/opencode), through the plugin in `plugin/opencode/`.

    opencode has no hook protocol of its own -- plugins are TypeScript functions on its hook and
    event bus (1.x: hook functions; 2.x: `setup` and domain hooks) -- so the plugin speaks THIS
    one on opencode's behalf, as the Pi extension does: it
    calls the same dispatcher with a Claude-shaped payload per event and applies the answer with
    opencode's own levers (a system-prompt entry, a message into the session, a toast). What it
    sends:

      * `prompt_id`, which it numbers itself, for the turn identity opencode does not stamp;
      * `transcript_path`, the session's export as JSON, written at the end of every turn (from
        `opencode export` on 1.x; recorded by the plugin from its events on 2.x), since
        opencode's own database is not a format to read. Where that copy holds no prompt, the
        fold asks opencode for its export instead (`complete`);
      * `tool_response = {content, isError, exit_code}`, with `exit_code` from the bash tool's
        `metadata.exit` when it reports one;
      * opencode's mode in `TE_OPENCODE_MODE`: `run` (headless, `opencode run`) or `tui`.
    """
    name = "opencode"
    prompt_context = True              # the plugin appends it to the system prompt
    start_notice_seen = True           # the plugin shows it as a toast
    interrupt = "Press Esc to interrupt it."
    end_run = "Press Ctrl+C to end the run."

    def turn_key(self, p):
        return str(p.get("prompt_id") or "")

    def headless(self, env, transcript=None):
        return str(env.get("TE_OPENCODE_MODE", "")).strip() == "run"

    def start_notice_shown(self, env):
        # 2.x's entry writes notices to its service's stderr, which the TUI does not show (2.5.1).
        return self.start_notice_seen and env.get("TE_OPENCODE_NOTICES") != "stderr"

    def mechanism_trace(self, transcript_path, workdir):
        out = os.path.join(workdir, "opencode_trace.jsonl")
        n = trace.opencode_session_to_claude(transcript_path, out)
        return out if n is not None else None

    def prompt_count(self, transcript_path):
        return trace.opencode_prompt_count(transcript_path)

    def session_usage(self, transcript_path):
        return trace.opencode_session_usage(transcript_path)

    # opencode has the session a second or so after it ends (2.2.5), so it is asked again.
    EXPORT_TRIES = 3
    EXPORT_WAIT_S = 2.0

    def complete(self, transcript_path, session_id, cwd=None, session=None):
        """The plugin's copy of the session, or, where it holds no prompt, opencode's own export
        written in its place. On 2.2.5 the copy the 2.x plugin records from events came out
        empty (#118); the fold runs after the session, when `opencode session export` (`opencode
        export` on 1.x) has all of it. opencode finds a session within the project it is run
        in, so the export runs where the session did (`cwd`). The copy stays as it was if
        opencode has nothing."""
        import subprocess
        from .paths import state_root
        from .sidecall import program
        if (trace.opencode_prompt_count(transcript_path or "")
                or not re.fullmatch(r"[\w-]+", session_id or "")):
            return transcript_path
        path = transcript_path or os.path.join(state_root(), "opencode-sessions",
                                               f"{session_id}.json")
        env = dict(os.environ, TE_SIDECALL="1")
        cwd = cwd if cwd and os.path.isdir(cwd) else None
        tmp = f"{path}.{os.getpid()}.tmp"
        for attempt in range(self.EXPORT_TRIES):
            if attempt:
                time.sleep(self.EXPORT_WAIT_S)
            for args in (["session", "export"], ["export"]):
                try:
                    out = subprocess.run([*program("opencode"), *args, session_id],
                                         capture_output=True, encoding="utf-8", errors="replace",
                                         timeout=60, env=env, cwd=cwd, stdin=subprocess.DEVNULL)
                except (OSError, subprocess.SubprocessError):
                    return transcript_path
                if out.returncode == 0 and (out.stdout or "").lstrip().startswith("{"):
                    break
            else:
                continue
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(tmp, "w", encoding="utf-8") as fh:
                    fh.write(out.stdout)
                if trace.opencode_prompt_count(tmp):
                    os.replace(tmp, path)
                    return path
            except OSError:
                return transcript_path
            finally:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
        return transcript_path


class Cursor(Host):
    """Cursor Agent hooks, translated to the shared live-controller contract.

    Cursor's JSONL transcript records prompts and tool requests, but not tool results or token
    usage. The adapter therefore keeps only the hook events TokenEconomizer needs in its private
    state directory and reconstructs a Claude-shaped trace from those events. Session economics
    remain unpriced until Cursor exposes per-session usage in a supported interface.
    """
    name = "cursor"
    prompt_context = False
    relays_notices = True
    interrupt = "Press Esc to stop the Cursor agent."
    end_run = "Press Ctrl+C to end the Cursor Agent CLI run."

    _EVENTS = {
        "sessionStart": "SessionStart",
        "beforeSubmitPrompt": "UserPromptSubmit",
        "postToolUse": "PostToolUse",
        "postToolUseFailure": "PostToolUseFailure",
        "stop": "Stop",
        "sessionEnd": "SessionEnd",
    }

    def session_id(self, p):
        return str(p.get("session_id") or p.get("conversation_id") or "")

    def cwd(self, p, env):
        roots = p.get("workspace_roots")
        root = roots[0] if isinstance(roots, list) and roots else ""
        return p.get("cwd") or env.get("CURSOR_PROJECT_DIR") or root or os.getcwd()

    def turn_key(self, p):
        return str(p.get("generation_id") or p.get("prompt_id") or "")

    def context(self, event, text):
        return {"additional_context": text}

    def notice(self, text):
        return {"additional_context": self.relay(text)}

    def transcript(self, p):
        if p.get("transcript_path"):
            return p["transcript_path"]
        sid = self.session_id(p)
        if not sid:
            return ""
        from .paths import state_root
        safe_id = os.path.basename(sid)
        return os.path.join(state_root(), "cursor-sessions", safe_id + ".jsonl")

    def prepare(self, payload, env):
        p = dict(payload or {})
        p["session_id"] = p.get("conversation_id") or p.get("session_id") or ""
        p["cwd"] = (p.get("cwd") or env.get("CURSOR_PROJECT_DIR") or
                    ((p.get("workspace_roots") or [""])[0]) or os.getcwd())
        p["hook_event_name"] = self._EVENTS.get(p.get("hook_event_name"), "")
        if p.get("session_id"):
            from .paths import state_root
            # Cursor's own transcript (null until the second tool call of a run); the spool
            # below stays the adapter's transcript, and carries this path for the prompt count.
            agent = p.get("transcript_path")
            if isinstance(agent, str) and agent.endswith(".jsonl"):
                p["agent_transcript"] = agent
            p["transcript_path"] = os.path.join(
                state_root(env), "cursor-sessions", os.path.basename(p["session_id"]) + ".jsonl")
        if p["hook_event_name"] == "SessionStart":
            p["source"] = "startup"
        if p["hook_event_name"] == "UserPromptSubmit":
            p["prompt_id"] = p.get("generation_id") or ""
        if p["hook_event_name"] in ("PostToolUse", "PostToolUseFailure"):
            p["tool_use_id"] = p.get("tool_use_id") or p.get("generation_id") or ""
            if p["hook_event_name"] == "PostToolUse":
                raw = p.get("tool_output")
                try:
                    output = json.loads(raw) if isinstance(raw, str) else raw
                except ValueError:
                    output = raw
                if isinstance(output, dict):
                    p["tool_response"] = {
                        "content": "\n".join(str(output[k]) for k in ("stdout", "stderr", "output")
                                             if output.get(k) is not None),
                        "exit_code": _exit_code(output),
                        "isError": bool(output.get("isError") or output.get("is_error")),
                    }
                else:
                    p["tool_response"] = {"content": str(output or "")}
            else:
                p["error"] = p.get("error_message") or p.get("error") or "tool failed"
                if p.get("failure_type") == "permission_denied":
                    p["error"] = "Permission denied: " + str(p["error"])
        return p

    def record_event(self, payload):
        event = payload.get("hook_event_name")
        if event not in ("UserPromptSubmit", "PostToolUse", "PostToolUseFailure", "SessionEnd"):
            return
        path = self.transcript(payload)
        # SessionEnd only adds the transcript path to a spool that exists: a session with no
        # recorded events has nothing to fold, and the controller treats it as such.
        if not path or (event == "SessionEnd" and not os.path.exists(path)):
            return
        # The adapter reads these fields only. Cursor also sends user_email and the raw
        # tool_output; neither is stored. Tool text is capped where the guard folds it.
        row = {}
        for key in ("hook_event_name", "prompt", "cwd", "tool_use_id", "generation_id",
                    "tool_name", "tool_input", "error", "agent_transcript"):
            value = payload.get(key)
            if value not in (None, ""):
                row[key] = value
        # A file write's input holds the whole file, which no mechanism reads.
        if isinstance(row.get("tool_input"), dict):
            row["tool_input"] = {k: v[:RESULT_CAP] if isinstance(v, str) else v
                                 for k, v in row["tool_input"].items()}
        if isinstance(row.get("error"), str):
            row["error"] = row["error"][:RESULT_CAP]
        response = payload.get("tool_response")
        if isinstance(response, dict):
            response = dict(response)
            content = response.get("content")
            if isinstance(content, str):
                response["content"] = content[:RESULT_CAP]
            row["tool_response"] = response
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

    def mechanism_trace(self, transcript_path, workdir):
        out = os.path.join(workdir, "cursor_trace.jsonl")
        n = trace.cursor_events_to_claude(transcript_path, out)
        return out if n is not None else None

    def prompt_count(self, transcript_path):
        return trace.cursor_prompt_count(transcript_path)

    def session_usage(self, transcript_path):
        return {}

    def settle(self, transcript_path):
        # The fold has already read this private spool. It is not the agent's transcript.
        if not transcript_path:
            return
        if os.path.basename(os.path.dirname(os.path.realpath(transcript_path))) != "cursor-sessions":
            return
        try:
            os.remove(transcript_path)
        except OSError:
            pass

    def tool_call(self, p):
        name, args, text, code = super().tool_call(p)
        if name.lower() == "shell":
            return "Bash", args, text, code
        return name, args, text, code

    def stopped_normally(self, p):
        return (p or {}).get("status") == "completed"

    def completed_at_end(self, p):
        # Headless `-p` runs deliver no `stop`, so a run that ends "completed" closes its open
        # turn here. (`final_status` and `reason` verified on cursor-agent 2026.11.05.)
        p = p or {}
        return (p.get("final_status") or p.get("reason")) == "completed"


class Hermes(Host):
    """Hermes Agent (NousResearch/hermes-agent), through the plugin in `plugin/hermes/`.

    Hermes has no hook protocol of this shape -- its plugins are Python functions in the gateway
    process that runs every session -- so the plugin speaks THIS one on Hermes's behalf, as the
    opencode plugin does. What it sends:

      * `prompt_id`, Hermes's own `turn_id`;
      * `cwd`, the directory the session's row records, never the gateway's;
      * `transcript_path`, where the fold writes the session's rows as JSON (`trace/hermes.py`);
      * `tool_response = {content, status, error}`: the tool's result string as Hermes holds it,
        which is read here for the tool's exit code;
      * the session's origin in `TE_HERMES_MODE`: `oneshot` (`hermes -z`, `chat --oneshot`) or `cli`.
    """
    name = "hermes"
    prompt_context = True              # the plugin returns it from `pre_llm_call`
    # A hook has no verified way to reach the person's view, so the model passes the notice on.
    relays_notices = True
    # Hermes's docs (0.22.5): Ctrl+C on an empty prompt interrupts the agent, twice exits.
    interrupt = "Press Ctrl+C to interrupt it."
    end_run = "Press Ctrl+C to end the run."
    # A session a fold cannot read is retried at each start in its repository for this long, then
    # folded as unreadable, so one whose row was deleted is not retried for ever.
    FOLD_RETRY_S = 7 * 86400

    def turn_key(self, p):
        return str(p.get("prompt_id") or "")

    def headless(self, env, transcript=None):
        return str(env.get("TE_HERMES_MODE", "")).strip() == "oneshot"

    def tool_call(self, p):
        name, args = trace.hermes_tool(str(p.get("tool_name") or ""), p.get("tool_input"))
        resp = p.get("tool_response")
        resp = resp if isinstance(resp, dict) else {"content": resp}
        text, code, _ = trace.hermes_result(resp.get("content"))
        return name, args, response_text(text), code

    def complete(self, transcript_path, session_id, cwd=None, session=None):
        """The session as `state.db` holds it now, so one that ended in mid-turn, with no turn's
        end to copy it at, is folded too. The copy stays as it was if the row cannot be read;
        with no copy either the fold waits, up to `FOLD_RETRY_S`: the database may be busy, or
        this process, a `te fold` in a shell, in another Hermes profile than the session's."""
        from .paths import state_root
        from .sidecall import hermes_home
        if not re.fullmatch(r"[\w-]+", session_id or ""):
            return transcript_path
        session = session or {}
        path = transcript_path or os.path.join(state_root(), "hermes-sessions",
                                               f"{session_id}.json")
        db = os.path.join(session.get("hermes_home") or hermes_home(), "state.db")
        if trace.hermes_export(db, session_id, path) or os.path.exists(path):
            return path
        if time.time() - self.last_active(path, session) < self.FOLD_RETRY_S:
            raise FoldLater(session_id)
        return transcript_path

    def last_active(self, transcript_path, session):
        """A running session has no log of its own to date, but every hook saves its state."""
        return float(session.get("updated") or session.get("started") or 0)

    def session_state(self, env):
        from .sidecall import hermes_home
        return {"hermes_home": hermes_home(env)}

    def mechanism_trace(self, transcript_path, workdir):
        out = os.path.join(workdir, "hermes_trace.jsonl")
        n = trace.hermes_session_to_claude(transcript_path, out)
        return out if n is not None else None

    def prompt_count(self, transcript_path):
        return trace.hermes_prompt_count(transcript_path)

    def session_usage(self, transcript_path):
        return trace.hermes_session_usage(transcript_path)


class Antigravity(Host):
    """Antigravity CLI (`agy`), through the plugin's `hooks.json` (verified on 1.5.1).

    agy's hook contract differs from the shared one, so this adapter translates both ways:

      * Payloads are camelCase and name no event; the hook file's command names it (`--event`).
        `SessionStart`, `PreInvocation` (before every model call) and `Stop` are the events used.
        A `PreToolUse` hook is never registered: one that prints `{}` makes agy deny the tool.
        `PostToolUse` is not needed -- its payload holds no tool result, and the transcript, which
        has every result of the previous model call by the next `PreInvocation`, does.
      * There is no prompt event either. `PreInvocation` with `invocationNum` 0 (a number protojson
        leaves out of the payload) is the first model call of a prompt, with the prompt in
        `lastUserInput`. `expand` turns one agy call into the controller's events: the results the
        transcript gained since the last call become `PostToolUse` events (those of a turn that
        just ended before the new prompt's `UserPromptSubmit`), and `Stop` closes the turn.
      * Output is `injectSteps`: a persistent `systemMessage` step at `SessionStart`, an
        `ephemeralMessage` (dropped after the turn) at `PreInvocation`. Nothing reaches the
        person from a hook, so a notice goes through the model (`relay`), as on Cursor.
      * There is no `SessionEnd`: a conversation is folded by the next session start in its
        repository once its transcript has been quiet for `fold.STALE_S`.

    The cursor into the transcript, the turn counter and nothing else are kept per conversation
    in `<state root>/antigravity-sessions/`. Tool pruning is not supported, and subagents' calls
    are not in the transcript, so they are not seen.
    """
    name = "antigravity"
    # The only prompt-time channel is the ephemeral message, which agy drops after the turn: the
    # repository map goes in at SessionStart, where it persists.
    prompt_context = False
    relays_notices = True
    interrupt = "Press Esc to cancel the turn."
    end_run = "Press Ctrl+C to end the run."
    STATE_DIR = "antigravity-sessions"
    STATE_KEEP_S = 30 * 86400

    def session_id(self, p):
        return str(p.get("session_id") or p.get("conversationId") or "")

    def transcript(self, p):
        return p.get("transcript_path") or p.get("transcriptPath") or ""

    def cwd(self, p, env):
        roots = p.get("workspacePaths")
        root = roots[0] if isinstance(roots, list) and roots else ""
        return p.get("cwd") or root or os.getcwd()

    def turn_key(self, p):
        return str(p.get("prompt_id") or "")

    def context(self, event, text):
        return {"additionalContext": text}

    def notice(self, text):
        return {"additionalContext": self.relay(text)}

    def stopped_normally(self, p):
        return (p or {}).get("terminationReason") == "NO_TOOL_CALL"

    def tool_call(self, p):
        name, args, text, code = super().tool_call(p)
        resp = p.get("tool_response")
        if code is None and isinstance(resp, dict) and resp.get("isError"):
            code = 1                # a step agy marks as failed, whatever it printed
        return name, args, text, code

    # -- one agy hook call -> the controller's events -------------------------------------
    def _state_path(self, env, cid):
        from .paths import state_root
        return os.path.join(state_root(env), self.STATE_DIR, cid + ".json")

    def _load(self, env, cid):
        try:
            with open(self._state_path(env, cid), encoding="utf-8") as fh:
                st = json.load(fh)
        except (OSError, ValueError):
            return None
        return st if isinstance(st, dict) else None

    def _save(self, env, cid, st):
        path = self._state_path(env, cid)
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(st, fh)
        os.replace(tmp, path)

    def _prune(self, env):
        """Forget cursors of conversations nobody has used for `STATE_KEEP_S`."""
        folder = os.path.dirname(self._state_path(env, "x"))
        try:
            for name in os.listdir(folder):
                path = os.path.join(folder, name)
                if time.time() - os.path.getmtime(path) > self.STATE_KEEP_S:
                    os.remove(path)
        except OSError:
            pass

    def expand(self, payload, env):
        """The controller events one agy hook call stands for, in order; see the class."""
        event = payload.get("hook_event_name")
        cid = trace.claude_safe_session_id(self.session_id(payload))
        if event not in ("SessionStart", "PreInvocation", "Stop") or not cid:
            return []
        base = {"session_id": cid, "cwd": self.cwd(payload, env),
                "transcript_path": self.transcript(payload)}
        if event == "SessionStart":
            self._prune(env)
            if self._load(env, cid) is None:
                self._save(env, cid, self._fresh(base["transcript_path"]))
            return [dict(base, hook_event_name="SessionStart", source="startup")]
        # The first call of a prompt carries no `invocationNum` (protojson drops a zero).
        first = event == "PreInvocation" and not payload.get("invocationNum")
        st = self._load(env, cid)
        path = base["transcript_path"]
        out, items = [], []
        if st is None:
            st = self._fresh(path)
        else:
            items, st["offset"], st["last_step_index"] = trace.antigravity_read(
                path, int(st.get("offset") or 0), int(st.get("last_step_index", -1)),
                final=first or event == "Stop")
        key = f"{cid}:{st['turn_seq']}"
        for item in (i for i in items if i["kind"] == "tool"):
            out.append(dict(base, hook_event_name="PostToolUse", prompt_id=key,
                            tool_name=item["name"], tool_input=item["args"],
                            tool_response={"content": item["content"][:RESULT_CAP],
                                           "exit_code": item["exit_code"],
                                           "isError": item["is_error"]}))
        if first:
            st["turn_seq"] = int(st.get("turn_seq") or 0) + 1
            out.append(dict(base, hook_event_name="UserPromptSubmit",
                            prompt=str(payload.get("lastUserInput") or ""),
                            prompt_id=f"{cid}:{st['turn_seq']}"))
        elif event == "Stop":
            out.append(dict(base, hook_event_name="Stop",
                            terminationReason=payload.get("terminationReason")))
        self._save(env, cid, st)
        return out

    @staticmethod
    def _fresh(path):
        """The state of a conversation first seen now. Reading starts at the transcript's current
        end, so a resumed conversation's earlier steps are not replayed as if they just happened."""
        try:
            size = os.path.getsize(path)
        except (OSError, TypeError):
            size = 0
        return {"offset": size, "last_step_index": -1, "turn_seq": 0}

    def render(self, payload, out, ctx=None):
        """agy's answer to this hook call, from the controller's merged output."""
        event = payload.get("hook_event_name")
        hso = out.get("hookSpecificOutput")
        parts = [hso.get("additionalContext") if isinstance(hso, dict) else None,
                 out.get("additionalContext"), out.get("systemMessage")]
        text = "\n\n".join(t for t in parts if t)
        if not text or event == "Stop":
            return {}
        if event == "SessionStart":
            return {"injectSteps": [{"systemMessage": {"systemMessage": text}}]}
        return {"injectSteps": [{"ephemeralMessage": text}]}

    # -- the finished session, in the shapes the mechanisms read --------------------------
    def mechanism_trace(self, transcript_path, workdir):
        out = os.path.join(workdir, "antigravity_trace.jsonl")
        n = trace.antigravity_session_to_claude(transcript_path, out)
        return out if n is not None else None

    def prompt_count(self, transcript_path):
        return trace.antigravity_prompt_count(transcript_path)

    def session_usage(self, transcript_path):
        return trace.antigravity_session_usage(transcript_path)


class Grok(Host):
    """The Grok Build CLI (`grok`, xAI), verified on 1.0.70.

    grok runs Claude Code plugins, hooks included, so the Claude hook file reaches it with no
    `--host`; `detect` recognises it by what only grok sends. Every payload carries both
    spellings of each field -- grok's camelCase (`hookEventName` = `post_tool_use`, `sessionId`,
    `toolName`, `toolResult`, `promptId`) and Claude's aliases -- and `prepare` settles on the
    aliases, so the controller sees Claude's shape. What differs:

      * The model hears only a `PostToolUse` / `PostToolUseFailure` hook's
        `hookSpecificOutput.additionalContext`. `SessionStart` reads only a top-level
        `systemMessage`, which the person sees and the model does not, and an allowing
        `UserPromptSubmit` hook's output is discarded. So the start context is set aside at
        SessionStart and added to the session's first tool result (`render`); its reminder is a
        message in the saved conversation, which a resumed session loads again
        (`keeps_start_context`).
      * `promptId` is on `UserPromptSubmit` and `Stop` but not on tool events, so the turn stays
        open from the prompt to the Stop whatever the tool events say.
      * At the end of a session grok fires a second, observe-only `Stop` (reason `shutdown`, no
        `promptId`); only a `Stop` with reason `end_turn` is a turn's end. `StopCancelled`
        (interrupt, declined permission, turn limit) and `StopFailure` (an API error) stand for
        a turn that did not stop normally. The Claude hook file registers neither, so a turn
        like that is closed by the next prompt, as on Claude Code.
      * A shell result's `output` is a list of byte values; `trace.grok_result` reads the text
        grok showed the model (`output_for_prompt`) and the `exit_code`.
      * A hook's `systemMessage` is documented as shown only for `SessionStart`, so a notice
        that must reach the person on a tool event also goes through the model.
    """
    name = "grok"
    prompt_context = False             # an allowing UserPromptSubmit hook's output is discarded
    relays_notices = True
    start_notice_seen = True           # SessionStart's `systemMessage` is the one grok shows
    # 1.0.112: a Stop answer of `decision: block` continues the turn, its reason shown as
    # "Stop blocked by ..., continuing: ..."; the next Stop has `stopHookActive`. Its
    # `ask_user_question` tool shows a picker (`send_feedback`, a different tool, writes to xAI).
    feedback_ask = "model"
    question_tool = "ask_user_question"
    # 1.0.112 hands back a typed answer as `user notes: <text>. You can now continue ...`.
    command_note = ("ask_user_question ends a typed answer with a period of its own: leave that "
                    "period out of the comment.")

    def feedback_mode(self):
        return "" if os.name == "nt" else self.feedback_ask    # the command is POSIX sh
    interrupt = "Press Ctrl+C to cancel the turn (Esc does not cancel it)."
    end_run = "Press Ctrl+C to end the run."
    CONTEXT_CAP = 10000                # grok clips a hook's additionalContext here

    _EVENTS = {"session_start": "SessionStart", "user_prompt_submit": "UserPromptSubmit",
               "post_tool_use": "PostToolUse", "post_tool_use_failure": "PostToolUseFailure",
               "stop": "Stop", "stop_cancelled": "StopCancelled", "stop_failure": "StopFailure",
               "session_end": "SessionEnd", **{e: e for e in (
                   "SessionStart", "UserPromptSubmit", "PostToolUse", "PostToolUseFailure",
                   "Stop", "StopCancelled", "StopFailure", "SessionEnd")}}

    def env_session_id(self, env):
        return str(env.get("TE_SESSION_ID") or env.get("GROK_SESSION_ID") or "")

    def turn_key(self, p):
        return str(p.get("promptId") or p.get("prompt_id") or "")

    def is_subagent(self, p):
        return bool(p.get("subagentType") or p.get("agent_id"))

    def prepare(self, payload, env):
        p = dict(payload or {})
        event = self._EVENTS.get(str(p.get("hookEventName") or p.get("hook_event_name") or ""), "")
        for alias, own in (("session_id", "sessionId"), ("transcript_path", "transcriptPath"),
                           ("tool_name", "toolName"), ("tool_input", "toolInput"),
                           ("tool_response", "toolResult"), ("prompt_id", "promptId"),
                           ("stop_hook_active", "stopHookActive"),
                           ("background_tasks", "backgroundTasks")):
            if p.get(alias) in (None, ""):
                p[alias] = p.get(own)
        if not p.get("session_id"):
            p["session_id"] = env.get("GROK_SESSION_ID") or ""
        if event == "Stop":
            if p.get("reason") != "end_turn" or not p.get("prompt_id"):
                event = ""             # the observe-only Stop at session end
        elif event in ("StopCancelled", "StopFailure"):
            p["reason"] = "api_error" if event == "StopFailure" else str(
                p.get("reason") or "cancelled")
            event = "Stop"
        p["hook_event_name"] = event
        return p

    def stopped_normally(self, p):
        return (p or {}).get("reason") == "end_turn"

    def headless(self, env, transcript=None):
        # `grok -p` hands its hooks what the terminal UI does (1.0.112; its permission mode is
        # no sign of it); only its command line differs, and the hook is its child.
        return any(_PROMPT_FLAG.search(a) for a in _ancestor_args()
                   if os.path.basename(a.split(" ", 1)[0]).startswith("grok"))

    def tool_call(self, p):
        name, args = trace.grok_tool(str(p.get("tool_name") or ""), p.get("tool_input"))
        resp = _failure_response(p) or p.get("tool_response")
        parsed = trace.grok_result(resp)
        if parsed is None:             # a plain-text result, or a failure's error text
            return name, args, response_text(resp), _exit_code(resp)
        return name, args, parsed[0][:RESULT_CAP], parsed[1]

    # -- the start context, set aside at SessionStart and added to the first tool result ------
    def _spool(self, payload, env):
        from .paths import state_root
        return os.path.join(state_root(env), "grok-start",
                            re.sub(r"[^\w.-]", "_", self.session_id(payload)) + ".txt")

    def render(self, payload, out, ctx):
        """`out`, the controller's answer, as grok reads it: SessionStart's context (grok ignores
        it there) is saved, and the session's first PostToolUse / PostToolUseFailure delivers it
        once, ahead of that call's own context, within grok's cap. A failure to save it leaves
        the session without it, as any hook failure does."""
        event = payload.get("hook_event_name")
        if not self.session_id(payload) or event not in (
                "SessionStart", "PostToolUse", "PostToolUseFailure", "SessionEnd"):
            return out
        path = self._spool(payload, ctx.env)
        if event == "SessionStart":
            hso = out.get("hookSpecificOutput")
            text = hso.pop("additionalContext", "") if isinstance(hso, dict) else ""
            if isinstance(hso, dict) and not set(hso) - {"hookEventName"}:
                out.pop("hookSpecificOutput")
            try:
                os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
                if text:
                    with open(path, "w", encoding="utf-8") as fh:
                        fh.write(text)
                    os.chmod(path, 0o600)
                else:
                    os.remove(path)
            except OSError:
                pass
            return out
        if event == "SessionEnd" or self.is_subagent(payload):
            if event == "SessionEnd":
                try:
                    os.remove(path)
                except OSError:
                    pass
            return out
        claimed = f"{path}.{os.getpid()}"      # a rename is atomic: parallel hooks deliver once
        try:
            os.replace(path, claimed)
            with open(claimed, encoding="utf-8") as fh:
                start = fh.read()
            os.remove(claimed)
        except OSError:
            return out
        hso = out.setdefault("hookSpecificOutput", {})
        rest = hso.get("additionalContext") or ""
        if start.strip():
            room = max(0, self.CONTEXT_CAP - len(rest) - (2 if rest else 0))
            hso.update(hookEventName=event,
                       additionalContext=start[:room] + ("\n\n" + rest if rest else ""))
        elif not hso:
            out.pop("hookSpecificOutput")
        return out

    def mechanism_trace(self, transcript_path, workdir):
        out = os.path.join(workdir, "grok_trace.jsonl")
        n = trace.grok_session_to_claude(transcript_path, out) if transcript_path else None
        return out if n is not None else None

    def prompt_count(self, transcript_path):
        return trace.grok_prompt_count(transcript_path)

    def session_usage(self, transcript_path):
        return trace.grok_session_usage(transcript_path)


def copilot_home(env=None):
    env = os.environ if env is None else env
    return env.get("COPILOT_HOME") or os.path.join(os.path.expanduser("~"), ".copilot")


_VSCODE_COPILOT_CHAT_DIR = "/github.copilot-chat/transcripts/"


def _is_vscode_copilot_transcript(transcript_path):
    return _VSCODE_COPILOT_CHAT_DIR in str(transcript_path or "").replace("\\", "/").lower()


class Copilot(Host):
    """The GitHub Copilot CLI, through `plugin/.github/plugin/plugin.json` and its hook file."""
    name = "copilot"
    interrupt = "Press Esc twice to interrupt it."  # 1.0.101: "esc esc interrupt"
    prompt_context = True              # verified: top-level additionalContext
    # 1.0.102 rebuilds a resumed conversation's first message without it, dropping the facts
    # and missing the prompt cache; the same text given again rebuilds it as it was.
    keeps_start_context = False
    FOLD_RETRY_S = 600

    # 1.0.127: a Stop answer of `decision: block` continues the turn with `reason`, shown as a
    # prompt of the person's and passed to UserPromptSubmit as one; `stop_hook_active` is set
    # on the Stop after. Its `ask_user` tool shows a form (choices, free text); in Autopilot it
    # is answered with a guess, and under `-p` it is not offered.
    feedback_ask = "model"
    question_tool = "ask_user"
    question_text = True

    def __init__(self, vscode_chat=False):
        self._vscode_chat = vscode_chat
        # The terminal UI shows a notice's progress line; VS Code's chat gets a `systemMessage`.
        self.start_notice_seen = not vscode_chat

    def feedback_mode(self):
        # VS Code's chat is unverified; on Windows the model's shell is PowerShell.
        return "" if self._vscode_chat or os.name == "nt" else self.feedback_ask

    def can_ask(self, p):
        return self.stopped_normally(p) and _copilot_turn(self.transcript(p))[0] != "autopilot"

    def awaits_reply(self, p):
        # Its Stop carries no last reply (1.0.127): the log has it.
        return super().awaits_reply(p) or awaits_reply(
            {"last_assistant_message": _copilot_turn(self.transcript(p))[1]})

    def transcript(self, p):
        # Only Stop carries `transcript_path`; the log's location is fixed by the session id.
        sid = self.session_id(p)
        return p.get("transcript_path") or (
            os.path.join(copilot_home(), "session-state", sid, "events.jsonl") if sid else "")

    def cwd(self, p, env):
        return p.get("cwd") or env.get("COPILOT_PROJECT_DIR") or os.getcwd()

    def context(self, event, text):
        if self._vscode_chat:
            return super().context(event, text)
        return {"additionalContext": text}

    def notice(self, text):
        if self._vscode_chat:
            return super().notice(text)
        return {PROGRESS: [text]}

    def headless(self, env, transcript=None):
        # `copilot -p` hands its hooks the same payload, environment and session log as the
        # terminal UI (1.0.101); only its command line differs, and the hook is its child. Asked
        # only when a notice is written, so the `ps` calls cost nothing on an ordinary call.
        return any(_PROMPT_FLAG.search(a) for a in _ancestor_args()
                   if "copilot" in a.split(" ", 1)[0])

    def tool_call(self, p):
        args = p.get("tool_input") if isinstance(p.get("tool_input"), dict) else {}
        resp = _failure_response(p) or p.get("tool_result") or p.get("tool_response")
        return str(p.get("tool_name") or ""), args, response_text(resp), _exit_code(resp)

    def complete(self, transcript_path, session_id, cwd=None, session=None):
        # Leave a newly ended session pending if its log is missing. Recording it as folded
        # now would keep a later SessionStart or manual fold from reading the log once it appears.
        ended = (session or {}).get("ended")
        if (ended and transcript_path and time.time() - ended < self.FOLD_RETRY_S
                and not os.path.exists(transcript_path)):
            raise FoldLater(session_id)
        return transcript_path

    def session_usage(self, transcript_path):
        return trace.copilot_session_usage(transcript_path)

    def prompt_count(self, transcript_path):
        from .feedback import INSTRUCTION       # the feedback ask, logged as a prompt
        return trace.copilot_prompt_count(transcript_path, skip=INSTRUCTION)

    def settle(self, transcript_path, wait_s=15.0, fresh_s=60.0):
        # Copilot writes `session.shutdown` -- the event that carries usage -- just AFTER the
        # SessionEnd hook returns (observed order: hook.end, then session.shutdown), so the
        # detached fold can arrive first. Wait for it while the log is still fresh; an old
        # log without one belongs to a killed session and will never get one.
        if _is_vscode_copilot_transcript(transcript_path):
            return
        deadline = time.time() + wait_s
        while time.time() < deadline:
            try:
                if time.time() - os.path.getmtime(transcript_path) > fresh_s:
                    return
                with open(transcript_path, "rb") as fh:
                    fh.seek(max(0, os.path.getsize(transcript_path) - 65536))
                    if b'"session.shutdown"' in fh.read():
                        return
            except OSError:
                return
            time.sleep(0.25)


_PROMPT_FLAG = re.compile(r"\s(?:-p|--prompt)(?:[\s=]|$)")


def awaits_reply(p):
    """Whether a turn ended on a question to the person (its last reply, as the Stop payload
    carries it, ends with "?"), or with work of its own still running in the background: not a
    moment to ask them something else. Claude Code 2.1.348 and Codex send
    `last_assistant_message`; the Pi extension sends it too."""
    p = p or {}
    text = str(p.get("last_assistant_message") or "").rstrip().rstrip("*_`'\")]").rstrip()
    return text.endswith("?") or bool(p.get("background_tasks"))


def _codex_turn_replies(path, tail=262144):
    """The texts of the assistant's messages in a Codex rollout since its last user message
    (0.178.0: `response_item` records of a `message`), latest first."""
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - tail))
            lines = fh.read().decode("utf-8", "replace").splitlines()
    except (OSError, TypeError):
        return []
    out = []
    for line in reversed(lines):
        if '"response_item"' not in line or '"message"' not in line:
            continue
        try:
            item = (json.loads(line) or {}).get("payload") or {}
        except (ValueError, AttributeError):
            continue
        if item.get("type") != "message":
            continue
        if item.get("role") != "assistant":
            break
        out.append(" ".join(str(c.get("text") or "") for c in item.get("content") or []
                            if isinstance(c, dict)))
    return out


def _copilot_turn(path, tail=262144):
    """The mode of the session's latest turn (`interactive`, `autopilot`, ...) as its log
    records it (`assistant.turn_start`, 1.0.127), and the text of its last reply (the last
    `assistant.message` with any): "" for what the log does not say."""
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - tail))
            lines = fh.read().decode("utf-8", "replace").splitlines()
    except (OSError, TypeError):
        return "", ""
    mode = reply = None
    for line in reversed(lines):
        kind = ("mode" if mode is None and '"assistant.turn_start"' in line else
                "reply" if reply is None and '"assistant.message"' in line else "")
        if not kind:
            continue
        try:
            data = (json.loads(line) or {}).get("data") or {}
        except (ValueError, AttributeError):
            continue
        if kind == "mode":
            mode = str(data.get("agentMode") or "")
        elif str(data.get("content") or "").strip():
            reply = str(data["content"])
        if mode is not None and reply is not None:
            break
    return mode or "", reply or ""


def _ancestor_args(limit=4):
    """The command lines of this process's nearest ancestors, nearest first."""
    import subprocess
    out, pid = [], os.getppid()
    if os.name == "nt":
        return out  # no `ps` there; Copilot's `-p` is then not told apart (a notice is kept)
    for _ in range(limit):
        if pid <= 1:
            break
        try:
            line = subprocess.run(["ps", "-o", "ppid=,args=", "-p", str(pid)], capture_output=True,
                                  encoding="utf-8", errors="replace", timeout=2).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            break
        ppid, _, args = line.partition(" ")
        if not args:
            break
        out.append(args.strip())
        pid = int(ppid) if ppid.strip().isdigit() else 0
    return out


_DROID_SHELL = {"execute", "script"}
_DROID_EDIT = {"edit", "multiedit", "str_replace"}
_DROID_CREATE = {"create", "write"}


class Droid(Host):
    """Factory Droid, through `plugin/.factory-plugin/` and its `hooks/hooks.json`.

    Droid runs the Claude-shaped hook contract (`session_id`, `transcript_path`, `cwd`,
    `hook_event_name`) with its own tool names, and documents the same context channels:
    `hookSpecificOutput.additionalContext` from SessionStart, `additionalContext` from
    UserPromptSubmit and PostToolUse. It documents no `systemMessage` and no
    `PostToolUseFailure`: a failed tool is a `tool_result.is_error` block in the session log,
    and a hook message is only visible in Droid's detailed transcript view. Notices therefore
    go through the model (`relays_notices`), never into the person's context as plugin chatter.

    The session log is `~/.factory/sessions/<workspace>/<session-id>.jsonl`; its blocks are
    Claude Code's, so `trace.droid_session_to_claude` unwraps the message records and the
    existing readers take it from there. Usage lives beside it in `<session id>.settings.json`
    (`trace.droid_session_usage`), so a folded session is priced like any other.

    The TUI has no persistent per-tool setting (`droid exec --only-tools` has no interactive
    equivalent; Factory issue #65), so tool pruning is not available here: `denylist.supports`
    says so and the controller writes nothing.
    """
    name = "droid"
    # Droid documents no interrupt key beyond its own UI; this is the generic instruction.
    interrupt = "Interrupt the agent to stop it."
    prompt_context = True              # documented: UserPromptSubmit additionalContext
    relays_notices = True
    keeps_history = True

    def notice(self, text):
        # No `systemMessage` in Droid's contract; stdout of a hook is only in the detailed
        # transcript view. The controller relays an abort through the model when
        # `relays_notices` is set, so this stays empty rather than adding plugin chatter.
        return {}

    def env_session_id(self, env):
        return str(env.get("TE_SESSION_ID") or env.get("FACTORY_SESSION_ID") or "")

    def tool_call(self, p):
        name, args, text, code = super().tool_call(p)
        low = name.lower()
        if low in _DROID_SHELL:
            cmd = args.get("command", args.get("script", ""))
            return "bash", {"command": str(cmd or "")}, text, code
        if low in _DROID_CREATE or low in _DROID_EDIT:
            path = args.get("file_path") or args.get("path") or ""
            return ("create" if low in _DROID_CREATE else "edit"), dict(args, path=path), text, code
        if low in ("applypatch", "apply_patch"):
            patch = next((v for v in (args.get("input"), args.get("patch"), args.get("command"))
                          if isinstance(v, str)), "")
            paths = _PATCH_FILE_RE.findall(patch)
            return "edit", {"path": paths[0] if paths else "", "paths": paths}, text, code
        return name, args, text, code

    def headless(self, env, transcript=None):
        # Droid does not publish a mode marker on the hook's environment; a TUI session is the
        # default, and the wrong guess only changes the wording of an abort notice.
        return False

    def mechanism_trace(self, transcript_path, workdir):
        out = os.path.join(workdir, "droid_trace.jsonl")
        n = trace.droid_session_to_claude(transcript_path, out)
        return out if n is not None else None

    def session_usage(self, transcript_path):
        return trace.droid_session_usage(transcript_path)

    def prompt_count(self, transcript_path):
        return trace.droid_prompt_count(transcript_path)

    # -- the history import --------------------------------------------------------------
    def history(self, env, extra_dirs=()):
        """Every top-level session under `$DROID_SESSIONS_DIR` (else `~/.factory/sessions`),
        newest last. Subagent sessions are left out: they carry `callingSessionId` and are part
        of the session that launched them."""
        rows = []
        for row in trace.droid_sessions(None, env):
            if row.get("parent"):
                continue
            rows.append({"session_id": row["id"], "folder": row.get("folder"),
                         "path": row["path"], "mtime": row["mtime"], "size": row["size"]})
        return rows

    def log_head(self, path):
        return trace.droid_log_head(path)

    def safe_session_id(self, sid):
        return trace.droid_safe_session_id(sid)

    def prompt_turns(self, path):
        return trace.droid_prompt_turns(path)

    def folder_matches(self, root, folder):
        # Droid files a session under its workspace path with every separator written as `-`:
        # `/Users/me/repo` becomes `-Users-me-repo`. Only asked when the recorded cwd is gone.
        return folder == os.path.abspath(root).replace("\\", "-").replace("/", "-")


class Dsh(Host):
    """DeepSeek Harness (deepseek-ai/dsh), through the plugin in `plugin/dsh/`.

    dsh's plugins are Cordis modules on its event bus. Its Claude Code hook bridge
    (`@deepseek-ai/dsh-hooks-claude-code`) sends no `SessionEnd` and no `prompt_id`, passes at
    most dsh's compressed log as `transcript_path`, and does not show a hook's `systemMessage`,
    so the plugin speaks THIS protocol on dsh's behalf, as the Pi extension does: it calls the same
    dispatcher with a Claude-shaped payload per event and applies the answer with dsh's own
    levers (a per-agent system-prompt section, the model-facing content of a tool result).
    What it sends:

      * `prompt_id`, which it numbers itself, for the turn identity dsh does not stamp;
      * `transcript_path`, the session's JSONL export (`trace.dsh_session_to_claude`), which
        the plugin appends to as dsh commits each event, since dsh's own log is
        Zstandard-compressed;
      * dsh's tool names (`bash`, or `pwsh` on Windows, `read`, `edit`, ...) with their own
        arguments, and `tool_response = {content, isError, exit_code}`, `exit_code` from the
        shell result;
      * dsh's mode in `TE_DSH_MODE`: `headless` (`dsh --profile headless`) or `interactive`;
      * with `Stop`, `reason`: the `reason.kind` of the turn's `turn/end` event (`completed`,
        `aborted`, `error`, `max-tokens`, ...).

    The person works in dsh's web or terminal UI, which does not show a plugin's messages, so
    notices go through the model (`relays_notices`). A resumed session is a new agent whose
    section is registered again; the same text rebuilds it as it was (`keeps_start_context`).
    """
    name = "dsh"
    # 0.2.2-rc.5, verified live: the web UI's stop button ("Stop generating", in place of Send)
    # ends the turn and aborts its running command; Ctrl+C ends a headless run (exit 130).
    interrupt = "Click the stop button in the message box to stop it."
    end_run = "Press Ctrl+C to end the run."
    prompt_context = True              # the plugin adds it to that step as a user message
    relays_notices = True
    keeps_start_context = False

    def turn_key(self, p):
        return str(p.get("prompt_id") or "")

    def stopped_normally(self, p):
        # A turn stopped with the stop button ends `aborted`; only `completed` is a normal end.
        return (p or {}).get("reason") == "completed"

    def tool_call(self, p):
        name, args, text, code = super().tool_call(p)
        if name == "pwsh":                 # the shell tool on Windows, `command` as bash's
            return "bash", args, text, code
        if name in ("write", "edit", "read"):
            path = args.get("file_path") or args.get("path") or ""
            return ("create" if name == "write" else name), dict(args, path=path), text, code
        if name == "apply_patch":
            patch = args.get("input") if isinstance(args.get("input"), str) else ""
            paths = _PATCH_FILE_RE.findall(patch)
            return "edit", {"path": paths[0] if paths else "", "paths": paths}, text, code
        return name, args, text, code

    def headless(self, env, transcript=None):
        return str(env.get("TE_DSH_MODE", "")).strip() == "headless"

    def mechanism_trace(self, transcript_path, workdir):
        out = os.path.join(workdir, "dsh_trace.jsonl")
        n = trace.dsh_session_to_claude(transcript_path, out)
        return out if n is not None else None

    def prompt_count(self, transcript_path):
        return trace.dsh_prompt_count(transcript_path)

    def session_usage(self, transcript_path):
        return trace.dsh_session_usage(transcript_path)


HOSTS = {"claude": ClaudeCode, "codex": Codex, "copilot": Copilot, "droid": Droid,
         "dsh": Dsh, "opencode": OpenCode, "pi": Pi, "cursor": Cursor, "hermes": Hermes,
         "grok": Grok, "antigravity": Antigravity}


def command_name(host, name):
    """How a person runs the plugin's command `name` on `host`."""
    if host in ("claude", "copilot"):    # Copilot's TUI runs plugin commands too
        return f"/tokeneconomizer:{name}"
    if host == "pi":
        return f"/te {name}"             # registered by the Pi extension
    if host == "codex":
        return f"$tokeneconomizer:{name}"    # the plugin's Codex skills
    # No command inside the agent: the launcher the first session wrote, from a terminal.
    return f"~/.tokeneconomizer/bin/te --host {host} {name}"


def default_host(env=None, recent=None):
    """The host a `te` command run without `--host` is about: `TE_HOST`, else the agent whose
    shell it runs in (Claude Code marks its shell `CLAUDECODE=1`, Copilot `COPILOT_CLI=1`, omp
    both `CLAUDECODE=1` and its own `OMPCODE=1`), else -- a plain terminal -- `recent`, the agent
    that last worked in this repository (see `cli`), else Claude Code."""
    env = os.environ if env is None else env
    if env.get("TE_HOST") in HOSTS:
        return env["TE_HOST"]
    if env.get("OMPCODE") == "1":
        return "pi"                     # omp loads the Pi extension
    if env.get("CLAUDECODE") == "1":
        return "claude"
    if env.get("COPILOT_CLI") == "1":
        return "copilot"
    if env.get("CURSOR_AGENT") or env.get("CURSOR_PROJECT_DIR"):
        return "cursor"
    if env.get("GROK_SESSION_ID"):
        return "grok"
    # Droid marks its shell with the session it runs; checked last, so an agent started from
    # inside Droid is read as its own host.
    if env.get("FACTORY_SESSION_ID") or env.get("DROID_PLUGIN_ROOT"):
        return "droid"
    return recent if recent in HOSTS else "claude"


def detect(payload, env=None, hint=None):
    """The adapter for this hook call: an explicit `hint`, else inferred from the payload."""
    if hint in HOSTS:
        return HOSTS[hint]()
    if (payload or {}).get("conversationId") and "/antigravity" in str(
            payload.get("transcriptPath") or "").replace("\\", "/"):
        return Antigravity()
    tp = str((payload or {}).get("transcript_path") or "")
    sp = tp.replace("\\", "/")              # a Windows path, with either separator
    # grok runs Claude Code's plugin hooks, with no `--host`, so it is told from Claude Code
    # first: it alone sends `hookEventName` and keeps its sessions under `~/.grok/sessions`. Its
    # environment names it too, but hooks inherit the parent's environment (a Claude Code
    # started from a grok shell), so the environment decides only where no transcript says.
    if ("hookEventName" in (payload or {}) or "/.grok/sessions/" in sp
            or (not tp and any((env or {}).get(k) for k in ("GROK_HOOK_EVENT", "GROK_SESSION_ID")))):
        return Grok()
    if "turn_id" in (payload or {}):
        return Codex()
    if sp.rsplit("/", 1)[-1].startswith("rollout-") or "/.codex/" in sp:
        return Codex()
    if "/session-state/" in sp and tp.endswith("events.jsonl"):
        return Copilot()
    if _is_vscode_copilot_transcript(tp):
        return Copilot(vscode_chat=True)
    # Droid's sessions live under `.factory/sessions/<workspace>/<id>.jsonl`; its plugin hooks
    # also mark the environment. The transcript test comes first, so a Droid session started
    # from inside another agent is still Droid's.
    if "/.factory/sessions/" in sp or (not tp and (env or {}).get("DROID_PLUGIN_ROOT")):
        return Droid()
    # Claude Code always sends a transcript path; Copilot sends none before Stop, and marks its
    # hook processes. (Hooks inherit the parent's environment, so the marker alone would also
    # tag a Claude Code session started from inside Copilot -- hence the transcript test first.)
    if not tp and (env or {}).get("COPILOT_PLUGIN_ROOT"):
        return Copilot()
    return ClaudeCode()
