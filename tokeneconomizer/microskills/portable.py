"""The subset of environment facts one checkout can share with another.

Version 1 names a test runner by its existing FormRepair id and repeats its meaning in
explicit fields. Both sides of the repair come from a finite vocabulary. Even a relative
path, command option or environment name from a transcript can hold private data, so
there is no arbitrary string field.
"""
from .envfacts import EnvFact, lint_ok, repair_claim


_REPAIRS = {
    "pytest": ("python -m pytest", "python3 -m pytest", "uv run pytest",
               "poetry run pytest", "pipenv run pytest", ".venv/bin/pytest"),
    "python -m pytest": ("python3 -m pytest", "uv run pytest", "poetry run pytest"),
    "tox": ("python -m tox", "python3 -m tox", "uv run tox"),
    "nox": ("python -m nox", "python3 -m nox", "uv run nox"),
    "jest": ("node_modules/.bin/jest", "./node_modules/.bin/jest"),
    "vitest": ("node_modules/.bin/vitest", "./node_modules/.bin/vitest"),
    "rspec": ("bundle exec rspec",),
    "phpunit": ("vendor/bin/phpunit",),
}
_FORMS = {f"form_repair:run_tests:{a}": a for a in _REPAIRS}


def _allowed(fid, record):
    return (fid in _FORMS and isinstance(record, dict)
            and set(record) == {"family", "intent", "failing_form", "working_form", "error"}
            and record["family"] == "form_repair"
            and record["intent"] == "run_tests"
            and record["failing_form"] == _FORMS[fid]
            and record["working_form"] in _REPAIRS[_FORMS[fid]]
            and record["error"] in ("command_missing", "module_missing"))


def validate(doc):
    """Reject the whole file on an unknown schema, id, parameter or value."""
    if (not isinstance(doc, dict) or set(doc) != {"version", "facts"}
            or type(doc["version"]) is not int or doc["version"] != 1
            or not isinstance(doc["facts"], dict)
            or not all(_allowed(k, v) for k, v in doc["facts"].items())):
        raise ValueError("expected a version 1 facts.json with supported test runner repairs")
    return doc["facts"]


def selected(layer):
    """Only repairs that pass the local firing, lint and size gates."""
    layer.render()
    records = {}
    for fid in layer.injected_ids():
        f = layer.facts[fid]
        if f.family != "form_repair" or f.params.get("intent") != "run_tests":
            continue
        record = {"family": "form_repair", "intent": "run_tests",
                  "failing_form": f.params["a"], "working_form": f.working_form(),
                  "error": f._best("error_counts")}
        if _allowed(fid, record) and f.params["a"] == _FORMS[fid]:
            records[fid] = record
    return records


def seed(layer, records):
    """A seed nominates a repair. Only local sessions can give it evidence."""
    added = []
    for fid, record in records.items():
        if fid in layer.facts or fid in layer.forgotten:
            continue
        a, b = record["failing_form"], record["working_form"]
        if not lint_ok(repair_claim(a, b, record["error"])):
            raise ValueError("a portable repair failed the environment fact lint")
        layer.facts[fid] = EnvFact(fid, "form_repair", high=False, params={
            "intent": "run_tests", "a": a, "source": "portable",
            "suggested": b, "b_counts": {}, "error_counts": {record["error"]: 0}})
        added.append(fid)
    return added
