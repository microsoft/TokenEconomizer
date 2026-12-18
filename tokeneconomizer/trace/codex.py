"""Codex: the `exec --json` stream, and the rollout file an interactive session leaves.

`codex exec --json` emits one `item.completed` record per command or file change; those become
`shell` and `apply_patch` calls. The rollout (`~/.codex/sessions/.../rollout-*.jsonl`) wraps the
same item fields in `event_msg/item_completed` records with PascalCase item types, an argv list
for the command and a path-keyed map for changes; `codex_rollout_to_exec` rewrites it into exec
lines, after which every reader handles it as a harness stream. Usage comes from the rollout's
`token_count` events, converted as `te_harness.codex.row_usage` converts the exec stream's,
because Codex's `input_tokens` is the GRAND input total including both cache fields.

A compressed rollout (`.jsonl.zst`) cannot be read with the standard library; it is reported as
unreadable rather than half-read.
"""
import json
import ntpath
import os
import re
import shlex

from .jsonl import lines as _lines
from .jsonl import records as _records

_SHELL_PATCH_FILE_RE = re.compile(r"^\*\*\* (?:Update|Add|Delete) File:\s*(.+?)\s*$", re.M)
_SHELL_GIT_APPLY_PATH_RE = re.compile(r"^\+\+\+ b/(.+?)\s*$", re.M)


def _shell_patch_paths(command):
    """Paths touched by a patch applied through the shell, () when it is not one."""
    command = command or ""
    if "*** Begin Patch" in command:
        found = _SHELL_PATCH_FILE_RE.findall(command)
    elif re.search(r"\bgit\s+apply\b", command):
        found = _SHELL_GIT_APPLY_PATH_RE.findall(command)
    else:
        return ()
    return tuple(dict.fromkeys(p.strip() for p in found if p.strip()))


def codex_exec_calls(lines):
    """Normalize Codex `exec --json` item events.

    Commands become `shell` calls with a `command` argument; file-change items become
    `apply_patch` calls carrying the changed paths. Agent messages are not tool calls."""
    out = []
    for line in lines:
        try:
            ev = json.loads(line)
        except Exception:
            continue
        if not isinstance(ev, dict) or ev.get("type") != "item.completed":
            continue
        item = ev.get("item") or {}
        kind = item.get("type")
        if kind == "command_execution":
            command = item.get("command") or ""
            output = item.get("aggregated_output") or ""
            try:
                ok = int(item.get("exit_code")) == 0
            except (TypeError, ValueError):
                ok = False
            # A patch applied THROUGH THE SHELL (`apply_patch <<'PATCH' ... *** Begin
            # Patch`) is an edit as much as a native file_change item is; with some model
            # providers it is the only form the CLI emits. It is surfaced as the same
            # `apply_patch` call every reader already handles, so a provider change cannot
            # hide edits from them.
            paths = _shell_patch_paths(command)
            if paths and (ok or "Success." in output):
                out.append((
                    "apply_patch",
                    {"path": paths[0], "paths": list(paths), "changes": [],
                     "via": "shell"},
                    "",
                    True,
                ))
            out.append(("shell", {"command": command}, output, ok))
        elif kind == "file_change":
            changes = item.get("changes") or []
            paths = [c.get("path") for c in changes
                     if isinstance(c, dict) and c.get("path")]
            out.append((
                "apply_patch",
                {"path": paths[0] if paths else "", "paths": paths,
                 "changes": changes},
                "",
                item.get("status") == "completed",
            ))
    return out


_ROLLOUT_ITEM_TYPES = {
    "CommandExecution": "command_execution",
    "FileChange": "file_change",
    "AgentMessage": "agent_message",
    "ImageView": "view_image",
    "Extension": "web_search",
    "McpToolCall": "mcp_tool_call",
    "CollabToolCall": "collab_tool_call",
}


def _command_text(command):
    if isinstance(command, list):
        script = _powershell_script(command)
        if script is not None:
            # Preserve the script verbatim; POSIX shell quoting hides it from envfacts.
            return script
        return shlex.join(str(c) for c in command)
    return str(command or "")


def _powershell_switch(arg, name, shortest):
    """Is `arg` PowerShell's `-<name>` switch? PowerShell takes any prefix of the name down to
    its shortest form (`-nop`, `-NoProf`, `-c`, `-Comm`), case-insensitively, after `-`, `--`
    or `/` (CommandLineParameterParser.MatchSwitch)."""
    key = arg.lower()
    if key.startswith("--"):
        key = key[2:]
    elif key[:1] in ("-", "/"):
        key = key[1:]
    else:
        return False
    return len(key) >= len(shortest) and name.startswith(key)


def _powershell_script(command):
    """The inline script of `pwsh`/`powershell [startup switches] -Command <script>`, else None.

    Only -NoLogo, -NoProfile, -NonInteractive and -ExecutionPolicy <policy> may come first: any
    other switch can start another mode (-File, -EncodedCommand), and that argv is left as it
    is. As PowerShell does, the words after -Command are joined with spaces, and `-Command -`
    (read the script from stdin) has no inline script."""
    if not command or ntpath.basename(str(command[0])).lower() not in {
            "pwsh", "pwsh.exe", "powershell", "powershell.exe"}:
        return None
    args = [str(a) for a in command[1:]]
    i = 0
    while i < len(args):
        arg = args[i]
        if _powershell_switch(arg, "command", "c"):
            rest = args[i + 1:]
            return " ".join(rest) if rest and rest[0] != "-" else None
        if any(_powershell_switch(arg, name, shortest) for name, shortest in (
                ("nologo", "nol"), ("noprofile", "nop"), ("noninteractive", "noni"))):
            i += 1
        elif (_powershell_switch(arg, "executionpolicy", "ex")
              or _powershell_switch(arg, "ep", "ep")) and (
                i + 1 < len(args) and args[i + 1][:1] not in ("-", "/", "")):
            i += 2
        else:
            return None
    return None


def rollout_item_to_exec(item):
    """One rollout item -> the `codex exec --json` item shape, or None to skip it."""
    kind = _ROLLOUT_ITEM_TYPES.get(item.get("type"), None)
    if kind is None:
        return None
    out = {"type": kind, "id": item.get("id")}
    if kind == "command_execution":
        out.update(command=_command_text(item.get("command")),
                   aggregated_output=item.get("aggregated_output")
                   or ((item.get("stdout") or "") + (item.get("stderr") or "")),
                   exit_code=item.get("exit_code"),
                   status=str(item.get("status") or "").lower() or "completed")
    elif kind == "file_change":
        changes = item.get("changes")
        if isinstance(changes, dict):
            changes = [dict({"path": p}, **({"kind": (v or {}).get("type")}
                                            if isinstance(v, dict) else {}))
                       for p, v in changes.items()]
        out.update(changes=changes or [],
                   status=str(item.get("status") or "").lower() or "completed")
    elif kind == "agent_message":
        content = item.get("content")
        if isinstance(content, list):
            content = " ".join(c.get("text", "") for c in content if isinstance(c, dict))
        out.update(text=content or "")
    else:
        out.update({k: v for k, v in item.items() if k not in ("type", "id")})
    return out


def codex_rollout_to_exec(rollout_path, out_path):
    """Rewrite a Codex rollout into `codex exec --json` lines at `out_path`.

    Returns the number of items written, or None when the rollout cannot be read (missing, or
    compressed). The thread id rides on a leading `thread.started` line, as in the exec stream."""
    if not rollout_path or rollout_path.endswith(".zst") or not os.path.exists(rollout_path):
        return None
    n = 0
    thread = None
    with open(out_path, "w", encoding="utf-8") as out:
        for line in _lines(rollout_path):
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if not isinstance(ev, dict):
                continue
            payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
            if ev.get("type") == "session_meta" and thread is None:
                thread = payload.get("id") or payload.get("session_id")
                if thread:
                    out.write(json.dumps({"type": "thread.started", "thread_id": thread}) + "\n")
                continue
            if ev.get("type") != "event_msg" or payload.get("type") != "item_completed":
                continue
            item = rollout_item_to_exec(payload.get("item") or {})
            if item is None:
                continue
            out.write(json.dumps({"type": "item.completed", "item": item}) + "\n")
            n += 1
    return n


def codex_capability_trace(rollout_path, out_path):
    """The exec-stream lines `toolprune.codex.inspect_usage` reads, for a rollout.

    `codex_rollout_to_exec` keeps the items the other mechanisms read; capability evidence
    also needs the model's own tool calls. In code mode every call is one `exec` custom tool
    whose input calls `tools.<name>(...)` -- `tools.view_image(`, `tools.spawn_agent(` -- and
    those ride in `response_item` records, which are added here as `custom_tool_call` /
    `function_call` items, the shape `toolprune.codex._item_capabilities` parses. Returns the number
    of items written, or None when the rollout cannot be read."""
    n = codex_rollout_to_exec(rollout_path, out_path)
    if n is None:
        return None
    with open(out_path, "a", encoding="utf-8") as out:
        for line in _lines(rollout_path):
            if '"response_item"' not in line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if not isinstance(ev, dict):
                continue
            p = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
            if ev.get("type") != "response_item" or p.get("type") not in (
                    "custom_tool_call", "function_call"):
                continue
            item = {"type": p.get("type"), "name": p.get("name"),
                    "id": p.get("call_id") or p.get("id"),
                    "status": str(p.get("status") or "completed").lower()}
            item["input" if p.get("type") == "custom_tool_call" else "arguments"] = (
                p.get("input") if p.get("type") == "custom_tool_call" else p.get("arguments"))
            out.write(json.dumps({"type": "item.completed", "item": item}) + "\n")
            n += 1
    return n


def codex_prompt_count(rollout_path):
    """How many prompts a Codex session ran: one turn each (`_turn_starts`)."""
    starts = _turn_starts(rollout_path)
    return sum(1 for d in _records(rollout_path) if starts(d))


def _turn_starts(rollout_path):
    """What opens a turn in this rollout: its `task_started` events (0.163.0), or where it has
    none, its `turn_context` records."""
    def started(d):
        return (d.get("type") == "event_msg"
                and (d.get("payload") or {}).get("type") == "task_started")
    if any(started(d) for d in _records(rollout_path)):
        return started
    return lambda d: d.get("type") == "turn_context"



def codex_session_meta(rollout_path):
    """{cwd, model, cli_version} from a rollout's session_meta / turn_context records."""
    meta = {}
    for line in _lines(rollout_path):
        if '"session_meta"' not in line and '"turn_context"' not in line:
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        p = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
        if ev.get("type") == "session_meta":
            meta.setdefault("cwd", p.get("cwd"))
            meta.setdefault("cli_version", p.get("cli_version"))
        elif ev.get("type") == "turn_context" and p.get("model"):
            meta["model"] = p.get("model")
    return meta


# The counts of a Codex `TokenUsage` that only grow while a session runs (`total_tokens` is left out:
# a context-window reset sets it to the window's size).
_COUNTS = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens",
           "reasoning_output_tokens")


def _payload(line, kind):
    """The `payload` of a rollout line of type `kind`, or None."""
    try:
        ev = json.loads(line)
    except ValueError:
        return None
    if not isinstance(ev, dict) or ev.get("type") != kind:
        return None
    return ev.get("payload") if isinstance(ev.get("payload"), dict) else None


def codex_session_usage(rollout_path):
    """Token breakdown of a Codex session from its cumulative `token_count` totals: the last one,
    plus the last one before each reset that a context-window overflow makes, less what a forked
    session inherited from its parent.

    Fresh input is the grand input total less both cache fields. Codex's `output_tokens` already
    holds the reasoning tokens (its `total_tokens` is input plus output, and its own "tokens used"
    adds nothing for reasoning), so output is taken as reported; `reasoning_output_tokens` is kept
    as information only."""
    total, before = None, {}
    requests = 0
    own, forked, inherited = None, False, None
    for line in _lines(rollout_path):
        if own is None and '"session_meta"' in line:
            # The rollout's own `session_meta` is its first one; a fork copies its parent's after
            # it (codex-rs/rollout/src/recorder.rs).
            meta = _payload(line, "session_meta")
            if meta is not None:
                own, forked = meta.get("id"), bool(meta.get("forked_from_id"))
            continue
        if forked and inherited is None and '"thread_settings_applied"' in line:
            # `codex fork` copies the parent's history, its usage totals included, and then
            # writes the fork's own settings; its totals go on from the parent's. What was
            # counted up to that first event of the fork's own is the parent's spend.
            event = _payload(line, "event_msg")
            if (event is not None and event.get("type") == "thread_settings_applied"
                    and own is not None and event.get("thread_id") == own):
                inherited = ({k: before.get(k, 0) + int((total or {}).get(k) or 0)
                              for k in _COUNTS}, requests)
            continue
        if '"token_count"' not in line:
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        p = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
        if p.get("type") != "token_count":
            continue
        info = p.get("info") or {}
        if info.get("total_token_usage"):
            new = info["total_token_usage"]
            if total and any(int(new.get(k) or 0) < int(total.get(k) or 0) for k in _COUNTS):
                # A turn that overflowed the context window sets the totals to the window's size
                # and every count to 0 (`TokenUsageInfo::fill_to_context_window`), and later calls
                # add to that: what was spent before the reset is kept.
                before = {k: before.get(k, 0) + int(total.get(k) or 0) for k in _COUNTS}
            # Codex re-sends the totals it has when nothing new was used (a rate-limit snapshot,
            # the estimate after compaction); a model call always adds to them, and the reset is
            # none.
            if new != total and any(int(new.get(k) or 0) for k in _COUNTS):
                requests += 1
            total = new
    meta = codex_session_meta(rollout_path)
    if not total:
        return {"input_tokens": None, "cache_read_input_tokens": None,
                "cache_creation_input_tokens": None, "output_tokens": None,
                "requests": 0, "model": meta.get("model")}
    count = {k: before.get(k, 0) + int(total.get(k) or 0) for k in _COUNTS}
    if inherited is not None:
        count = {k: max(0, count[k] - inherited[0][k]) for k in _COUNTS}
        requests = max(0, requests - inherited[1])
    inp, cached = count["input_tokens"], count["cached_input_tokens"]
    cw, reasoning = count["cache_write_input_tokens"], count["reasoning_output_tokens"]
    return {"input_tokens": max(0, inp - cached - cw),
            "cache_read_input_tokens": cached,
            "cache_creation_input_tokens": cw,
            "output_tokens": count["output_tokens"],
            "reasoning_output_tokens": reasoning,
            "requests": requests, "model": meta.get("model")}
