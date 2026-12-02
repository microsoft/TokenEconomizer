"""The session ledger: what each session cost, on the experiments' basis, and what the plugin
itself spent.

Cost is `pricing.effective_tokens` -- fresh-input-token equivalents with cached re-reads at their
billed fraction -- plus every mechanism-overhead field `ledger.OVERHEAD_KEYS` names, exactly the
amortized definition the results tables use. One live-only allowance: `pricing.weights_for`
hard-fails on a billed id missing from its table (right for an experiment, where a mispriced row
corrupts a comparison). A user's session must still be recorded, so an unpriced id is priced on
a labelled fallback curve and the record says `priced_by: "fallback"`; Claude ids never need it,
because every `claude-*` id already resolves to the Claude curve.
"""
from .. import ledger, pricing

FALLBACK_WEIGHTS = dict(input=1.0, cache_read=0.10, cache_write=1.25, output=6.0)
UNREADABLE_TRANSCRIPT = "transcript unreadable"
RECOVERED_USAGE = "recovered_usage"


def effective(usage):
    """(effective_tokens, priced_by) for a usage breakdown; (None, "no_usage") without one."""
    if not usage or usage.get("input_tokens") is None:
        return None, "no_usage"
    rec = {k: usage.get(k) for k in ("input_tokens", "cache_read_input_tokens",
                                     "cache_creation_input_tokens", "output_tokens", "model")}
    # The 1-hour share of the cache writes, from a session reader's flat field or from an
    # Anthropic `usage` object as a side call returns it.
    rec["cache_creation_1h_input_tokens"] = pricing.cache_write_1h_tokens(usage)
    try:
        return pricing.effective_tokens(rec), "model"
    except ValueError:
        return pricing.effective_tokens(rec, weights=FALLBACK_WEIGHTS), "fallback"


def overhead_total(overhead):
    return ledger.overhead(overhead or {})


def usage_fields(usage):
    fields = {key: usage.get(key) for key in (
        "model", "requests", "input_tokens", "cache_read_input_tokens",
        "cache_creation_input_tokens", "output_tokens")}
    if usage.get("cache_creation_1h_input_tokens"):
        fields["cache_creation_1h_input_tokens"] = usage["cache_creation_1h_input_tokens"]
    fields["effective_tokens"], fields["priced_by"] = effective(usage)
    return fields


def summarize(records):
    """Aggregate ledger records into the numbers `te status` prints.

    A session imported from the agent's history (`imported: true`) ran before the plugin: it is
    counted on its own (`imported_sessions`) and left out of every other number. Recovered usage
    fills in the original session record for these totals."""
    records = [r for r in records if isinstance(r, dict)]
    imported = [r for r in records if r.get("kind") == "session" and r.get("imported")]
    records = [r for r in records if not r.get("imported")]
    recovered = {r["session_id"]: r["usage"] for r in records
                 if r.get("kind") == RECOVERED_USAGE and r.get("session_id")
                 and isinstance(r.get("usage"), dict)}
    sessions = [dict(r, **recovered.get(r.get("session_id"), {}))
                if r.get("error") == UNREADABLE_TRANSCRIPT else r
                for r in records if r.get("kind") == "session"]
    priced = [r for r in sessions if isinstance(r.get("effective_tokens"), (int, float))]
    exec_total = sum(r["effective_tokens"] for r in priced)
    # `overhead` records are paid calls charged as they happened (the background stuck judge),
    # so a call that outlived its session's fold is still in the account.
    oh_total = sum(overhead_total(r.get("overhead")) for r in records
                   if r.get("kind") in ("session", "overhead"))
    return {
        "sessions": len(sessions),
        "imported_sessions": len(imported),
        "priced_sessions": len(priced),
        # Sessions priced on `FALLBACK_WEIGHTS` because their model is in no price table.
        "fallback_sessions": sum(1 for r in sessions if r.get("priced_by") == "fallback"),
        "effective_tokens": exec_total,
        "overhead_tokens": oh_total,
        "overhead_frac": (oh_total / (exec_total + oh_total)) if (exec_total + oh_total) else 0.0,
        "requests": sum(int(r.get("requests") or 0) for r in sessions),
        "nudges": sum(int(r.get("nudges") or 0) for r in sessions),
        "aborts": sum(int(r.get("aborts") or 0) for r in sessions),
        "turns": sum(int(r.get("turns") or 0) for r in sessions),
        "injected_sessions": sum(1 for r in sessions if r.get("injected_chars")),
    }


def fmt_tokens(n):
    """A token count as a person reads it: 1.2M, 340k, 512."""
    if n is None:
        return "n/a"
    n = float(n)
    units = (("", 1, 0), ("k", 1e3, 1), ("M", 1e6, 1), ("B", 1e9, 1))
    i = max((j for j, (_, div, _) in enumerate(units) if abs(n) >= div), default=0)
    # A figure that rounds up to 1000 of its unit is one of the next: 999,950 is 1.0M, not 1000.0k.
    while i < len(units) - 1 and abs(round(n / units[i][1], units[i][2])) >= 1000:
        i += 1
    unit, div, places = units[i]
    return f"{n / div:.{places}f}{unit}"
