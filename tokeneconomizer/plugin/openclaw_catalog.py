"""Count exposure to tools in completed OpenClaw turns. Never change host policy."""
import fnmatch
import re

from .adapter import HIGH_RISK, INTERACTIVE_PROTECTED, PROTECTED_TOOLS
from .fold import enough_evidence
from .openclaw_facts import _digest, tool_id

# One bounded history of session ordinals per tool. A tool used even once stays
# visible, including a failed attempt and a call through dispatch_action.
_MAX_TOOLS, _MAX_RUNS, _MAX_SESSIONS = 1024, 256, 64
_PROTECTED = {name.lower() for name in PROTECTED_TOOLS | INTERACTIVE_PROTECTED} | {
    "exec", "process", "web_search", "web_fetch", "memory_search", "memory_get",
    "tool_describe", "tool_search", "dispatch_action", "message", "sessions_spawn",
    "agents_wait", "subagents", "sessions_yield", "progress_card",
}


def _names(event):
    names = event.get("catalog")
    if (isinstance(names, list) and 0 < len(names) <= _MAX_TOOLS
            and all(isinstance(n, str) and re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}", n)
                    for n in names)):
        return dict.fromkeys(names)
    return {}


def finish(agent, event):
    """Count a completed prompt once, even on duplicate delivery or a host retry."""
    names = _names(event)
    used = event.get("used")
    if not names or not isinstance(used, list) or len(used) > _MAX_TOOLS or not all(
            isinstance(k, str) and re.fullmatch("[0-9a-f]{64}", k) for k in used):
        return False
    completed = agent.setdefault("completed", [])
    if event["run"] in completed:
        return False
    completed.append(event["run"])
    del completed[:-_MAX_RUNS]
    sessions = agent.setdefault("sessions", {})
    session = event["session"]
    if session not in sessions:
        if len(sessions) >= _MAX_SESSIONS:
            del sessions[min(sessions, key=sessions.get)]
        sessions[session] = max(sessions.values(), default=0) + 1
    ordinal = sessions[session]
    current = set(sessions.values())
    history = agent.setdefault("exposure", {})
    used = set(used)
    for name in names:
        key = _digest(name)
        if key not in history and len(history) >= _MAX_TOOLS:
            # Unknown or untracked tools remain available.
            continue
        row = history.setdefault(key, {})
        if key in used:
            history[key] = {"used": True}
        elif not row.get("used"):
            for old in list(row):
                if int(old) not in current:
                    del row[old]
            row[str(ordinal)] = row.get(str(ordinal), 0) + 1
    return True


def deferred(agent, event, cfg):
    """Suggest automatic direct schemas to defer. The host chooses eligibility."""
    sessions = agent.get("sessions", {})
    current = {str(n) for key, n in sessions.items() if key != event["session"]}
    selected = []
    for name in _names(event):
        if name.lower() in _PROTECTED or any(
                fnmatch.fnmatchcase(name, pattern) for pattern in cfg.toolprune_protect):
            continue
        row = agent.get("exposure", {}).get(_digest(name), {})
        if row.get("used"):
            continue
        # Include usage seen before active mode, when only digest stats existed.
        if _digest(tool_id(name)) in agent.get("tools", {}):
            continue
        counts = [n for s, n in row.items() if s in current]
        if enough_evidence(len(counts), sum(counts), cfg, high_risk=name in HIGH_RISK):
            selected.append(name)
    return selected
