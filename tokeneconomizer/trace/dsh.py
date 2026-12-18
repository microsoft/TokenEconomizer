"""DeepSeek Harness (dsh): a session as the plugin exports it.

dsh writes its own log Zstandard-compressed by default (`~/.dsh/sessions/--<cwd>--/<id>/
session.v4.jsonl.zstd`), which the standard library cannot read. The plugin in `plugin/dsh/`
therefore appends what this module reads of each event, as dsh commits it (`session/event`), to
`<state root>/dsh-sessions/<id>.jsonl`: a first line `{"header": {id, cwd}}`, then one event per
line, `{type, data}`, shaped as dsh-session's `SessionEvent` (verified on 0.2.2-rc.5) with only
the fields below kept:

  * `user/message`: `data` is the message `{content, source}`, written only for a person's
    prompt (`source.kind == "user"`), not for context a package injected;
  * `assistant/message`: `data.message.content` holds `text` blocks and `tool-call` blocks
    `{id, name, arguments}`, `arguments` being the JSON text the model wrote; `data.usage` is
    the step's `TokenUsage` and `data.model` the model that wrote it. dsh's timed `stream` and
    reasoning blocks are left out;
  * `assistant/attempt`: `data.usage`, the usage of a request that committed no message (a
    retried or failed attempt), which is billed all the same;
  * `usage`: `data.usage` and `data.model` of a request the conversation's messages do not
    carry: one step of a subagent this session started (`subagent: true`), or the summarizing
    request of a compaction (`compaction: true`, from dsh's `compaction/summary`);
  * `tool/result`: `data.message` is `{toolCallId, content, isError}`; a shell command that
    exits non-zero is not an `isError` result but one whose first text block (the command's
    own output; the guard's redirect is appended after it) ends `[exit code: N]`;
  * `request/context`: `data.model`, the provider's model id for the requests after it (the
    plugin also writes dsh's `request/header` model this way).

Usage: dsh's counts are disjoint (`inputTokens` is uncached input only; `cacheReadTokens` and
`cacheWriteTokens` are separate, dsh-llm `TokenUsage`), and `outputTokens` is the provider's
completion count, which includes reasoning on DeepSeek; `reasoningTokens`, where an adapter
sets it, is part of it and is not added again.

`dsh_session_to_claude` writes the conversation as the Claude Code envelope the other readers
already handle, with dsh's tool names mapped to Claude's (`TOOL_NAMES`). An `apply_patch` call
keeps its name, with the files its patch touches as `path` and `paths`, as the Codex reader
writes it, since one patch can change several files.
"""
import json
import os
import re

from .usage import FIELDS, split_by_model

# dsh's built-in tools by the Claude Code names the readers key on. Their arguments already
# use Claude's names (bash and pwsh `command`; read/write/edit `file_path`, edit `old_string`
# and `new_string`). On Windows the base profile registers `pwsh` instead of `bash` (rows
# `tool-pwsh` and `tool-bash`). `apply_patch`, which takes `input`, the patch text, keeps its
# name (see `_patch_paths`); dsh 0.3.0's base profile registers it, 0.2.2's turns it off.
TOOL_NAMES = {"bash": "Bash", "pwsh": "PowerShell", "read": "Read", "write": "Write",
              "edit": "Edit", "glob": "Glob", "grep": "Grep",
              "web_fetch": "WebFetch", "web_search": "WebSearch", "subagent": "Task",
              "todo_write": "TodoWrite"}

# The files a patch in Codex's format touches (`*** Update File: src/a.py`), which dsh's
# `apply_patch` takes.
_PATCH_FILE_RE = re.compile(r"^\*\*\* (?:Update|Add|Delete) File:\s*(.+?)\s*$", re.M)


def claude_tool_name(name):
    return TOOL_NAMES.get(str(name or ""), str(name or ""))


def _patch_paths(args):
    """An `apply_patch` call's arguments with the files its patch touches, as `path` (the
    first) and `paths`, which the readers of edited files key on."""
    patch = args.get("input") if isinstance(args.get("input"), str) else ""
    paths = _PATCH_FILE_RE.findall(patch)
    return dict(args, path=paths[0] if paths else "", paths=paths)


def _load(path):
    """(header, events) of an export file; ({}, []) when it cannot be read. A line that does
    not parse (one cut short by a process killed mid-write) is skipped."""
    header, events = {}, []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(rec, dict):
                    continue
                if isinstance(rec.get("header"), dict):
                    header = header or rec["header"]
                elif rec.get("type"):
                    events.append(rec)
    except (OSError, TypeError, UnicodeDecodeError):
        return {}, []
    return header, events


def _data(ev):
    return ev.get("data") if isinstance(ev.get("data"), dict) else {}


def _blocks_text(content):
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "\n".join(str(b.get("text") or "") for b in content
                     if isinstance(b, dict) and b.get("type") == "text")


def _prompt_text(ev):
    """The text of a person's prompt, "" for any other event."""
    if ev.get("type") != "user/message":
        return ""
    msg = _data(ev)
    source = msg.get("source") if isinstance(msg.get("source"), dict) else {}
    if source.get("kind") != "user":
        return ""
    return _blocks_text(msg.get("content"))


def dsh_session_header(path):
    """The session's header ({id, cwd, ...}), {} if the export does not carry it."""
    return _load(path)[0]


def dsh_prompt_count(path):
    """How many prompts the conversation ran: a person's messages that hold text."""
    return sum(1 for e in _load(path)[1] if _prompt_text(e).strip())


def _usage(u):
    if not isinstance(u, dict) or u.get("inputTokens") is None:
        return None
    return {"input_tokens": int(u.get("inputTokens") or 0),
            "cache_read_input_tokens": int(u.get("cacheReadTokens") or 0),
            "cache_creation_input_tokens": int(u.get("cacheWriteTokens") or 0),
            "output_tokens": int(u.get("outputTokens") or 0)}


def _model_of(ev, current):
    """The model id an event names for the requests after it, else `current`."""
    d = _data(ev)
    if ev.get("type") == "request/context" and d.get("model"):
        return str(d["model"])
    if ev.get("type") == "request/header":
        cfg = ((d.get("header") or {}).get("config") or {}) if isinstance(d.get("header"),
                                                                          dict) else {}
        if isinstance(cfg, dict) and cfg.get("model"):
            return str(cfg["model"])
    return current


# dsh's bash and pwsh tools return a command that exits non-zero as a result that is not an
# error, whose text ends in this marker on a line of its own (`[exit code: 1]`): dsh renders it
# last, and its own parser (dsh-shell `parseExitStatus`) anchors it there, so output that only
# prints marker-like text is not a failure. A result too long to keep whole ends instead with
# the spill notice dsh appends after a blank line, `(<n> bytes omitted. Full formatted result
# stored at: <path>. <hint>)`; the marker is the last line before it. Trailing whitespace is
# allowed (a pwsh result can end `\r\n`).
_EXIT_MARKER = re.compile(r"\n\[exit code: (-?\d+)\]\s*\Z")
_SPILL_NOTICE = re.compile(r"\n\n\([^\n]* Full formatted result stored at: [^\n]*\)\s*\Z")


_SHELLS = ("bash", "pwsh")


def _exit_failed(name, content):
    """Whether a shell call's own output (the result's first text block) ends in a non-zero
    exit marker. Any other tool's text (a `read` of a file that ends in one) is not a command."""
    if name not in _SHELLS or not isinstance(content, list):
        return False
    first = next((b for b in content if isinstance(b, dict) and b.get("type") == "text"), None)
    text = _SPILL_NOTICE.sub("", str((first or {}).get("text") or ""))
    m = _EXIT_MARKER.search(text)
    return bool(m) and m.group(1) != "0"


def _arguments(raw):
    if isinstance(raw, dict):
        return raw
    try:
        v = json.loads(raw) if isinstance(raw, str) and raw else {}
    except ValueError:
        return {"_raw": raw}
    return v if isinstance(v, dict) else {"_raw": raw}


def dsh_session_to_claude(path, out_path):
    """Write a dsh export as Claude Code transcript lines.

    Returns the number of tool calls written, or None when the file is missing or holds no
    events. A call with no `tool/result` (the session ended mid-call) is written without one."""
    if not path or not os.path.exists(path):
        return None
    header, events = _load(path)
    if not events:
        return None
    cwd = header.get("cwd") if isinstance(header.get("cwd"), str) else ""
    model, n, names = None, 0, {}
    with open(out_path, "w", encoding="utf-8") as out:
        for ev in events:
            model = _model_of(ev, model)
            kind = ev.get("type")
            if kind == "user/message":
                text = _prompt_text(ev)
                if text.strip():
                    out.write(json.dumps({"type": "user", "message": {
                        "role": "user", "content": text}}) + "\n")
            elif kind == "assistant/message":
                d = _data(ev)
                msg = d.get("message") if isinstance(d.get("message"), dict) else {}
                blocks = []
                for b in msg.get("content") or []:
                    if not isinstance(b, dict):
                        continue
                    if b.get("type") == "text" and b.get("text"):
                        blocks.append({"type": "text", "text": str(b["text"])})
                    elif b.get("type") == "tool-call":
                        name = str(b.get("name") or "")
                        names[b.get("id")] = name
                        args = _arguments(b.get("arguments"))
                        if name == "apply_patch":
                            args = _patch_paths(args)
                        blocks.append({"type": "tool_use", "id": b.get("id"),
                                       "name": claude_tool_name(name), "input": args})
                        n += 1
                rec = {"id": msg.get("id"), "role": "assistant", "content": blocks,
                       "model": d.get("model") or model}
                usage = _usage(d.get("usage"))
                if usage:
                    rec["usage"] = usage
                line = {"type": "assistant", "message": rec}
                if cwd:
                    line["cwd"] = cwd
                out.write(json.dumps(line) + "\n")
            elif kind == "tool/result":
                msg = _data(ev).get("message")
                if not isinstance(msg, dict):
                    continue
                text = _blocks_text(msg.get("content"))
                out.write(json.dumps({"type": "user", "message": {"role": "user", "content": [{
                    "type": "tool_result", "tool_use_id": msg.get("toolCallId"),
                    "content": text,
                    "is_error": bool(msg.get("isError")) or _exit_failed(
                        names.get(msg.get("toolCallId")), msg.get("content"))}]}}) + "\n")
    return n


def dsh_session_usage(path):
    """Token breakdown of a dsh session: the sum of the usage dsh recorded for its requests and
    its subagents' (committed steps, retried or failed attempts, compaction summaries), the
    request count, the model most of them ran on, and `by_model`, the same split by model. dsh
    records no cost of its own, and logs a few model calls without usage (a new session's title,
    DeepSeek's model-backed `web_search`, an attempt cut off before its usage arrived), which no
    reader can count."""
    totals = dict.fromkeys(FIELDS, 0)
    rows, models, model = [], {}, None
    for ev in _load(path)[1]:
        model = _model_of(ev, model)
        if ev.get("type") not in ("assistant/message", "assistant/attempt", "usage"):
            continue
        d = _data(ev)
        u = _usage(d.get("usage"))
        if not u:
            continue
        m = str(d["model"]) if d.get("model") else model
        rows.append(dict(u, model=m))
        for k in totals:
            totals[k] += u[k]
        if m:
            models[m] = models.get(m, 0) + 1
    totals.update(requests=len(rows), model=max(models, key=models.get) if models else None,
                  by_model=split_by_model(rows, FIELDS))
    return totals


def dsh_headless_reply(stdout):
    """(text, usage, session_id, reason) of a `dsh --profile headless --json` run: the final
    reply, the usage of every finished step in ledger fields (None when no step reported one),
    the session it created, and the turn's end reason (`completed`, `error`, ...; "" if the
    run ended before its `final` event)."""
    texts, final, usage, sid, reason = [], None, None, "", ""
    for line in (stdout or "").splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        kind = ev.get("type")
        sid = sid or str(ev.get("sessionId") or "")
        if kind == "text" and isinstance(ev.get("text"), str):
            texts.append(ev["text"])
        elif kind == "status" and ev.get("phase") == "step_end":
            u = _usage(ev.get("usage"))
            if u:
                usage = usage or dict.fromkeys(u, 0)
                for k, v in u.items():
                    usage[k] += v
        elif kind == "final":
            final = ev.get("text") if isinstance(ev.get("text"), str) else None
            r = ev.get("reason")
            reason = str(r.get("kind") or "") if isinstance(r, dict) else ""
    text = final if final is not None and final.strip() else "".join(texts)
    return text.strip(), usage, sid, reason
