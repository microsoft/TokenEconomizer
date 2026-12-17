"""Render OpenClaw's existing observations against the current agent's public tools."""
import hashlib
import json
import re
from collections import Counter

from ..microskills.envfacts import EnvFact, EnvFactsDistiller
from ..microskills.lifecycle import Lifecycle

_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")
_FIELD = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}")


def evidence(source, runs):
    """Replay the observer's bounded confirmations. A run counts at most once."""
    life = Lifecycle(source, high=False, drift=False)
    for i in range(len(set(runs))):
        life.update(i, "confirm", fired=True, exercised=True, files=[])
    return life


def tool_id(name):
    """Match the native observer's grouping. A double underscore alone proves no source."""
    server, _, tool = name.partition("__")
    return f"mcp:{server}:{name}" if server and tool else name


def _digest(value):
    # The host uses JSON.stringify. The accepted identifiers are ASCII.
    return hashlib.sha256(json.dumps(value, separators=(",", ":")).encode()).hexdigest()


class _ToolFacts(EnvFactsDistiller):
    header = "# Tool usage learned from earlier runs"


class _ToolFact(EnvFact):
    def claim(self):
        name = self.params["name"]
        if self.family == "unknown":
            if self.params["id"] != name:
                return f"The full MCP identifier for `{name}` is `{self.params['id']}`."
            return f"Lookups for `{name}` failed repeatedly. Check its current tool identifier."
        fields = self.params["fields"]
        if fields:
            names = ", ".join(f"`{field}`" for field in fields)
            return f"Successful calls to `{name}` used the fields {names}."
        return f"Arguments to `{name}` were repeatedly rejected. Check its current input schema."


def render(agent, event, cfg):
    """Resolve labels just for this render. Never write them to the observer's store."""
    catalog = event.get("catalog")
    if not isinstance(catalog, list):
        return ""
    counts = Counter(n.lower() for n in catalog if isinstance(n, str))
    ids = {}
    for name in catalog:
        if not isinstance(name, str) or not _NAME.fullmatch(name) or counts[name.lower()] != 1:
            continue
        # Same normalization as observation() in the native adapter.
        ids[name] = tool_id(name)

    labels = {}
    candidates = event.get("candidates")
    for candidate in candidates if isinstance(candidates, list) else ():
        if not isinstance(candidate, dict):
            continue
        name, fields = candidate.get("name"), candidate.get("fields")
        if (isinstance(name, str) and name in ids and isinstance(fields, list)
                and 0 < len(fields) <= 16
                and all(isinstance(f, str) and _FIELD.fullmatch(f) for f in fields)
                and len(set(fields)) == len(fields)):
            fields = sorted(fields)
            labels[name, _digest([ids[name], fields])] = fields

    facts = _ToolFacts(event["scope"], max_facts=cfg.microskills_max_facts,
                       max_tokens=cfg.microskills_max_tokens)
    for name, resolved in sorted(ids.items()):
        tool = agent.get("tools", {}).get(_digest(resolved), {})
        patterns = tool.get("patterns", [])
        for p in patterns:
            kind, source = p["failure"]
            if (kind not in ("unknown", "invalid") or not p["ready"] or event["run"] in p["runs"]
                    or source == p["target"]):
                continue
            # A different recovery of the same rejection leaves the target ambiguous.
            if any(q["failure"] == p["failure"] and q["target"] != p["target"] for q in patterns):
                continue
            fid = f"{name}:{kind}"
            fields = labels.get((name, p["target"]))
            if fid in facts.facts and not fields:
                continue
            identifier = resolved if p.get("verified_mcp") else name
            fact = _ToolFact(fid, kind, False, {"name": name, "id": identifier, "fields": fields})
            fact.life = evidence(source, p["runs"])
            facts.facts[fid] = fact
    return facts.render()
