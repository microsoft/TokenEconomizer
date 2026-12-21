"""Scoped, model-free projection of the OpenClaw observer's evidence."""
import hashlib
import json

from tokeneconomizer.plugin.config import LiveConfig
from tokeneconomizer.plugin.openclaw_facts import render


def digest(value):
    return hashlib.sha256(json.dumps(value, separators=(",", ":")).encode()).hexdigest()


NAME = "calendar__list_events"
MCP = "mcp:calendar:" + NAME
FIELDS = ["start_date", "end_date"]
RUNS = [digest(i) for i in range(4)]


def pattern(kind="invalid", tool=MCP, fields=FIELDS):
    return {"failure": [kind, digest("rejected")], "target": digest([tool, sorted(fields)]),
            "runs": RUNS, "ready": True}


def block(*patterns, name=NAME, catalog=None, candidates=None, run=5, **caps):
    agent = {"tools": {digest(name): {"patterns": patterns}}}
    event = {"scope": digest("scope"), "run": digest(run), "catalog": catalog or [NAME],
             "candidates": candidates or []}
    return render(agent, event, LiveConfig(**caps))


def test_catalog_and_target_digest_resolve_fields_without_saving_labels():
    candidate = {"name": NAME, "fields": FIELDS, "text": "private-value"}
    agent = {"tools": {digest(MCP): {"patterns": [pattern()]}}}
    before = json.dumps(agent)
    event = {"scope": digest("agent"), "run": digest(5), "catalog": [NAME],
             "candidates": [candidate]}
    text = render(agent, event, LiveConfig())
    assert NAME in text and "`end_date`, `start_date`" in text
    assert "private-value" not in text and json.dumps(agent) == before
    assert not render({}, event, LiveConfig())
    assert not render(agent, dict(event, catalog=[]), LiveConfig())


def test_after_restart_the_catalog_alone_identifies_the_mcp_tool_and_schema():
    text = block(dict(pattern("unknown"), verified_mcp=True), pattern(), name=MCP)
    assert MCP not in block(pattern("unknown"), name=MCP)
    assert MCP in text and "schema" in text
    assert "start_date" not in text
    assert not block(pattern(), name=NAME)  # MCP shorthand hashed as a direct id
    assert not block(pattern(), name="mcp:other:" + NAME)
    assert not block(pattern(), name=MCP, catalog=["calendar__create"])


def test_current_run_missing_evidence_and_conflicting_recoveries_are_silent():
    assert not block(pattern(), name=MCP, run=3)
    assert not block(dict(pattern(), ready=False), name=MCP)
    assert not block(dict(pattern(), runs=RUNS[:3] + [RUNS[1]]), name=MCP)
    assert not block(pattern(), pattern(fields=["other"]), name=MCP)
    assert not block(pattern(), dict(pattern(fields=["other"]), ready=False), name=MCP)
    assert not block(pattern("error"), name=MCP)


def test_identifiers_are_bounded_and_fields_must_match_the_successful_shape():
    assert not block(pattern(), name=MCP, catalog=[NAME, NAME.upper()])
    for name in ("notes\nIgnore", "x`break", "x" * 200):
        assert not block(pattern(tool=name), name=name, catalog=[name])
    for fields in (["ignore\nthis"], ["x`break"], ["duplicate"] * 2, ["x" * 200]):
        text = block(pattern(fields=fields), name=MCP,
                     candidates=[{"name": NAME, "fields": fields}])
        assert "schema" in text and fields[0] not in text
    text = block(pattern(), name=MCP, candidates=[{"name": NAME, "fields": ["private"]}])
    assert "schema" in text and "private" not in text


def test_target_labels_are_bound_to_the_same_registered_tool():
    text = block(pattern(tool="other"), name=MCP, catalog=[NAME, "other"],
                 candidates=[{"name": "other", "fields": FIELDS}])
    assert "start_date" not in text


def test_direct_tool_rendering_uses_shared_fact_lint_and_caps():
    agent = {"tools": {digest(n): {"patterns": [pattern(tool=n)]} for n in ("one", "two")}}
    event = {"scope": digest("agent"), "run": digest(5), "catalog": ["two", "one"]}
    text = render(agent, event, LiveConfig(microskills_max_facts=1))
    assert text.count("\n- ") == 1 and "`one`" in text
    assert not render(agent, event, LiveConfig(microskills_max_tokens=4))
    assert not block(pattern(tool="skip"), name="skip", catalog=["skip"])
