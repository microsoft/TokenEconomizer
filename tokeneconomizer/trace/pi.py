"""Pi (earendil-works/pi): a session stored as a TREE of JSONL entries.

Entries link by `id` / `parentId`; the conversation is the path from the current leaf back to
the root, and an abandoned branch stays in the file. Assistant messages carry `toolCall` blocks
({id, name, arguments}) and their own usage; tool results are `toolResult` messages with
`isError`. `pi_session_to_claude` writes the ACTIVE branch as the Claude Code envelope the other
readers already handle, so no mechanism needs a Pi branch.

Usage, per pi-ai's own type: `input` excludes the cache fields, `output` already includes
reasoning, and `cacheWrite1h` is a subset of `cacheWrite` -- so the mapping to the ledger's four
fields is direct, and `cacheWrite1h` is their 1-hour share (`cache_creation_1h_input_tokens`).

omp (can1357/oh-my-pi), a Pi fork that loads the Pi extension, writes the same tree with a
`title` line ahead of the `session` header, and more entry types that are not messages.
"""
import json
import os
import re
from itertools import islice

from .claude import _epoch
from .jsonl import records
from .usage import split_by_model

HEADER_LINES = 8        # the `session` line is the first, or (omp) follows the title
_LOG_NAME = re.compile(r"\d{4}-\d\d-\d\dT[0-9-]+Z_(.+)")        # <timestamp>_<session id>
_EXIT = re.compile(r"(?i)\bexited with code (-?\d+)\W*\Z")       # how a failed command's text ends


def _pi_entries(path):
    return list(records(path))


def pi_session_header(path):
    """The `session` header line ({id, cwd, version, ...}), {} if absent."""
    return next((ev for ev in islice(records(path), HEADER_LINES)
                 if ev.get("type") == "session"), {})


def _header_cwd(head):
    return head["cwd"] if isinstance(head.get("cwd"), str) and head["cwd"] else None


def pi_log_head(path):
    """What the session header says about the session: {"session_id", "cwd", "started" (epoch
    seconds)}, each None where it does not. Nothing in the log tells a `pi -p` run apart."""
    head = pi_session_header(path)
    sid = head.get("id")
    return {"session_id": sid if isinstance(sid, str) else None, "cwd": _header_cwd(head),
            "started": _epoch(head.get("timestamp"))}


def pi_log_session_id(path):
    """The session a log file holds: Pi names it `<timestamp>_<session id>.jsonl`. A file named
    otherwise (a session opened by its path) says it in its header."""
    name = os.path.basename(path)
    m = _LOG_NAME.fullmatch(name[:-len(".jsonl")]) if name.endswith(".jsonl") else None
    return m.group(1) if m else pi_log_head(path)["session_id"]


def pi_active_branch(entries):
    """Entries on the path from the last entry (the leaf) back to the root, in order."""
    by_id = {e.get("id"): e for e in entries if e.get("id")}
    tree = [e for e in entries if e.get("id")]
    if not tree:
        return []
    path, cur, seen = [], tree[-1], set()
    while cur is not None and cur.get("id") not in seen:
        seen.add(cur.get("id"))
        path.append(cur)
        cur = by_id.get(cur.get("parentId"))
    return list(reversed(path))


def pi_prompt_count(path):
    """How many prompts the conversation ran: `user` messages on its active branch."""
    return sum(1 for e in pi_active_branch(_pi_entries(path))
               if e.get("type") == "message" and (e.get("message") or {}).get("role") == "user")


def _pi_usage(u):
    if not isinstance(u, dict):
        return None
    return {"input_tokens": int(u.get("input") or 0),
            "cache_read_input_tokens": int(u.get("cacheRead") or 0),
            "cache_creation_input_tokens": int(u.get("cacheWrite") or 0),
            "output_tokens": int(u.get("output") or 0),
            "cache_creation_1h_input_tokens": int(u.get("cacheWrite1h") or 0),
            "cost_usd": float((u.get("cost") or {}).get("total") or 0)}


def _pi_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(c.get("text", "") for c in content
                         if isinstance(c, dict) and c.get("type") == "text")
    return ""


def _claude_line(e, cwd):
    """One entry of the active branch as a Claude Code log line (a dict), or None where it is no
    message of the conversation."""
    if e.get("type") != "message":
        return None
    m = e.get("message") or {}
    role = m.get("role")
    if role == "user":
        return {"type": "user", "message": {"role": "user", "content": _pi_text(m.get("content"))}}
    if role == "assistant":
        blocks = []
        for b in m.get("content") or []:
            if isinstance(b, dict) and b.get("type") == "toolCall":
                blocks.append({"type": "tool_use", "id": b.get("id"),
                               "name": b.get("name"), "input": b.get("arguments") or {}})
            elif isinstance(b, dict) and b.get("type") == "text":
                blocks.append({"type": "text", "text": b.get("text", "")})
        msg = {"id": e.get("id"), "role": "assistant", "content": blocks, "model": m.get("model")}
        usage = _pi_usage(m.get("usage"))
        if usage:
            msg["usage"] = {k: v for k, v in usage.items() if k != "cost_usd"}
        return dict({"type": "assistant", "message": msg}, **({"cwd": cwd} if cwd else {}))
    if role == "toolResult":
        return {"type": "user", "message": {"role": "user", "content": [{
            "type": "tool_result", "tool_use_id": m.get("toolCallId"),
            "content": _pi_text(m.get("content")), "is_error": bool(m.get("isError"))}]}}
    return None


def pi_session_to_claude(path, out_path):
    """Write a Pi session's active branch as Claude Code transcript lines.

    Pi starts every shell command afresh in the session's directory, so each call is written
    with the header's `cwd`: an agent that types `cd /abs/repo && tox` into that directory ran
    plain `tox`, and is read that way. Returns the number of tool calls written, or None when
    the file is missing."""
    if not path or not os.path.exists(path):
        return None
    n = 0
    cwd = _header_cwd(pi_session_header(path))
    with open(out_path, "w", encoding="utf-8") as out:
        for e in pi_active_branch(_pi_entries(path)):
            line = _claude_line(e, cwd)
            if line is None:
                continue
            if line["type"] == "assistant":
                n += sum(1 for b in line["message"]["content"] if b["type"] == "tool_use")
            out.write(json.dumps(line) + "\n")
    return n


def pi_prompt_turns(path):
    """Each prompt-turn of a Pi session's active branch, as Claude Code log lines from its prompt
    to the next, one turn at a time. What Pi says its own way is written as Claude Code writes
    it, for the readers of those lines: a failed command's exit status, which ends its text, goes
    first, and a turn the person aborted (`stopReason`) gets the interruption notice."""
    cwd = _header_cwd(pi_session_header(path))
    current = None
    for e in pi_active_branch(_pi_entries(path)):
        line = _claude_line(e, cwd)
        if line is None:
            continue
        m = e["message"]
        if m.get("role") == "user":
            if current is not None:
                yield current
            current = [json.dumps(line)]
            continue
        if current is None:
            continue
        if m.get("role") == "toolResult" and m.get("isError"):
            block = line["message"]["content"][0]
            code = _EXIT.search(block["content"])
            if code:
                block["content"] = f"Exit code {code.group(1)}\n{block['content']}"
        current.append(json.dumps(line))
        if m.get("stopReason") == "aborted":
            current.append(json.dumps({"type": "user", "message": {"role": "user", "content": [
                {"type": "text", "text": "[Request interrupted by user]"}]}}))
    if current is not None:
        yield current


def pi_json_reply(stdout):
    """(text, usage) of a `pi --print --mode json` run: the last assistant message's text, and
    the usage of every assistant message in ledger fields, with Pi's model id and its own cost
    estimate (`cost_usd`). `usage` is None when the run produced no assistant message."""
    text, usage = "", None
    for line in (stdout or "").splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        m = ev.get("message") if isinstance(ev, dict) and ev.get("type") == "message_end" else None
        if not isinstance(m, dict) or m.get("role") != "assistant":
            continue
        text = _pi_text(m.get("content")) or text
        u = _pi_usage(m.get("usage"))
        if u:
            usage = usage or dict.fromkeys(u, 0)
            for k, v in u.items():
                usage[k] += v
            usage["model"] = m.get("model") or usage.get("model")
    return text, usage


def pi_session_usage(path):
    """Token breakdown of a Pi session's active branch, plus Pi's own cost estimate.

    A tool that calls a model reports that usage on its own `toolResult` message ("Usage from
    the tool execution itself", pi-ai's `ToolResultMessage`), and Pi's session stats count it
    (`AgentSession.getSessionStats`), so it is counted here too."""
    totals = {"input_tokens": 0, "cache_read_input_tokens": 0,
              "cache_creation_input_tokens": 0, "output_tokens": 0,
              "cache_creation_1h_input_tokens": 0}
    cost, requests, models, rows = 0.0, 0, {}, []
    for e in pi_active_branch(_pi_entries(path)):
        u, model = None, None
        role = (e.get("message") or {}).get("role") if e.get("type") == "message" else None
        if role == "assistant":
            m = e["message"]
            u, model = _pi_usage(m.get("usage")), m.get("model")
            if model:
                models[model] = models.get(model, 0) + 1
        elif role == "toolResult":
            u = _pi_usage(e["message"].get("usage"))
        elif e.get("type") in ("usage", "compaction", "branch_summary"):
            u = _pi_usage(e.get("usage"))
        if u:
            requests += 1
            cost += u.pop("cost_usd")
            rows.append(dict(u, model=model))
            for k in totals:
                totals[k] += u[k]
    by_model = split_by_model(rows, tuple(totals))
    totals.update(requests=requests, cost_usd_vendor=round(cost, 6),
                  model=max(models, key=models.get) if models else None, by_model=by_model)
    return totals
