"""DeepSeek Harness (dsh): the export reader, the host adapter, side calls, and the plugin.

The plugin tests load `plugin/dsh/index.js` under Node with a stand-in for dsh's Cordis context
-- the events the plugin subscribes to and the per-agent `systemPrompt` it registers its section
with -- drive whole sessions through it against the real dispatcher, and read back what dsh
would have been handed. They skip where `node` is not on PATH.
"""
import json
import os
import shutil
import subprocess
import sys

import pytest

from tokeneconomizer import trace
from tokeneconomizer.microskills.lifecycle import edited_files
from tokeneconomizer.plugin import accounting, hosts, sidecall

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NODE = shutil.which("node")

FAIL = "python: can't open file 'tests/runtests.py': [Errno 2] No such file or directory"
OK = "Ran 3 tests in 0.01s\nOK"
TEST_CALLS = [("bash", {"command": "python tests/runtests.py"}, FAIL, True, 2),
              ("bash", {"command": "python runtests.py"}, OK, False, 0)]


def _events(prompt, calls, model="deepseek-flash", usage=None):
    """dsh session events (`SessionEvent`, 0.2.2-rc.5) for one prompt and its tool calls."""
    usage = usage or {"inputTokens": 100, "outputTokens": 20, "cacheReadTokens": 900,
                      "cacheWriteTokens": 0}
    evs = [{"type": "request/context", "seq": 0, "time": 0,
            "data": {"provider": "deepseek-official", "model": model}},
           {"type": "user/message", "seq": 1, "time": 1, "data": {
               "id": "u0", "role": "user", "content": [{"type": "text", "text": "AGENTS.md"}],
               "source": {"kind": "agent-instructions"}}},
           {"type": "user/message", "seq": 2, "time": 2, "data": {
               "id": "u1", "role": "user", "content": [{"type": "text", "text": prompt}],
               "source": {"kind": "user"}}}]
    for i, (name, args, result, is_error, _code) in enumerate(calls):
        cid = f"c{i}"
        evs.append({"type": "assistant/message", "seq": len(evs), "time": 3, "data": {
            "turn": 1, "step": i + 1, "usage": usage, "stream": [], "message": {
                "id": f"a{i}", "role": "assistant", "content": [
                    {"type": "text", "text": "running"},
                    {"type": "tool-call", "id": cid, "name": name,
                     "arguments": json.dumps(args)}]}}})
        evs.append({"type": "tool/result", "seq": len(evs), "time": 4, "data": {
            "turn": 1, "step": i + 1, "message": {
                "id": f"r{i}", "role": "tool", "toolCallId": cid, "isError": is_error,
                "content": [{"type": "text", "text": result}]}}})
    evs.append({"type": "assistant/message", "seq": len(evs), "time": 5, "data": {
        "turn": 1, "step": len(calls) + 1, "usage": usage, "stream": [], "message": {
            "id": "af", "role": "assistant", "content": [{"type": "text", "text": "done"}]}}})
    evs.append({"type": "turn/end", "seq": len(evs), "time": 6,
                "data": {"turn": 1, "reason": {"kind": "completed"}}})
    return evs


def _export(tmp_path, sid="session-1", cwd="/work/repo", **kw):
    """An export as the plugin writes it: the header line, then one event per line."""
    path = tmp_path / f"{sid}.jsonl"
    lines = [{"header": {"id": sid, "cwd": cwd}}, *_events("run the tests", TEST_CALLS, **kw)]
    path.write_text("".join(json.dumps(ln) + "\n" for ln in lines))
    return str(path)


# ---- the reader -----------------------------------------------------------------------------
def test_the_export_becomes_a_claude_transcript_with_claude_tool_names(tmp_path):
    out = tmp_path / "trace.jsonl"
    assert trace.dsh_session_to_claude(_export(tmp_path), str(out)) == 2
    lines = [json.loads(ln) for ln in out.read_text().splitlines()]
    # The injected AGENTS.md is not a prompt; the person's message is.
    prompts = [ln for ln in lines if ln["type"] == "user" and isinstance(
        ln["message"]["content"], str)]
    assert [p["message"]["content"] for p in prompts] == ["run the tests"]
    uses = [b for ln in lines if ln["type"] == "assistant"
            for b in ln["message"]["content"] if b["type"] == "tool_use"]
    assert [(u["name"], u["input"]["command"]) for u in uses] == [
        ("Bash", "python tests/runtests.py"), ("Bash", "python runtests.py")]
    results = [b for ln in lines if ln["type"] == "user" and isinstance(
        ln["message"]["content"], list) for b in ln["message"]["content"]]
    assert [(r["tool_use_id"], r["is_error"]) for r in results] == [("c0", True), ("c1", False)]
    first = next(ln for ln in lines if ln["type"] == "assistant")
    assert first["cwd"] == "/work/repo" and first["message"]["model"] == "deepseek-flash"
    calls = trace.load_trajectory(str(out))
    assert [(c[0], c[3]) for c in calls] == [("Bash", False), ("Bash", True)]


def test_every_builtin_tool_has_a_claude_name():
    assert trace.DSH_TOOL_NAMES == {
        "bash": "Bash", "pwsh": "PowerShell", "read": "Read", "write": "Write", "edit": "Edit",
        "glob": "Glob", "grep": "Grep", "web_fetch": "WebFetch", "web_search": "WebSearch",
        "subagent": "Task", "todo_write": "TodoWrite"}


def test_an_apply_patch_call_keeps_every_file_its_patch_touches(tmp_path):
    # dsh 0.3.0's base profile registers `apply_patch` (Codex's patch format); one patch can
    # change several files, and the readers of edited files key on `paths`, as from Codex.
    patch = ("*** Begin Patch\n*** Update File: src/a.py\n@@\n-x\n+y\n"
             "*** Add File: src/b.py\n+z\n*** End Patch")
    calls = [("apply_patch", {"input": patch}, "Done.", False, None)]
    path = tmp_path / "s.jsonl"
    path.write_text("".join(json.dumps(ln) + "\n"
                            for ln in [{"header": {"id": "s"}}, *_events("edit", calls)]))
    out = tmp_path / "trace.jsonl"
    trace.dsh_session_to_claude(str(path), str(out))
    calls = trace.load_trajectory(str(out))
    assert [(c[0], c[1]["path"], c[1]["paths"]) for c in calls] == [
        ("apply_patch", "src/a.py", ["src/a.py", "src/b.py"])]
    triples = [(trace.tool_kind(c[0]), c[1], c[2]) for c in calls]
    assert edited_files(triples) == {"a.py", "b.py"}


# The notice dsh's spill policy appends to a result too long to keep whole (dsh-spill-policy
# `formatSpillNotice`, after a blank line), here with a long Windows temp path.
SPILL = ("\n\n(Omitted 48211 bytes. Full formatted result stored at: C:\\Users\\"
         + "a" * 200 + "\\AppData\\Local\\Temp\\dsh\\spill\\bash.txt. Use read with "
         "offset/limit, or grep this path to search within it.)")


def test_only_an_exit_marker_on_the_last_line_is_a_failed_command(tmp_path):
    calls = [("bash", {"command": "pytest"}, "1 failed\n[exit code: 1]" + SPILL, False, 1),
             ("bash", {"command": "cat log"}, "it said [exit code: 2]\nall good", False, 0),
             ("bash", {"command": "echo"}, "[exit code: 2]", False, 0),
             ("pwsh", {"command": "pytest"}, "(no output)\n[exit code: 1]", False, 1),
             ("bash", {"command": "true"}, "ok\n[exit code: 0]", False, 0)]
    path = tmp_path / "s.jsonl"
    path.write_text("".join(json.dumps(ln) + "\n"
                            for ln in [{"header": {"id": "s"}}, *_events("test", calls)]))
    out = tmp_path / "trace.jsonl"
    trace.dsh_session_to_claude(str(path), str(out))
    # A marker the spill notice follows still counts; one the command printed does not, since
    # dsh renders its own last, after a newline (dsh-shell `parseExitStatus`).
    assert [c[3] for c in trace.load_trajectory(str(out))] == [False, True, True, False, True]


def test_a_pwsh_call_reads_as_a_shell_command(tmp_path):
    path = tmp_path / "s.jsonl"
    calls = [("pwsh", {"command": "python -m pytest -q"}, "1 failed", True, 1)]
    lines = [{"header": {"id": "s", "cwd": "C:/work/repo"}}, *_events("test", calls)]
    path.write_text("".join(json.dumps(ln) + "\n" for ln in lines))
    out = tmp_path / "trace.jsonl"
    assert trace.dsh_session_to_claude(str(path), str(out)) == 1
    calls = trace.load_trajectory(str(out))
    assert [(c[0], c[1].get("command"), c[3]) for c in calls] == [
        ("PowerShell", "python -m pytest -q", False)]


def test_prompt_count_and_usage(tmp_path):
    path = _export(tmp_path)
    assert trace.dsh_prompt_count(path) == 1
    u = trace.dsh_session_usage(path)
    # Three steps; dsh's counts are disjoint, so nothing is subtracted.
    assert u == {"input_tokens": 300, "cache_read_input_tokens": 2700,
                 "cache_creation_input_tokens": 0, "output_tokens": 60, "requests": 3,
                 "model": "deepseek-flash", "by_model": {"deepseek-flash": {
                     "input_tokens": 300, "cache_read_input_tokens": 2700,
                     "cache_creation_input_tokens": 0, "output_tokens": 60}}}
    assert trace.dsh_session_usage(str(tmp_path / "missing.json"))["requests"] == 0
    assert trace.dsh_session_to_claude(str(tmp_path / "missing.json"), str(tmp_path / "o")) \
        is None


def test_reasoning_tokens_are_not_added_to_output(tmp_path):
    path = _export(tmp_path, usage={"inputTokens": 10, "outputTokens": 50,
                                    "reasoningTokens": 40})
    assert trace.dsh_session_usage(path)["output_tokens"] == 150


def test_the_headless_json_reply_is_read():
    stdout = "\n".join(json.dumps(e) for e in [
        {"type": "session", "sessionId": "session-x", "cwd": "/tmp/a"},
        {"type": "status", "phase": "turn_start", "turn": 1},
        {"type": "text", "text": "partial "},
        {"type": "status", "phase": "step_end", "turn": 1, "step": 1,
         "usage": {"inputTokens": 7, "outputTokens": 3, "cacheReadTokens": 1}},
        {"type": "final", "sessionId": "session-x", "reason": {"kind": "completed"},
         "text": "the answer"}]) + "\nnot json\n"
    text, usage, sid, reason = trace.dsh_headless_reply(stdout)
    assert (text, sid, reason) == ("the answer", "session-x", "completed")
    assert usage == {"input_tokens": 7, "cache_read_input_tokens": 1,
                     "cache_creation_input_tokens": 0, "output_tokens": 3}
    assert trace.dsh_headless_reply("")[0] == ""


# ---- the host adapter -------------------------------------------------------------------------
def test_host_maps_dsh_tools_for_the_guard():
    host = hosts.Dsh()
    assert hosts.detect({}, hint="dsh").name == "dsh"
    assert host.prompt_context and host.relays_notices and not host.keeps_start_context
    name, args, text, code = host.tool_call({"tool_name": "bash", "tool_input": {
        "command": "pytest -q"}, "tool_response": {"content": "1 failed", "isError": True,
                                                   "exit_code": 1}})
    assert (name, args["command"], text, code) == ("bash", "pytest -q", "1 failed", 1)
    # Windows: the base profile registers `pwsh` in place of `bash`.
    name, args, text, code = host.tool_call({"tool_name": "pwsh", "tool_input": {
        "command": "pytest -q"}, "tool_response": {"content": "1 failed", "isError": True,
                                                   "exit_code": 1}})
    assert (name, args["command"], text, code) == ("bash", "pytest -q", "1 failed", 1)
    name, args, _t, _c = host.tool_call({"tool_name": "write", "tool_input": {
        "file_path": "/r/a.py", "content": "x"}, "tool_response": {"content": "ok"}})
    assert (name, args["path"]) == ("create", "/r/a.py")
    name, args, _t, _c = host.tool_call({"tool_name": "apply_patch", "tool_input": {
        "input": "*** Begin Patch\n*** Update File: src/b.py\n@@\n-x\n+y\n*** End Patch"},
        "tool_response": {"content": "ok"}})
    assert (name, args["paths"]) == ("edit", ["src/b.py"])
    assert host.turn_key({"prompt_id": "s:2"}) == "s:2"
    assert host.headless({"TE_DSH_MODE": "headless"}) and not host.headless({})
    # The stuck notice says how to stop: the web UI's stop button, Ctrl+C in a headless run.
    assert host.stop_hint(False) == "Click the stop button in the message box to stop it."
    assert host.stop_hint(True) == "Press Ctrl+C to end the run."


def test_host_reads_the_finished_session(tmp_path):
    host = hosts.Dsh()
    path = _export(tmp_path)
    assert host.prompt_count(path) == 1
    out = host.mechanism_trace(path, str(tmp_path))
    assert out and os.path.basename(out) == "dsh_trace.jsonl"
    eff, priced = accounting.effective(host.session_usage(path))
    # deepseek-flash at DeepSeek's ratios: 300 fresh, 2700 cache hits at 0.02x, 60 out at 4x.
    assert priced == "model" and eff == pytest.approx(300 + 2700 * 0.02 + 60 * 4.0)


# ---- a recorded session -------------------------------------------------------------------------
# The plugin's export of a live dsh 0.2.2-rc.5 headless session on Windows (DeepSeek V4.1 Flash
# through an OpenAI-compatible provider), trimmed to the prompt, the first three of its thirteen
# `pwsh` calls with their results, and the final reply; the cwd is replaced.
RECORDED = os.path.join(REPO, "tests", "fixtures", "dsh-0.2.2-rc.5-session.jsonl")


def test_the_reader_reads_a_recorded_session(tmp_path):
    assert trace.dsh_session_header(RECORDED)["cwd"] == "C:\\work\\dsh-live"
    assert trace.dsh_prompt_count(RECORDED) == 1
    out = tmp_path / "trace.jsonl"
    assert trace.dsh_session_to_claude(RECORDED, str(out)) == 3
    calls = trace.load_trajectory(str(out))
    # dsh returns each failing run as a result that is not an error, ending `[exit code: 1]`.
    assert [(c[0], c[1]["command"], c[3]) for c in calls] == [
        ("PowerShell", "python fail.py", False)] * 3
    records = [json.loads(ln) for ln in open(RECORDED, encoding="utf-8")]
    assert not any(r["data"]["message"]["isError"] for r in records
                   if r.get("type") == "tool/result")
    assert all("ConnectionError" in c[2] for c in calls)
    u = trace.dsh_session_usage(RECORDED)
    assert u["requests"] == 4 and u["model"] == "opencode-go/deepseek-v4.1-flash"
    assert u["cache_read_input_tokens"] > 0 and u["input_tokens"] > 0


def test_the_host_reads_a_recorded_session_and_its_calls(tmp_path):
    host = hosts.Dsh()
    assert host.prompt_count(RECORDED) == 1
    assert host.mechanism_trace(RECORDED, str(tmp_path))
    eff, priced = accounting.effective(host.session_usage(RECORDED))
    assert eff and priced == "fallback"
    events = [json.loads(ln) for ln in open(RECORDED, encoding="utf-8")][1:]
    results = {e["data"]["message"]["toolCallId"]: e["data"]["message"]
               for e in events if e["type"] == "tool/result"}
    seen = []
    for e in events:
        if e["type"] != "assistant/message":
            continue
        for b in e["data"]["message"]["content"]:
            if b["type"] != "tool-call":
                continue
            res = results[b["id"]]
            # What the plugin sends for this call (`exit_code` from the pwsh result's value).
            name, args, text, code = host.tool_call({
                "tool_name": b["name"], "tool_input": json.loads(b["arguments"]),
                "tool_response": {"content": res["content"][0]["text"],
                                  "isError": res["isError"], "exit_code": 1}})
            seen.append((name, args["command"], code, "ConnectionError" in text))
    assert seen == [("bash", "python fail.py", 1, True)] * 3


@pytest.mark.skipif(not NODE, reason="needs node")
def test_the_plugin_writes_a_recorded_session_back_as_it_was(tmp_path):
    state, repo = tmp_path / "state", tmp_path / "repo"
    repo.mkdir()
    lines = open(RECORDED, encoding="utf-8").read().splitlines()
    sid = json.loads(lines[0])["header"]["id"]
    _drive(tmp_path, state, repo, sid, events=[json.loads(ln) for ln in lines[1:]])
    written = (state / "dsh-sessions" / f"{sid}.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(ln) for ln in written[1:]] == [json.loads(ln) for ln in lines[1:]]


# ---- side calls -------------------------------------------------------------------------------
def test_side_calls_are_off_unless_the_person_enables_them(tmp_path, monkeypatch):
    from tokeneconomizer.plugin.config import load_config
    cfg = load_config(str(tmp_path), env={})
    monkeypatch.delenv("TE_DSH_SIDECALL", raising=False)
    assert sidecall.dsh_enabled({}) is False
    assert sidecall.runner_for("dsh", cfg) is None
    monkeypatch.setenv("TE_DSH_SIDECALL", "1")
    assert callable(sidecall.runner_for("dsh", cfg))
    assert sidecall.call_name("dsh") == "dsh --profile headless"


def test_a_side_call_disables_every_tool_row_and_reads_the_reply(monkeypatch):
    overlay = sidecall.dsh_overlay()
    for row in ("tool-bash", "tool-fs", "tool-web", "tool-subagent", "mcp-resources"):
        assert f"- id: {row}\n  disabled: true\n" in overlay
    assert "tool-executor-native" not in overlay and "agent-default-model" not in overlay
    assert "- id: session-title-llm\n  disabled: true\n" in overlay
    assert ('- id: agent-default-model\n  config:\n    provider: "openrouter"\n'
            '    model: "deepseek-v4"\n') in sidecall.dsh_overlay("openrouter/deepseek-v4")
    # A model id with slashes of its own keeps them: the provider is the first segment.
    assert ('    provider: "magpie"\n    model: "opencode-go/deepseek-v4.1-flash"\n'
            in sidecall.dsh_overlay("magpie/opencode-go/deepseek-v4.1-flash"))
    assert sidecall.dsh_model("deepseek-pro") == ("deepseek-official", "deepseek-pro")

    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"], seen["kw"] = cmd, kw
        seen["overlay"] = open(cmd[cmd.index("--patch") + 1], encoding="utf-8").read()
        out = "\n".join(json.dumps(e) for e in [
            {"type": "status", "phase": "step_end", "usage": {"inputTokens": 5,
                                                              "outputTokens": 2}},
            {"type": "final", "sessionId": "s", "reason": {"kind": "completed"},
             "text": "ok"}])
        return subprocess.CompletedProcess(cmd, 0, out, "")

    monkeypatch.setattr(sidecall.subprocess, "run", fake_run)
    monkeypatch.setattr(sidecall, "program", lambda cli: [cli])
    text, eff = sidecall.dsh_call("the prompt")
    assert text == "ok" and eff
    seen_usage = {}
    monkeypatch.setattr(sidecall.accounting, "effective",
                        lambda u: (seen_usage.update(u), (1.0, "fallback"))[1])
    sidecall.dsh_call("the prompt", model="magpie/opencode-go/deepseek-v4.1-flash")
    assert seen_usage["model"] == "opencode-go/deepseek-v4.1-flash"
    assert seen["cmd"][:3] == ["dsh", "--profile", "headless"] and seen["cmd"][-4:] == [
        "--permission-mode", "read-only", "--json", "-"]
    assert seen["kw"]["input"] == "the prompt" and seen["kw"]["env"]["TE_SIDECALL"] == "1"
    assert "- id: tool-bash\n  disabled: true" in seen["overlay"]


# ---- the plugin under Node --------------------------------------------------------------------
# dsh's plugin context, as far as the plugin reads it: `ctx.on` for its events, and per agent a
# session (header) and an agent-scoped `ctx.inject(['systemPrompt'], fn)`. One session per run:
# created, the spec's events committed (`session/event`), one prompt per turn, the turn's tool
# calls, idle, disposed.
HARNESS = r'''
import * as plugin from %s
const spec = JSON.parse(process.env.TE_HARNESS_SPEC)
const handlers = {}
const ctx = { on: (ev, fn) => { (handlers[ev] ??= []).push(fn) }, logger: { info() {} } }
plugin.apply(ctx)
const result = { sections: [] }
const agent = {
  session: {
    id: spec.sid,
    header: { id: spec.sid, cwd: spec.cwd, delegationDepth: spec.depth ?? 0 },
  },
  ctx: { inject: (deps, fn) => fn({ systemPrompt: { section: (s) => result.sections.push(s) } }) },
}
const emit = async (ev, ...args) => { for (const fn of handlers[ev] ?? []) await fn(...args) }
const waterfall = async (ev, args, last) => {
  const fns = handlers[ev] ?? []
  const run = (i) => i < fns.length ? fns[i](...args, () => run(i + 1)) : Promise.resolve(last)
  return run(0)
}
await emit('agent/created', { agent, source: 'startup' })
result.sectionText = result.sections.map((s) => s.text()).join('\n')
const prompt = { id: 'u1', role: 'user', content: [{ type: 'text', text: spec.prompt }],
                 source: { kind: 'user' } }
for (const e of spec.events) await emit('session/event', agent.session, e)
// Events of other sessions: a subagent's, under its own header.
for (const [header, e] of spec.foreign ?? []) await emit('session/event', { id: header.id, header }, e)
result.preStep = []
result.tools = []
// `overlap`: dsh does not await `agent/status` listeners, so the next prompt starts while the
// last turn's Stop hook still runs.
const idle = []
for (const turn of spec.turns) {
  const step = await waterfall('agent/pre-step', [{ agent, messages: [prompt], turn: 1, step: 1 }],
                               { kind: 'enter', messages: [prompt] })
  result.preStep.push(...step.messages.slice(1).map((m) => ({ source: m.source.kind,
                                                               text: m.content[0].text })))
  for (const c of turn) {
    const exec = { callId: c.id, name: c.name, arguments: c.args, agent }
    const res = { isError: c.isError, content: [{ type: 'text', text: c.result }],
                  value: { kind: 'foreground', exitCode: c.exitCode } }
    const d = await waterfall('tools/post-execute', [exec, res], { kind: 'accept' })
    result.tools.push(d.content ? d.content.map((b) => b.text) : null)
  }
  await emit('session/event', agent.session, { type: 'turn/end',
                                              data: { turn: 1, reason: { kind: spec.reason } } })
  const stop = emit('agent/status', { agent, status: 'idle' })
  if (spec.overlap) idle.push(stop)
  else await stop
}
await Promise.all(idle)
await emit('agent/disposed', { agent })
console.log(JSON.stringify(result))
'''


def _drive(tmp_path, state, repo, sid, extra_env=None, depth=0, turns=(TEST_CALLS,),
           events=None, reason="completed", overlap=False, foreign=()):
    """One session through the plugin: a prompt-turn per entry of `turns`, each its calls,
    ending with `reason`. `events` are the session events dsh commits (by default one prompt
    and `TEST_CALLS`), `foreign` (header, event) pairs of other sessions."""
    spec = {"sid": sid, "cwd": str(repo), "prompt": "run the tests", "depth": depth,
            "reason": reason, "overlap": overlap, "foreign": list(foreign),
            "events": _events("run the tests", TEST_CALLS) if events is None else events,
            "turns": [[{"id": f"c{i}", "name": n, "args": a, "result": r, "isError": e,
                        "exitCode": x} for i, (n, a, r, e, x) in enumerate(t)] for t in turns]}
    harness = tmp_path / "harness.mjs"
    from pathlib import Path
    harness.write_text(HARNESS % json.dumps(Path(REPO, "plugin", "dsh", "index.js").as_uri()),
                       encoding="utf-8")
    env = dict(os.environ, TE_HARNESS_SPEC=json.dumps(spec), TE_PYTHON=sys.executable,
               TE_CORE_PATH=REPO, TOKENECONOMIZER_HOME=str(state), TE_FOLD_SYNC="1",
               TE_MICROSKILLS="envfacts", TE_TOOLPRUNE="off", TE_DSH_MODE="interactive")
    for k in ("TE_DISABLE", "TE_SIDECALL"):
        env.pop(k, None)
    env.update(extra_env or {})
    out = subprocess.run([NODE, str(harness)], capture_output=True, text=True, env=env,
                         cwd=str(repo), timeout=300)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout.strip().splitlines()[-1])


@pytest.mark.skipif(not NODE, reason="needs node")
def test_the_plugin_folds_sessions_and_puts_the_learned_fact_in_its_section(tmp_path):
    state, repo = tmp_path / "state", tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "runtests.py").write_text("print('OK')\n")
    for i in range(5):
        r = _drive(tmp_path, state, repo, f"session-{i}")
        assert r["tools"] == [None, None]          # no redirect for a loop that recovered
    exported = state / "dsh-sessions" / "session-0.jsonl"
    assert json.loads(exported.read_text().splitlines()[0])["header"]["id"] == "session-0"
    r = _drive(tmp_path, state, repo, "session-5")
    assert len(r["sections"]) == 1
    section = r["sections"][0]
    assert section["name"] == "tokeneconomizer" and section["interpolate"] is False
    # dsh-system-prompt 0.2.2-rc.5: WEB_SURFACE is 10100, DEPLOYMENT_PERSONA_SUFFIX 10200.
    assert 10100 < section["order"] < 10200
    assert "`python runtests.py" in r["sectionText"]


@pytest.mark.skipif(not NODE, reason="needs node")
def test_the_export_keeps_only_what_the_reader_uses(tmp_path):
    state, repo = tmp_path / "state", tmp_path / "repo"
    repo.mkdir()
    evs = _events("run the tests", TEST_CALLS)
    for e in evs:
        if e["type"] == "assistant/message":
            e["data"]["stream"] = [{"t": 1, "delta": "x" * 50}]
            e["data"]["message"]["content"].insert(0, {"type": "reasoning", "text": "hmm"})
        if e["type"] in ("user/message", "assistant/message", "tool/result"):
            e["surfaceOp"] = "append"
    header = {"type": "request/header", "data": {"header": {
        "config": {"model": "deepseek-pro"}, "tools": [{"name": "bash", "schema": {}}]}}}
    replaced = dict(evs[4], surfaceOp={"op": "replace", "startSeq": 4, "endSeq": 5})
    _drive(tmp_path, state, repo, "session-x", events=[header, *evs, evs[0], replaced])
    lines = (state / "dsh-sessions" / "session-x.jsonl").read_text().splitlines()
    recs = [json.loads(ln) for ln in lines]
    assert recs[0] == {"header": {"id": "session-x", "cwd": str(repo)}}
    kinds = [r["type"] for r in recs[1:]]
    # The injected AGENTS.md, the repeated model and the compaction copy are not written.
    assert kinds == ["request/context", "request/context", "user/message"] + [
        "assistant/message", "tool/result"] * 2 + ["assistant/message"]
    assert [r["data"]["model"] for r in recs[1:3]] == ["deepseek-pro", "deepseek-flash"]
    for r in recs[1:]:
        if r["type"] == "assistant/message":
            assert "stream" not in r["data"]
            assert {b["type"] for b in r["data"]["message"]["content"]} <= {"text", "tool-call"}
    assert trace.dsh_prompt_count(str(state / "dsh-sessions" / "session-x.jsonl")) == 1


@pytest.mark.skipif(not NODE, reason="needs node")
def test_a_redirect_is_appended_to_the_tool_result_the_model_reads(tmp_path):
    state, repo = tmp_path / "state", tmp_path / "repo"
    repo.mkdir()
    fail = "FAILED tests/test_a.py::test_x - AssertionError: assert 1 == 2"
    green = [("read", {"file_path": "/r/a.py"}, "ok", False, None)] * 8
    stuck = [("edit", {"file_path": "/r/pkg/a.py", "old_string": "x", "new_string": "y"},
              "ok", False, None) if k % 2 == 0 else
             ("bash", {"command": "pytest -q"}, fail, True, 1) for k in range(40)]
    r = _drive(tmp_path, state, repo, "session-g", extra_env={"TE_LOOPGUARD": "nudge"},
               turns=[green] * 5 + [stuck])
    rewritten = [t for t in r["tools"] if t]
    assert rewritten, "no redirect reached a tool result"
    original, *added = rewritten[0]
    assert original in (fail, "ok") and any("Process check (automated)" in a for a in added)


@pytest.mark.skipif(not NODE, reason="needs node")
def test_the_plugin_does_nothing_for_subagents_or_under_te_disable(tmp_path):
    state, repo = tmp_path / "state", tmp_path / "repo"
    repo.mkdir()
    r = _drive(tmp_path, state, repo, "session-sub", depth=1)
    assert r["sections"] == [] and r["preStep"] == []
    assert not (state / "dsh-sessions").exists()
    r = _drive(tmp_path, state, repo, "session-off", extra_env={"TE_SIDECALL": "1"})
    assert r["sections"] == [] and r["tools"] == [None, None]
    assert not (state / "dsh-sessions").exists()


@pytest.mark.skipif(not NODE, reason="needs node")
def test_a_resumed_session_keeps_counting_its_prompts(tmp_path):
    state, repo = tmp_path / "state", tmp_path / "repo"
    repo.mkdir()
    _drive(tmp_path, state, repo, "session-r")
    # Reopened: dsh does not publish the restored events again, so only the export counts.
    _drive(tmp_path, state, repo, "session-r", events=[])
    s = json.loads(next(state.glob("repos/*/dsh/sessions/session-r.json")).read_text())
    assert s["source"] == "resume"
    assert [t["turn_key"] for t in s["turns"]] == ["session-r:1", "session-r:2"]


def test_the_plugin_package_mounts_one_row():
    pkg = json.load(open(os.path.join(REPO, "plugin", "dsh", "package.json")))
    assert pkg["name"] == "tokeneconomizer-dsh" and pkg["type"] == "module"
    assert pkg["dsh"]["bundle"]["patch"] == "./cordis.patch.yml"
    assert "dependencies" not in pkg and "peerDependencies" not in pkg
    patch = open(os.path.join(REPO, "plugin", "dsh", "cordis.patch.yml")).read()
    assert "name: tokeneconomizer-dsh" in patch and "id: tokeneconomizer" in patch


# ---- review round 3 ----------------------------------------------------------------------------
def _session_state(state, sid):
    return json.loads(next(state.glob(f"repos/*/dsh/sessions/{sid}.json")).read_text())


def test_a_failed_command_still_reads_as_failed_after_a_redirect(tmp_path):
    nudge = "Process check (automated): " + "x" * 480
    calls = [("bash", {"command": "pytest -q"}, "1 failed\n[exit code: 1]", False, 1),
             ("read", {"file_path": "/r/log.txt"}, "last line\n[exit code: 1]", False, None)]
    evs = _events("test", calls)
    for e in evs:
        if e["type"] == "tool/result" and e["data"]["message"]["toolCallId"] == "c0":
            e["data"]["message"]["content"].append({"type": "text", "text": nudge})
    path = tmp_path / "s.jsonl"
    path.write_text("".join(json.dumps(ln) + "\n" for ln in [{"header": {"id": "s"}}, *evs]))
    out = tmp_path / "trace.jsonl"
    trace.dsh_session_to_claude(str(path), str(out))
    results = [b for ln in out.read_text().splitlines() for b in json.loads(ln)["message"][
        "content"] if isinstance(b, dict) and b.get("type") == "tool_result"]
    # The shell's own block decides; a file that ends in the marker is not a failed command.
    assert [(r["tool_use_id"], r["is_error"]) for r in results] == [("c0", True), ("c1", False)]


def test_only_a_completed_turn_is_a_normal_stop():
    host = hosts.Dsh()
    assert host.stopped_normally({"reason": "completed"})
    for reason in ("aborted", "error", "max-tokens", ""):
        assert not host.stopped_normally({"reason": reason})


def test_usage_counts_attempts_and_subagents_by_model(tmp_path):
    u = {"inputTokens": 10, "outputTokens": 2, "cacheReadTokens": 0}
    recs = [{"header": {"id": "s"}},
            {"type": "request/context", "data": {"model": "flash"}},
            {"type": "assistant/attempt", "data": {"usage": u}},
            {"type": "assistant/message", "data": {"usage": u, "message": {"content": []}}},
            {"type": "usage", "data": {"usage": u, "model": "pro", "subagent": True}}]
    path = tmp_path / "s.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in recs))
    out = trace.dsh_session_usage(str(path))
    assert out["requests"] == 3 and out["input_tokens"] == 30 and out["model"] == "flash"
    assert {m: p["input_tokens"] for m, p in out["by_model"].items()} == {"flash": 20, "pro": 10}


@pytest.mark.skipif(not NODE, reason="needs node")
def test_the_root_export_takes_retried_attempts_and_subagent_usage(tmp_path):
    state, repo = tmp_path / "state", tmp_path / "repo"
    repo.mkdir()
    u = {"inputTokens": 7, "outputTokens": 1}
    stream = [{"type": "text-chunks", "time0": 0, "index": 0, "dt": [], "texts": []},
              {"type": "chunk", "time": 1, "chunk": {"type": "usage", "usage": u}}]
    child = {"id": "child", "origin": "subagent", "parentSession": "session-a",
             "delegationDepth": 1}
    grandchild = {"id": "grand", "origin": "subagent", "parentSession": "child",
                  "delegationDepth": 2}
    reply = {"type": "assistant/message", "data": {"usage": u, "stream": [], "message": {
        "id": "m", "content": [{"type": "text", "text": "done"}],
        "source": {"kind": "model", "provider": "p", "model": "deepseek-pro"}}}}
    attempt = {"type": "assistant/attempt", "data": {"turn": 1, "step": 1, "stream": stream}}
    _drive(tmp_path, state, repo, "session-a",
           events=[attempt, *_events("run the tests", TEST_CALLS)],
           foreign=[(child, reply), (grandchild, reply), (child, attempt)])
    path = state / "dsh-sessions" / "session-a.jsonl"
    kinds = [json.loads(ln).get("type") for ln in path.read_text().splitlines()[1:]]
    assert kinds.count("assistant/attempt") == 1 and kinds.count("usage") == 3
    assert not (state / "dsh-sessions" / "child.jsonl").exists()
    out = trace.dsh_session_usage(str(path))
    assert out["requests"] == 3 + 1 + 3
    assert out["by_model"]["deepseek-pro"]["input_tokens"] == 14


@pytest.mark.skipif(not NODE, reason="needs node")
def test_compactions_and_a_subagents_attempts_are_counted_by_their_own_model(tmp_path):
    state, repo = tmp_path / "state", tmp_path / "repo"
    repo.mkdir()
    # dsh-compaction-basic's record of a compaction: its summarizing request's usage is here
    # and nowhere else.
    u = {"inputTokens": 50000, "outputTokens": 800}
    summary = {"type": "compaction/summary", "data": {
        "compactionId": "k1", "summary": "(summary)", "shadowedRange": {"start": 1, "end": 9},
        "shadowedSeqs": [1, 2], "shadowedTokenCount": 50000, "provider": "deepseek-official",
        "model": "deepseek-flash", "usage": u}}
    small = {"inputTokens": 7, "outputTokens": 1}
    attempt = {"type": "assistant/attempt", "data": {"turn": 1, "step": 1, "stream": [
        {"type": "chunk", "time": 1, "chunk": {"type": "usage", "usage": small}}]}}
    child = {"id": "child", "origin": "subagent", "parentSession": "session-k",
             "delegationDepth": 1}
    _drive(tmp_path, state, repo, "session-k",
           events=[*_events("run the tests", TEST_CALLS), summary],
           foreign=[(child, {"type": "request/context", "data": {"model": "deepseek-v4-pro"}}),
                    (child, attempt), (child, summary)])
    path = state / "dsh-sessions" / "session-k.jsonl"
    recs = [json.loads(ln) for ln in path.read_text().splitlines()[1:]]
    assert [r["data"] for r in recs if r["type"] == "usage"] == [
        {"usage": u, "compaction": True, "model": "deepseek-flash"},
        # The subagent's retried request names no model; it ran on the subagent's own.
        {"usage": small, "subagent": True, "model": "deepseek-v4-pro"},
        {"usage": u, "subagent": True, "compaction": True, "model": "deepseek-flash"}]
    out = trace.dsh_session_usage(str(path))
    assert out["requests"] == 3 + 1 + 2
    assert {m: p["input_tokens"] for m, p in out["by_model"].items()} == {
        "deepseek-flash": 300 + 2 * 50000, "deepseek-v4-pro": 7}
    # Both are DeepSeek's own ids, so the session is priced by its models, not the fallback.
    assert accounting.effective(out)[1] == "model"


@pytest.mark.skipif(not NODE, reason="needs node")
def test_a_headless_session_ends_when_dsh_disposes_it_not_at_its_first_idle(tmp_path):
    state, repo = tmp_path / "state", tmp_path / "repo"
    repo.mkdir()
    _drive(tmp_path, state, repo, "session-h", extra_env={"TE_DSH_MODE": "headless"},
           turns=[TEST_CALLS, TEST_CALLS])
    s = _session_state(state, "session-h")
    assert s["end_reason"] == "disposed"
    assert [(t["turn_key"], t["tool_calls"]) for t in s["turns"]] == [
        ("session-h:1", 2), ("session-h:2", 2)]


@pytest.mark.skipif(not NODE, reason="needs node")
def test_a_prompt_during_the_last_stop_keeps_its_turn_key(tmp_path):
    state, repo = tmp_path / "state", tmp_path / "repo"
    repo.mkdir()
    _drive(tmp_path, state, repo, "session-o", turns=[TEST_CALLS, TEST_CALLS], overlap=True)
    s = _session_state(state, "session-o")
    # The second turn closes at its own Stop, not as a turn left open at SessionEnd.
    assert [(t["turn_key"], t["tool_calls"], t["resolved_proxy"]) for t in s["turns"]] == [
        ("session-o:1", 2, True), ("session-o:2", 2, True)]


@pytest.mark.skipif(not NODE, reason="needs node")
def test_a_stopped_turn_does_not_count_as_resolved(tmp_path):
    state, repo = tmp_path / "state", tmp_path / "repo"
    repo.mkdir()
    _drive(tmp_path, state, repo, "session-s", reason="aborted")
    assert [t["resolved_proxy"] for t in _session_state(state, "session-s")["turns"]] == [False]
    _drive(tmp_path, state, repo, "session-c")
    assert [t["resolved_proxy"] for t in _session_state(state, "session-c")["turns"]] == [True]


# The raw `session/event` payloads of one live dsh 0.3.0-rc.2 headless run on Windows (DeepSeek
# V4.1 Flash through an OpenAI-compatible provider), each with its session's header: a failing
# `pwsh` command and a subagent that read a file. Trimmed: injected context, reasoning and
# non-ASCII reply text read "(trimmed)", a request header keeps only its model, an assistant
# stream only its usage chunk; paths are replaced. Through `slimEvent` and the reader, so a
# change in dsh's own format shows here.
RAW = os.path.join(REPO, "tests", "fixtures", "dsh-0.3.0-rc.2-events.jsonl")


@pytest.mark.skipif(not NODE, reason="needs node")
def test_raw_dsh_events_go_through_the_plugin_and_the_reader(tmp_path):
    state, repo = tmp_path / "state", tmp_path / "repo"
    repo.mkdir()
    pairs = [json.loads(ln) for ln in open(RAW, encoding="utf-8")]
    root = next(p["header"]["id"] for p in pairs if not p["header"].get("origin"))
    _drive(tmp_path, state, repo, root, events=[], turns=(),
           foreign=[(p["header"], p["event"]) for p in pairs])
    path = str(state / "dsh-sessions" / f"{root}.jsonl")
    assert sorted(os.listdir(state / "dsh-sessions")) == [f"{root}.jsonl"]
    assert trace.dsh_session_header(path)["cwd"] == "C:\\work\\dsh-live"
    assert trace.dsh_prompt_count(path) == 1
    out = tmp_path / "trace.jsonl"
    trace.dsh_session_to_claude(path, str(out))
    results = {b["tool_use_id"]: b["is_error"] for ln in out.read_text().splitlines()
               for b in json.loads(ln)["message"]["content"]
               if isinstance(b, dict) and b.get("type") == "tool_result"}
    uses = [(b["name"], b["id"]) for ln in out.read_text().splitlines()
            if json.loads(ln)["type"] == "assistant"
            for b in json.loads(ln)["message"]["content"] if b["type"] == "tool_use"]
    # Only the top-level session's calls; the failing command reads as failed.
    assert [(n, results[i]) for n, i in uses] == [
        ("skill", False), ("PowerShell", True), ("Task", False), ("wait_agent", False)]
    u = trace.dsh_session_usage(path)
    model = "opencode-go/deepseek-v4.1-flash"
    # Five steps of its own and four of the subagent's.
    assert u["requests"] == 5 + 4 and u["model"] == model
    assert list(u["by_model"]) == [model]
    assert u["by_model"][model]["input_tokens"] == u["input_tokens"] > 0

