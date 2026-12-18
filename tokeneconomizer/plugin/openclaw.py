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


def _learn(patterns, failure, target, run, verified_mcp):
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
    if verified_mcp:
        pattern["verified_mcp"] = True
    runs = pattern["runs"]
    if pattern["ready"] or run in runs:
        return
    runs.append(run)
    from .openclaw_facts import evidence
    pattern["ready"] = evidence(source, runs).injectable()


def _outcome(agent, event):
    """Count repeated failure categories per run/tool, and a recovery only once."""
    recent = agent.setdefault("recent", [])
    key = event["run"] + event["tool"]
    if event.get("passive"):
        # A passive failure must never seed a later active correction.
        key += ":passive"
    key = hashlib.sha256(key.encode()).hexdigest()
    past = next((r for r in recent if r["key"] == key), None)
    if past:
        recent.remove(past)
    else:
        past = {"key": key, "kinds": []}
    kind = event["kind"]
    increments = ["calls", event["route"], kind]
    recovered = {}
    if kind not in ("ok", "incomplete"):
        if kind in past["kinds"]:
            increments.append("repeats")
        else:
            past["kinds"].append(kind)
        past.setdefault("failures", {})[kind] = None if event.get("passive") else event["shape"]
    elif kind == "ok" and "failures" in past:
        increments.append("recoveries")
        recovered = past.pop("failures")
    if past["kinds"]:
        recent.append(past)
        del recent[:-MAX_RECENT]
    return increments, recovered


def _update_patterns(tool, event, increments, recovered):
    patterns = tool.setdefault("patterns", [])
    kind, shape, run = event["kind"], event["shape"], event["run"]
    # Retire hints when the working shape is rejected, or the previously
    # rejected shape starts working. A transport failure proves neither.
    if kind in ("unknown", "invalid"):
        patterns[:] = [p for p in patterns if p["target"] != shape]
        if any(p["ready"] and run not in p["runs"] and p["failure"] == [kind, shape]
               for p in patterns):
            increments.append("matches")
    elif kind == "ok":
        patterns[:] = [p for p in patterns if p["failure"][1] != shape]
        for rejected, source in recovered.items():
            _learn(patterns, [rejected, source], shape, run, event.get("verifiedMcp") is True)
    tool["learned"] = sum(p["ready"] for p in patterns)


def _observe(store, events):
    if not isinstance(events, list) or len(events) > 64:
        return {}
    metrics = [e for e in events if isinstance(e, dict) and e.get("op") == "metrics"]
    if metrics:
        events = [e for e in events if not isinstance(e, dict) or e.get("op") != "metrics"]
    if not all(
            isinstance(e, dict) and _digests(e, ("scope", "tool", "run", "call"))
            and type(e.get("passive", False)) is bool
            and (e.get("passive") or _digests(e, ("shape",)))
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
        increments, recovered = _outcome(agent, e)
        if not e.get("passive"):
            tools = agent.setdefault("tools", {})
            tool = _bucket(tools, e["tool"], MAX_TOOLS)
            _update_patterns(tool, e, increments, recovered)
            for field in increments:
                tool[field] += 1
            agent["learned"] = sum(t["learned"] for t in tools.values())
        for field in increments:
            agent[field] += 1
    if metrics:
        from .openclaw_accounting import record
        for event in metrics:
            if not _digests(event, ("scope", "run", "id")):
                continue
            scope = event["scope"]
            row = state.get(scope, {})
            if record(row, event):
                _bucket(state, scope, MAX_SCOPES).update(row)
                observed += 1
    if observed:
        store.write("observations.json", state)
    return {"observed": observed}


def dispatch(event, env):
    """Keep content out of the store. Only the optional catalog hooks need labels."""
    op = event.get("op")
    root = state_root(env)
    cfg = load_config(root, env=env)
    if not cfg.enabled:
        return {"disabled": True}
    if op == "guard":
        return {"intervene": not cfg.shadow and cfg.loopguard != "off"}
    if cfg.shadow and op == "lookup":
        return {"learned": []}
    store = Store(os.path.join(root, "openclaw"))
    shared = op in ("observe", "render", "finish", "defer")
    with store.locked("observations" if shared else "state", timeout=0.25) as locked:
        if not locked:
            return {}
        if op == "observe":
            return _observe(store, event.get("events"))
        if shared:
            if not _digests(event, ("scope", "session", "run")):
                return {}
            state = store.read("observations.json", {})
            agent = state.get(event["scope"], {})
            if op == "render":
                from .openclaw_facts import render
                if cfg.shadow or "envfacts" not in cfg.microskills:
                    return {"context": ""}
                return {"context": render(agent, event, cfg)}
            from .openclaw_catalog import _names, deferred, finish
            if op == "finish":
                if cfg.toolprune == "off":
                    return {"recorded": False}
                recorded = finish(_bucket(state, event["scope"], MAX_SCOPES), event)
                if recorded:
                    store.write("observations.json", state)
                return {"recorded": recorded}
            if (cfg.shadow or cfg.toolprune != "auto"
                    or (event.get("catalog") != [] and not _names(event))):
                return {"defer": [], "placement": False}
            return {"defer": deferred(agent, event, cfg), "placement": True}
        if not _digests(event, ("scope", "run")):
            return {}
        scope, run = event["scope"], event["run"]
        name = "corrections.json"
        state = store.read(name, {})
        rules = state.get(scope, {})
        if op == "lookup":
            shapes = event.get("shapes")
            if not isinstance(shapes, list) or len(shapes) > 2:
                return {}
            return {"learned": [key for key in shapes if isinstance(key, str) and key in rules
                                and Lifecycle.from_dict(rules[key]["fact"]).injectable()]}
        if not _digests(event, ("shape",)):
            return {}
        shape = event["shape"]
        if op == "forget":
            # A schema rejection on the corrected shape invalidates all paths to it.
            if state.pop(scope, None) is not None:
                store.write(name, state)
            return {"retired": True}
        entry = rules.get(shape, {})
        fact = (Lifecycle.from_dict(entry["fact"]) if entry
                else Lifecycle(shape, high=True, drift=False))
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
