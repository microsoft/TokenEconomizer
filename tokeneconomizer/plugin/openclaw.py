"""Learn corrections from reduced OpenClaw hook events, without reading chat logs."""
import os
import re

from ..microskills import Lifecycle
from .config import load_config
from .paths import state_root
from .store import Store


def dispatch(event, env):
    """The native hook supplies only digests and an operation, never tool payloads."""
    scope, shape, run = (event.get(k, "") for k in ("scope", "shape", "run"))
    if not all(re.fullmatch("[0-9a-f]{64}", s) for s in (scope, shape, run)):
        return {}
    root = state_root(env)
    if not load_config(root, env=env).enabled:
        return {"disabled": True}
    store = Store(os.path.join(root, "openclaw"))
    op = event.get("op")
    with store.locked(timeout=0.25) as locked:
        if not locked:
            return {}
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
