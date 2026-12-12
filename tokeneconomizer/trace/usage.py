"""A session's token usage split by the model that served it, shared by the session readers."""

FIELDS = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens",
          "output_tokens")


def split_by_model(rows, fields):
    """{model: {field: total}} over usage rows that each name their `model` (None when the row
    names none), so `plugin.accounting.effective` can price each model's tokens by that model."""
    out = {}
    for row in rows:
        part = out.setdefault(row.get("model") or None, dict.fromkeys(fields, 0))
        for k in fields:
            part[k] += int(row.get(k) or 0)
    return out
