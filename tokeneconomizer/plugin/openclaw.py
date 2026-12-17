"""Observe reduced OpenClaw tool events and learn opt-in corrections without chat logs."""
import hashlib
import os
import re

from ..microskills import Lifecycle
from .config import load_config
from .paths import state_root
from .store import Store


MAX_SCOPES, MAX_TOOLS, MAX_RECENT, MAX_PATTERNS = 16, 256, 256, 8
COUNTERS = ("calls", "direct", "dispatch", "ok", "unknown", "invalid", "error", "incomplete",
            "repeats", "recoveries", "matches", "learned")


def _digests(event, keys):
    return all(isinstance(event.get(k), str) and re.fullmatch("[0-9a-f]{64}", event[k])
               for k in keys)


def _bucket(rows, key, limit):
    # Store sorts dictionary keys. Keep an access ordinal for eviction across batches.
    if key not in rows and len(rows) >= limit:
        del rows[min(rows, key=lambda k: rows[k]["last"])]
    row = rows.setdefault(key, dict.fromkeys(COUNTERS, 0))
    row["last"] = 1 + max(r.get("last", 0) for r in rows.values())
    return row


def _learn(patterns, failure, target, run):
    # A different invocation shape after a rejection is only a correlation.
    # This evidence is never consulted by the opt-in correction path below.
    kind, source = failure
    if kind == "error" or source == target:
        return
    pattern = next((p for p in patterns if p["failure"] == failure and p["target"] == target),
                   None)
    if pattern is None:
        if len(patterns) >= MAX_PATTERNS:
            patterns.pop(0)
        pattern = {"failure": failure, "target": target, "runs": [], "ready": False}
        patterns.append(pattern)
    runs = pattern["runs"]
    if pattern["ready"] or run in runs:
        return
    runs.append(run)
    # Replay only the small set of distinct confirmations up to the firing gate.
    fact = Lifecycle(source, high=False, drift=False)
    for i in range(len(runs)):
        fact.update(i, "confirm", fired=True, exercised=True, files=[])
    pattern["ready"] = fact.injectable()


def _observe(store, events):
    if not isinstance(events, list) or len(events) > 64 or not all(
            isinstance(e, dict) and _digests(e, ("scope", "tool", "run", "call", "shape"))
            and e.get("kind") in ("ok", "unknown", "invalid", "error", "incomplete")
            and e.get("route") in ("direct", "dispatch") for e in events):
        return {}
    state = store.read("observations.json", {})
    observed = 0
    for e in events:
        agent = _bucket(state, e["scope"], MAX_SCOPES)
        seen = agent.setdefault("seen", [])
        run = e["run"]
        call = hashlib.sha256((run + e["call"]).encode()).hexdigest()
        if call in seen:
            continue
        observed += 1
        seen.append(call)
        del seen[:-MAX_RECENT]
        tools = agent.setdefault("tools", {})
        tool = _bucket(tools, e["tool"], MAX_TOOLS)
        patterns = tool.setdefault("patterns", [])
        # An unknown id and invalid arguments can precede one success. Keep
        # the latest shape of each outstanding kind for this run/tool.
        recent = agent.setdefault("recent", [])
        key = hashlib.sha256((run + e["tool"]).encode()).hexdigest()
        past = next((r for r in recent if r["key"] == key), None)
        if past:
            recent.remove(past)
        else:
            past = {"key": key, "kinds": []}
        kind = e["kind"]
        increments = ["calls", e["route"], kind]
        if kind not in ("ok", "incomplete"):
            if kind in past["kinds"]:
                increments.append("repeats")
            else:
                past["kinds"].append(kind)
            past.setdefault("failures", {})[kind] = e["shape"]
            if any(p["ready"] and run not in p["runs"] and p["failure"] == [kind, e["shape"]]
                   for p in patterns):
                increments.append("matches")
        elif kind == "ok" and "failures" in past:
            increments.append("recoveries")
            for rejected, shape in past.pop("failures").items():
                _learn(patterns, [rejected, shape], e["shape"], run)
            tool["learned"] = sum(p["ready"] for p in patterns)
        if past["kinds"]:
            recent.append(past)
            del recent[:-MAX_RECENT]
        for field in increments:
            agent[field] += 1
            tool[field] += 1
        agent["learned"] = sum(t["learned"] for t in tools.values())
    if observed:
        store.write("observations.json", state)
    return {"observed": observed}


def dispatch(event, env):
    """The native hook supplies digests and outcome categories, never tool payloads."""
    op = event.get("op")
    if op != "observe" and not _digests(event, ("scope", "shape", "run")):
        return {}
    root = state_root(env)
    if not load_config(root, env=env).enabled:
        return {"disabled": True}
    store = Store(os.path.join(root, "openclaw"))
    with store.locked("observations" if op == "observe" else "state", timeout=0.25) as locked:
        if not locked:
            return {}
        if op == "observe":
            return _observe(store, event.get("events"))
        scope, shape, run = event["scope"], event["shape"], event["run"]
        name = "corrections.json"
        state = store.read(name, {})
        rules = state.get(scope, {})
        if op == "forget":
            # A schema rejection on the corrected shape invalidates all paths to it.
            if state.pop(scope, None) is not None:
                store.write(name, state)
            return {"retired": True}
        entry = rules.get(shape, {})
        fact = (Lifecycle.from_dict(entry["fact"]) if entry
                else Lifecycle(shape, high=True, drift=False))
        if op == "lookup":
            return {"apply": fact.injectable()}
        if op != "confirm" or fact.injectable() or run in entry.get("runs", []):
            return {"ready": fact.injectable()}
        # An exercise is an observed repair of this exact shape. Distinct gateway
        # runs count once, even if the agent repeated the bad call in a loop.
        runs = entry.get("runs", []) + [run]
        fact.update(len(runs), "confirm", fired=True, exercised=True, files=[])
        rules[shape] = {"runs": runs, "fact": fact.to_dict()}
        state[scope] = rules
        store.write(name, state)
        return {"ready": fact.injectable()}
