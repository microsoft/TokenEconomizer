"""Bounded OpenClaw event accounting, scoped exactly like the gateway observer."""
import hashlib
import json
import os
import re
import sys

from .openclaw import COUNTERS, MAX_RECENT, _digests
from .paths import state_root
from .store import Store

_INTERVENTIONS = ("block", "hint", "defer", "correct")
_TOKENS = ("input", "output", "cacheRead", "cacheWrite")
_MAX_CATALOG_CHARS = 1024 * 1024


def _digest(parts):
    # JSON.stringify uses literal Unicode, including in the gateway's state directory.
    raw = json.dumps(parts, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def record(agent, event):
    """Count a reduced hook event once within the replay window, under the observer lock."""
    kind = event.get("kind")
    if (kind not in (*_INTERVENTIONS, "usage", "duration")
            or not _digests(event, ("scope", "run", "id"))):
        return False
    if kind == "duration":
        if type(event.get("success")) is not bool:
            return False
        field = "successMs" if event["success"] else "failedMs"
        measurements = {field: event.get("durationMs")}
    else:
        usage = event.get("usage", {}) if kind == "usage" else {}
        if not isinstance(usage, dict):
            return False
        measurements = {k: usage[k] for k in _TOKENS if k in usage}
    if any(type(n) is not int or not 0 <= n < 2 ** 53 for n in measurements.values()):
        return False
    counts = agent.setdefault("metrics", {})
    seen = counts.setdefault("seen", [])
    # A run can have several model outputs but only one final outcome.
    key = _digest([event["run"], kind] if kind == "duration" else [event["run"], kind, event["id"]])
    if key in seen:
        return False
    seen.append(key)
    del seen[:-MAX_RECENT]
    if kind != "duration":
        counts[kind] = counts.get(kind, 0) + 1
    for field, value in measurements.items():
        counts[field] = counts.get(field, 0) + value
        reported = field + "Reports"
        counts[reported] = counts.get(reported, 0) + 1
    return True


def _count(row, key):
    value = row.get(key)
    return value if type(value) is int and value >= 0 else 0


def _preview(agent, path):
    from .config import load_config
    from .openclaw_catalog import _names, deferred
    if path == "-":
        raw = sys.stdin.read(_MAX_CATALOG_CHARS + 1)
    else:
        with open(path, encoding="utf-8") as fh:
            raw = fh.read(_MAX_CATALOG_CHARS + 1)
    if len(raw) > _MAX_CATALOG_CHARS:
        raise ValueError("catalog too large")
    catalog = json.loads(raw)
    event = {"catalog": catalog, "session": ""}
    if not isinstance(catalog, list) or (catalog and not _names(event)):
        raise ValueError("invalid catalog")
    eligible = len(set(catalog))
    cfg = load_config(state_root())
    enabled = cfg.enabled and cfg.toolprune != "off"
    proposals = deferred(agent, event, cfg) if enabled else []
    return {"enabled": enabled, "eligible": eligible, "proposed": len(proposals),
            "names": proposals}


def status(agent_id, state_dir, profile, catalog=None):
    """Return only the requested agent's public counters, including from older state."""
    scope = _digest([state_dir, profile, agent_id])
    store = Store(os.path.join(state_root(), "openclaw"))
    rows = store.read("observations.json", {})
    row = rows.get(scope) if isinstance(rows, dict) else None
    if not isinstance(row, dict):
        return None
    report = {"agent": agent_id, "tools": {k: _count(row, k) for k in COUNTERS}}
    metrics = row.get("metrics")
    if isinstance(metrics, dict):
        report["interventions"] = {k: _count(metrics, k) for k in _INTERVENTIONS}
        report["outputs"] = _count(metrics, "usage")
        report["tokens"] = {k: {"total": _count(metrics, k),
                                "reported": _count(metrics, k + "Reports")} for k in _TOKENS}
    else:
        metrics = {}
    report["durationMs"] = {}
    for outcome in ("success", "failed"):
        total = _count(metrics, outcome + "Ms")
        reported = _count(metrics, outcome + "MsReports")
        report["durationMs"][outcome] = {"reported": reported, "total": total,
                                          "mean": total / reported if reported else None}
    if catalog is not None:
        report["preview"] = _preview(row, catalog)
    return report


def command(args):
    if len(args.agent) != 1 or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", args.agent[0]):
        print("Specify exactly one canonical OpenClaw agent ID.", file=sys.stderr)
        return 2
    try:
        data = status(args.agent[0], args.state_dir, args.profile, args.catalog)
    except (OSError, ValueError, RecursionError):
        print("Cannot read OpenClaw state or catalog. Use a JSON array of eligible tool names.",
              file=sys.stderr)
        return 2
    if data is None:
        print("No observations for this agent. Check the gateway state directory and profile.",
              file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(data, indent=2))
        return 0
    print(f"TokenEconomizer -- OpenClaw ({data['agent']})")
    counts = data["tools"]
    print("  tools        " + " ".join(f"{k}={counts[k]}" for k in ("calls", "direct", "dispatch")))
    print("  outcomes     " + " ".join(f"{k}={counts[k]}" for k in
                                      ("ok", "unknown", "invalid", "error", "incomplete")))
    print("  learning     " + " ".join(f"{k}={counts[k]}" for k in
                                      ("repeats", "recoveries", "matches", "learned")))
    if "interventions" in data:
        c = data["interventions"]
        print(f"  hooks        blocked={c['block']} hints={c['hint']} "
              f"deferral proposals={c['defer']} corrections={c['correct']}")
        print(f"  outputs      {data['outputs']}")
        print("  tokens       count (reports with this field / outputs)")
        for key, field in data["tokens"].items():
            coverage = field["reported"]
            amount = f"{field['total']} ({coverage}/{data['outputs']})" if coverage else "unreported"
            print(f"  {key:<12} {amount}")
    else:
        print("  hooks        no intervention or usage reports yet")
    for outcome, field in data["durationMs"].items():
        value = (f"{field['mean']:.1f} ms ({field['reported']} timed runs)"
                 if field["reported"] else "unreported")
        print(f"  {outcome:<12} mean run duration: {value}")
    if "preview" in data:
        preview = data["preview"]
        print(f"  preview      {preview['proposed']} of {preview['eligible']} tools "
              "proposed for deferral. No changes applied.")
        if not preview["enabled"]:
            print("               Tool pruning is off.")
        for name in preview["names"]:
            print(f"               {name}")
    return 0
