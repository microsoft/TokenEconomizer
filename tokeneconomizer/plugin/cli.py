"""`te` -- inspect and steer what TokenEconomizer does in your sessions.

    te status                         what it has learned for this repository, and what it did
    te status --explain               explain the current settings and saved learning state
    te microskills                    the facts it injects, and the ones still forming
    te microskills forget ID ...      stop injecting the facts with these ids (as listed by
                                      `te microskills`); they are not learned again
                                      under that id or from the same evidence
    te microskills unforget ID ...    bring forgotten facts back, as they were
    te toolprune show                 the proposed deny list, and the evidence behind it
    te toolprune apply [ITEM ...]     write the proposal (or the named items) to the repository's
                                      settings: tools (Claude Code), capabilities (Codex) or
                                      MCP servers (Copilot)
    te toolprune restore [ITEM ...]   remove entries this plugin added
    te toolprune refresh-catalog      record the tool list a fresh session loads (Claude, Copilot)
    te toolprune measure              measure the request with and without the proposal
    te toolprune apply-pending        write a pending `auto` deny list once the repository has
                                      been idle long enough (the fold starts it, detached)
    te config show                    each mechanism on or off, its settings, the guard's thresholds
    te config set KEY=VALUE ...       e.g. `loopguard=off`, `microskills=on`,
                                      `loopguard.min_turns=12` (this repository; `--global` for
                                      every repository)
    te config unset KEY ...           back to the next source down (the global file, then default)
    te repomap [show | refresh]       the repository map (`repomap=on`): what is cached, or
                                      make it now
    te history import [--dry-run]     fold this repository's sessions from before the plugin,
                                      from the agent's own logs (no model calls,
                                      no deny list written; only before any session is folded;
                                      with `history_import=on`, the first session start runs
                                      it by itself)
    te history [import --status]      what that import did here
    te repos                          every repository with state here: how it was identified,
                                      its agents and sessions, the checkouts seen, and the
                                      tools left out of each one's settings
    te repos migrate                  send state recorded under earlier keys where it belongs
                                      now (runs by itself, once, after an upgrade)
    te repos merge KEY [INTO]         merge the state directory KEY into INTO (default: this
                                      repository's), for state whose checkouts are gone
    te doctor                         check the installation
    te update                         pull the clone this plugin is installed from, refusing
                                      dirty or non-Git installs; refreshes the installed
                                      launchers and reports old and new commits
    te feedback                       feedback for the authors, with a summary of what it did
                                      here (counts only): in a terminal, three questions, then
                                      sent if you choose Share; `--send --useful ANSWER
                                      [--comment-stdin]` sends without asking; otherwise a link
                                      to the form with everything filled in
    te --host copilot probe           real Copilot sessions in a throwaway repository: does a
                                      learned fact change what the model does, and what does the
                                      deny list save (makes model calls; see plugin/probe.py)

`te facts` and `te untool` are the earlier names of `microskills` and `toolprune`, and still work.
`--cwd` picks the repository (default: the current directory) and `--host` the agent
(claude | codex | copilot | pi; default: `TE_HOST`, else the agent whose shell runs `te`, else
claude).
"""
import argparse
import glob
import json
import os
import shlex
import sys
import textwrap
import time

from .. import loopguard
from . import (accounting, denylist, feedback, fold, history, hosts, paths, repomap, repos,
               sidecall, toolcheck)
from .config import canonical, unset_config, write_config
from .context import LiveContext
from .paths import state_root


def _ctx(args, env=None, session_id=None):
    host = hosts.HOSTS[args.host]()
    return LiveContext.build(host, args.cwd, env, session_id=session_id)


def _unwritable(path):
    """Why the plugin cannot write its state at `path`, or None when it can. A command that
    changes something checks first: a sandboxed agent (Codex's default sandbox makes everything
    outside the workspace read-only) must not get half a change -- a deny list written to the
    repository's settings, and no record that the plugin added it, which `restore` needs."""
    probe = os.path.join(path, f".write-test-{os.getpid()}")
    try:
        os.makedirs(path, exist_ok=True)
        open(probe, "w", encoding="utf-8").close()
        os.remove(probe)
        return None
    except OSError as e:
        return e.strerror or str(e)


def _refuse_unwritable(path):
    """Print why a change cannot be made here, and return the exit code; 0 when it can."""
    why = _unwritable(path)
    if why is None:
        return 0
    print(f"not changed: TokenEconomizer cannot write its state in {path} ({why}). Inside a "
          f"sandboxed agent, run this command with permission to write outside the workspace "
          f"(Codex asks you to approve it), or run it from a terminal as "
          f"`~/.tokeneconomizer/bin/te {' '.join(sys.argv[1:]) or '...'}`.")
    return 1


def _session_ctx(args, session_id):
    """The context of a recorded session: the repository it is pinned to, when that repository
    holds its record (a fold handed off at SessionEnd), else the one `--cwd` names. Only a
    session's own hooks pin it; this never does."""
    ctx = _ctx(args)
    if session_id and repos.pinned(ctx.root, ctx.host.name, session_id) is not None:
        pinned = _ctx(args, session_id=session_id)
        if os.path.exists(pinned.store.path("sessions", f"{session_id}.json")):
            return pinned
    return ctx


def _session_note(ctx, env=None):
    """A line when this command runs inside an agent session recorded under another repository
    (the one it started in), else None."""
    env = os.environ if env is None else env
    sid = ctx.host.env_session_id(env)
    pin = repos.pinned(ctx.root, ctx.host.name, sid) if sid else None
    if pin is None or pin.key == ctx.repo.key:
        return None
    return (f"this {ctx.host.name} session started in {pin.root} and is recorded under "
            f"{pin.label} (`te --cwd {pin.root} status`)")


# ---- status / microskills ------------------------------------------------------------------
def _status_explanations(ctx, inj, unt, tracker, applied):
    """Describe the latest saved state, never infer why a past turn did not intervene.

    This deliberately reuses the CLI snapshots, not mechanism internals or fresh model calls.
    The detailed commands already show individual facts and tool evidence.
    """
    cfg = ctx.config
    if not cfg.enabled:
        return {"plugin": "plugin is disabled; hooks record nothing"}
    notes = {}
    if cfg.shadow:
        notes["plugin"] = "shadow mode: new decisions are recorded, not applied"
    host = ctx.host.name
    facts_detail = "see microskills with the same --host/--cwd"
    tools_detail = "see toolprune with the same --host/--cwd"
    paused = sidecall.paused(host, ctx.root)

    if cfg.microskills == "off":
        notes["microskills"] = "off; cached facts are not injected"
    elif inj.get("rendered"):
        notes["microskills"] = ("cached facts present; injection suppressed in shadow mode"
                                if cfg.shadow else "cached facts are available for session start")
        if "distiller" in cfg.microskills and paused:
            notes["microskills"] += "; model proposer paused"
    elif "distiller" in cfg.microskills and paused:
        notes["microskills"] = f"model proposer paused after a sign-in failure; {facts_detail}"
    elif not inj:
        notes["microskills"] = "no learning snapshot recorded for this agent/repository yet"
    else:
        facts = inj.get("facts")
        if not isinstance(facts, dict):
            why = "no fact details recorded in the last learning snapshot"
        else:
            # Metadata is not a fact, and an unfamiliar state is not evidence of zero facts.
            rows = [v for k, v in facts.items()
                    if k not in ("_profile", "_vocab", "_task", "_extractors")]
            states = ("CANDIDATE", "ACTIVE", "RETIRED")
            if any(not isinstance(v, dict) or v.get("state") not in states for v in rows):
                why = "fact lifecycle details unavailable in the last learning snapshot"
            elif rows:
                counts = [sum(v["state"] == state for v in rows) for state in states]
                why = (f"{counts[0]} candidate, {counts[1]} active, "
                       f"{counts[2]} retired; no facts rendered")
            else:
                why = "no facts tracked in the last learning snapshot"
        notes["microskills"] = f"{why}; {facts_detail}"

    if not denylist.supports(host):
        notes["toolprune"] = f"tool pruning is not available on {host}"
    elif cfg.toolprune == "off":
        notes["toolprune"] = "off; previously applied rules are not restored automatically"
    else:
        proposal = _proposal(ctx, unt)
        held = unt.get("auto_pending")
        pending = held.get("items") if isinstance(held, dict) else None
        pending = pending if isinstance(pending, list) else []
        if proposal:
            if cfg.shadow:
                why = "proposal recorded in shadow mode"
            elif cfg.toolprune == "propose":
                why = "proposal awaiting approval"
            elif unt.get("auto_apply_refused"):
                why = "automatic apply was refused"
            elif any(t in proposal for t in pending):
                why = "proposal held for the idle wait"
            else:
                why = "unapplied proposal recorded"
        elif applied:
            why = "deny rules recorded as applied for this checkout"
        elif not unt:
            why = "no tool-usage snapshot recorded for this agent/repository yet"
        else:
            # A zero proposal can mean used/protected/kept items, not just too little evidence.
            why = "no eligible proposal recorded"
        notes["toolprune"] = f"{why}; {tools_detail}"

    if cfg.loopguard == "off":
        notes["loopguard"] = "off"
    elif tracker.envelope is None:
        notes["loopguard"] = (f"learning baseline: {len(tracker.resolved_turns)}/"
                              f"{tracker.min_samples} ended-green turns")
    elif paused:
        notes["loopguard"] = "judge calls paused after a sign-in failure; backstop remains active"
    else:
        notes["loopguard"] = "baseline ready; per-turn reasons cannot be inferred from these totals"
    return notes


def cmd_status(args):
    ctx = _ctx(args)
    cfg = ctx.config
    out = {"repo": ctx.repo.label, "repo_root": ctx.repo.root, "repo_key": ctx.repo.key,
           "identified_by": ctx.repo.how, "host": ctx.host.name,
           "state": ctx.store.base, "config": cfg.as_dict(), "warnings": cfg.warnings,
           "session_note": _session_note(ctx)}
    inj = ctx.store.read("injection.json") or {}
    unt = ctx.store.read("untool.json") or {}
    env_tracker = loopguard.load_envelope(ctx.store, cfg.loopguard_aggr,
                                          cfg.loopguard_thresholds)
    ledger = accounting.summarize(ctx.store.read_lines("ledger.jsonl"))
    # Sessions imported from the agent's history are counted apart from the plugin's own.
    inj_imported = int(inj.get("imported_sessions", 0) or 0)
    inj_routed = int(inj.get("routed_sessions", 0) or 0)
    unt_imported = int(unt.get("imported_sessions", 0) or 0)
    out.update({
        "microskills": {"profile": cfg.microskills,
                        "injected_lines": sum(1 for ln in (inj.get("rendered") or "").splitlines()
                                              if ln.startswith("- ")),
                        "sessions_folded": int(inj.get("sessions", 0) or 0) - inj_imported,
                        "imported_sessions": inj_imported,
                        "routed_sessions": inj_routed},
        "toolprune": {"mode": cfg.toolprune,
                      "sessions": int(unt.get("sessions", 0) or 0) - unt_imported,
                      "prompts": (int(unt.get("prompts", 0) or 0)
                                  - int(unt.get("imported_prompts", 0) or 0)),
                      "imported_sessions": unt_imported,
                      "imported_prompts": int(unt.get("imported_prompts", 0) or 0),
                      "catalog_source": unt.get("catalog_source"),
                      "proposal": unt.get("proposal", []),
                      "applied": denylist.applied_for(ctx.store, ctx.repo.root,
                                                      ctx.host.name)},
        "loopguard": {"mode": cfg.loopguard, "envelope": env_tracker.envelope,
                      "ended_green_turns": len(env_tracker.resolved_turns)},
        "history": history.summary(ctx),
        "ledger": ledger})
    if getattr(args, "explain", False):
        out["explanations"] = _status_explanations(ctx, inj, unt, env_tracker,
                                                 out["toolprune"]["applied"])
    if args.json:
        print(json.dumps(out, indent=2, default=str))
        return 0
    print(f"TokenEconomizer -- {out['repo']} ({ctx.host.name})")
    print(f"  repository   {ctx.repo.root}, {repos.describe(ctx.repo)}")
    print(f"  state        {out['state']}")
    print(f"  config       microskills={cfg.microskills} toolprune={cfg.toolprune} "
          f"loopguard={cfg.loopguard} repomap={cfg.repomap} mode={cfg.mode} "
          f"shadow={cfg.shadow}")
    if cfg.repomap != "off":
        rm = repomap.read_state(ctx)
        why = rm.get("error") or "made after the first session"
        print("  repomap      " + (f"{rm.get('chars', 0) // 4} tokens cached for "
                                    f"{(rm.get('commit') or '?')[:10]}" if rm.get("map") else
                                    f"none yet ({why})"))
    for w in cfg.warnings:
        print(f"  warning      {w}")
    if out["session_note"]:
        print(f"  note         {out['session_note']}")
    def earlier(n):
        return f" (+{n} from earlier history)" if n else ""
    print(f"  sessions     {ledger['sessions']} folded{earlier(ledger['imported_sessions'])}, "
          f"{accounting.fmt_tokens(ledger['effective_tokens'])} effective tokens, plugin "
          f"overhead {accounting.fmt_tokens(ledger['overhead_tokens'])} "
          f"({ledger['overhead_frac']:.1%})")
    if ledger["fallback_sessions"]:
        print(f"  pricing      {ledger['fallback_sessions']} of {ledger['priced_sessions']} "
              "priced sessions use the fallback curve (model not in the price table), so the "
              "total is approximate")
    hist = history.describe(out["history"], ctx.host.name)
    if hist:
        print(f"  history      {hist}")
    i = out["microskills"]
    print(f"  microskills  {i['injected_lines']} fact(s) injected at session start "
          f"({i['sessions_folded']} sessions learned from"
          + (f", +{i['imported_sessions']} from earlier history" if i["imported_sessions"]
             else "")
          + (f", +{inj_routed} launched elsewhere" if inj_routed else "") + ")")
    u = out["toolprune"]
    if not denylist.supports(ctx.host.name):
        print("  toolprune    not available on this host")
    else:
        src = u["catalog_source"] or "none yet"
        print(f"  toolprune    {u['sessions']} sessions ({u['prompts']} prompts) observed"
              + (f" (+{u['imported_sessions']} from earlier history, {u['imported_prompts']} "
                 f"prompts)" if u["imported_sessions"] else "")
              + f", catalog: {src}; "
              f"proposed {denylist.unit(ctx.host.name, plural=True)}: "
              f"{', '.join(u['proposal']) or '-'}; applied: {', '.join(u['applied']) or '-'}")
    sp = out["loopguard"]
    env_s = f"{sp['envelope']:.0f} tool calls" if sp["envelope"] else "not learned yet"
    print(f"  loopguard    envelope {env_s} ({sp['ended_green_turns']} ended-green turns); "
          f"{ledger['nudges']} redirect(s), {ledger['aborts']} still-stuck notice(s) over "
          f"{ledger['turns']} turns")
    for name, why in out.get("explanations", {}).items():
        print(f"  explain      {name}: {why}")
    if cfg.feedback != "off":
        cmd = hosts.command_name(ctx.host.name, "feedback")
        print(f"  feedback     tell us how it went: `{cmd}` asks three quick questions and "
              f"sends nothing unless you choose Share")
    return 0


def cmd_microskills(args):
    if args.action in ("forget", "unforget"):
        return _microskills_forget(args)
    if args.ids:
        print(f"`microskills {args.action}` takes no ids; did you mean `microskills forget "
              f"{' '.join(args.ids)}`?")
        return 2
    ctx = _ctx(args)
    inj = ctx.store.read("injection.json") or {}
    if ctx.config.microskills == "off":
        print(f"micro-skills is off here (the default). `config set microskills=on` turns it on: "
              f"facts are then learned from finished sessions, and a model proposes more every "
              f"{ctx.config.microskills_propose_every} sessions, through this agent")
        if not inj:
            return 0
    text = inj.get("rendered") or ""
    print(text.rstrip() or "(nothing injected yet: no fact has cleared its firing gate)")
    facts = inj.get("facts") or {}
    rows = [(k, v) for k, v in facts.items() if isinstance(v, dict) and "state" in v]
    if rows:
        print("\nfacts tracked:")
        for k, v in sorted(rows):
            print(f"  {v.get('state', '?'):9s} fire={v.get('fire', '?'):>5s} "
                  f"{'INJECTED' if v.get('inject') else '        '} {k}")
    from tokeneconomizer.microskills import forgotten_facts
    gone = forgotten_facts(ctx.repo.label, os.path.join(ctx.store.base, "mechanisms"))
    if gone:
        print("\nforgotten (`microskills unforget ID` brings one back):")
        for k, claim in sorted(gone.items()):
            print(f"  {k}" + (f"  ({_short(claim)})" if claim else ""))
    return 0


def _short(text, n=80):
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[:n - 1] + "\u2026"


def _microskills_forget(args):
    from tokeneconomizer.microskills.lifecycle import NO_RECORD
    undo = args.action == "unforget"
    if not args.ids:
        print(f"`microskills {args.action}` needs the id of at least one fact; "
              f"`microskills` lists them")
        return 2
    ctx = _ctx(args)
    refused = _refuse_unwritable(ctx.root)
    if refused:
        return refused
    try:
        done = fold.forget_microskills(ctx, args.ids, undo=undo)
    except KeyError as e:
        unknown = e.args[0] if e.args and isinstance(e.args[0], list) else list(e.args)
        print(f"not changed: no learned fact here has the id {', '.join(unknown)} "
              f"({ctx.host.name}, {ctx.repo.label}); `microskills` lists the ids")
        return 1
    except fold.Busy as e:
        print(f"not changed: {e}; try again in a moment")
        return 1
    for fid, changed, claim in done:
        if changed == NO_RECORD:
            print(f"no longer forgotten, but nothing to bring back: {fid} had no saved record; "
                  f"a later fold may learn it again")
            continue
        what = (("brought back" if changed else "not forgotten, nothing to bring back") if undo
                else ("forgotten" if changed else "already forgotten"))
        print(f"{what}: {fid}" + (f"  ({_short(claim)})" if claim else ""))
    if any(changed for _, changed, _ in done):
        print("from the next session, " + (
            "these facts are kept and injected under the same rules as any other fact" if undo
            else "these facts are not injected, and are not learned again under the same id "
                 "or from the same evidence "
                 "(`microskills unforget ID` undoes this)"))
    return 0


# ---- toolprune -----------------------------------------------------------------------------
def _toolprune_show(ctx, unt):
    host = ctx.host.name
    print(f"sessions observed: {unt.get('sessions', 0)} ({unt.get('prompts', 0)} prompts)  "
          f"catalog: {unt.get('catalog_source') or 'none yet'}")
    print(f"applied ({denylist.unit(host, plural=True)} this plugin added to "
          f"{denylist.settings_path(ctx.repo.root, host)}): "
          f"{', '.join(denylist.applied_for(ctx.store, ctx.repo.root, host)) or '-'}")
    print(f"proposed: {', '.join(_proposal(ctx, unt)) or '-'}")
    if unt.get("imported_sessions"):
        print(f"of which {unt['imported_sessions']} from before the plugin "
              f"({unt.get('imported_prompts', 0)} prompts), read from the agent's history")
    waiting = [t for t in unt.get("needs_apply") or [] if t in _proposal(ctx, unt)]
    if waiting and ctx.config.toolprune == "auto":
        print(f"waiting for `toolprune apply`: {', '.join(waiting)} (the evidence for them "
              f"includes sessions from before the plugin, so `auto` does not write them)")
    pending = [t for t in (unt.get("auto_pending") or {}).get("items") or []
               if t in _proposal(ctx, unt)]
    if pending and ctx.config.toolprune == "auto":
        print(f"pending: written once this repository's sessions have been idle "
              f"{ctx.config.toolprune_quiet_minutes} minutes, so that no conversation you "
              f"resume re-reads its cached prompt (`toolprune apply` writes it now)")
    kept = denylist.kept_for(ctx.store, ctx.repo.root, host)
    if kept:
        print(f"kept, as you gave them back (`toolprune apply NAME` removes one again): "
              f"{', '.join(kept)}")
    if host == "codex":
        caps = unt.get("capabilities") or {}
        if caps:
            print("capabilities (removable from a project's .codex/config.toml):")
            for c, e in sorted(caps.items()):
                print(f"  {c:14s} loaded in {e['loaded_sessions']:3d} sessions "
                      f"({e.get('loaded_prompts', e['loaded_sessions']):3d} prompts), unused in "
                      f"{e['unused_sessions']:3d}{'  USED (kept)' if e['used'] else ''}")
        trusted = denylist.codex_project_trusted(ctx.repo.root)
        if trusted is False:
            print("note: Codex reads a project's .codex/config.toml only in a TRUSTED project; "
                  "trust this one in Codex first, or an applied proposal does nothing.")
        return 0
    if host == "copilot":
        servers = unt.get("servers") or {}
        if servers:
            print("MCP servers (Copilot can only remove a whole server):")
            for name, e in sorted(servers.items()):
                state = ("USED (kept)" if e["used"] else
                         f"unused for {e.get('unused_sessions', 0)} sessions "
                         f"({e.get('unused_prompts', 0)} prompts)")
                print(f"  {name:24s} {e['tools']:3d} tools, {state}")
    streaks = unt.get("streaks") or {}
    if streaks and host == "claude":
        cfg = ctx.config
        prompts = unt.get("prompt_streaks") or {}
        print(f"how long each tool has gone unused (a tool never used is left out after "
              f"{cfg.toolprune_evidence} prompts over {cfg.toolprune_min_sessions}+ sessions, "
              f"or after {cfg.toolprune_sessions} sessions):")
        for t, n in sorted(streaks.items(), key=lambda kv: (-kv[1], -prompts.get(kv[0], 0)))[:30]:
            used = "used" if t in set(unt.get("used_tools", [])) else ""
            print(f"  {n:4d} sessions {prompts.get(t, n):5d} prompts  {t} {used}")
    if not unt.get("catalog_source") or unt.get("catalog_source") == "observed":
        if os.path.exists(os.path.join(ctx.root, "hosts", host, "catalog.json")):
            # Recorded, but a repository reads the catalog when its next session is folded.
            print("note: the catalog `toolprune refresh-catalog` recorded joins this repository's "
                  "evidence from its next session.")
        else:
            print(f"note: without `te --host {host} toolprune refresh-catalog` only "
                  + ("deferred and observed" if host == "claude" else "observed")
                  + " tools are known, which leaves the always-loaded tools out of the evidence.")
    return 0


def _wait_and_apply(args):
    """`toolprune apply-pending`, which the fold leaves running, detached: wait until the pending
    `auto` deny list can be written without costing a warm prompt cache (`fold.apply_pending`),
    looking again as sessions come and go, then write it. One waiter per repository and agent:
    a second finds the first one's heartbeat fresh and leaves."""
    ctx = _ctx(args)
    beat = ctx.store.path("toolprune-waiter")
    try:
        if time.time() - os.path.getmtime(beat) < 2 * fold.WAITER_POLL_S:
            return 0
    except OSError:
        pass
    ctx.store.ensure()
    with open(beat, "w", encoding="utf-8") as fh:
        fh.write(str(os.getpid()))
    try:
        while True:
            wait = fold.apply_pending(ctx)
            if wait is None:
                return 0
            time.sleep(min(max(wait, 1.0), fold.WAITER_POLL_S))
            os.utime(beat)
            ctx = _ctx(args)            # the settings may have changed meanwhile
    finally:
        try:
            os.remove(beat)
        except OSError:
            pass


def _proposal(ctx, unt):
    """The proposal, less what this checkout already applied or gave back: the clones of one
    repository share its evidence, and one of them may have applied the list before another."""
    mine = set(denylist.applied_for(ctx.store, ctx.repo.root, ctx.host.name))
    mine |= set(denylist.kept_for(ctx.store, ctx.repo.root, ctx.host.name))
    return fold.unprotected(ctx, [t for t in unt.get("proposal", []) if t not in mine])


def cmd_toolprune(args):
    ctx = _ctx(args)
    host = ctx.host.name
    if not denylist.supports(host):
        print(f"tool pruning is not available on {host} (it declares only a handful of tools)")
        return 1
    unt = ctx.store.read("untool.json") or {}
    action = args.action
    if action == "show":
        return _toolprune_show(ctx, unt)
    if action in ("apply", "restore") and _refuse_unwritable(ctx.store.base):
        return 1
    if action == "apply":
        tools = args.tools or _proposal(ctx, unt)
        if not tools:
            print("nothing to apply")
            return 0
        if host == "codex":
            bad = [t for t in tools if t not in denylist.CODEX_TOGGLES]
            if bad:
                print(f"not a removable Codex capability: {', '.join(bad)} (choose from "
                      f"{', '.join(denylist.CODEX_LIVE_CAPABILITIES)})")
                return 2
        try:
            added = denylist.apply(ctx.repo.root, tools, ctx.store, host=host)
        except RuntimeError as e:
            print(f"not applied: {e}")
            return 1
        # Named by the person: no longer one they gave back, whatever `restore` said before.
        denylist.set_kept(ctx.store, ctx.repo.root, host, remove=tools)
        print(f"added: {', '.join(added) or '(already present)'}\n"
              f"in {denylist.settings_path(ctx.repo.root, host)} -- takes effect from the next "
              f"session.")
        if host == "copilot" and added:
            if denylist.copilot_folder_trusted(ctx.repo.root) is False:
                print("warning: Copilot reads a repository's .github/copilot settings only in a "
                      "trusted folder, and this one is not. Trust it (Copilot asks when you "
                      "start it here), or the change does nothing.")
            left = toolcheck.verify_copilot(ctx.repo.root,
                                            denylist.applied_for(ctx.store, ctx.repo.root, host))
            if left is not None:
                print("checked with a local capture: " + ", ".join(
                    f"{k} {'removed' if not v else f'still loaded ({v} tools)'}"
                    for k, v in sorted(left.items())))
        if host == "codex" and added:
            if denylist.codex_project_trusted(ctx.repo.root) is False:
                print("warning: this project is not trusted in Codex, which ignores a "
                      "project's .codex/config.toml until it is. Trust it (Codex asks when "
                      "you start it here), or the change does nothing.")
            state = toolcheck.verify_codex(ctx.repo.root,
                                           denylist.applied_for(ctx.store, ctx.repo.root, host))
            if state:
                print("codex features list: " + ", ".join(
                    f"{k}={'on' if v else 'off'}" for k, v in sorted(state.items())))
        return 0
    if action == "restore":
        try:
            removed = denylist.restore(ctx.repo.root, ctx.store, args.tools or None, host=host)
        except RuntimeError as e:
            print(f"not restored: {e}")
            return 1
        # Given back by the person: `toolprune: auto` must not take them away again at the next
        # fold, and a proposal does not ask for them again.
        denylist.set_kept(ctx.store, ctx.repo.root, host, add=removed)
        print(f"removed: {', '.join(removed) or '-'} (from the next session)"
              + (f"; kept from now on (`toolprune apply {removed[0]}` removes one again)"
                 if removed else ""))
        return 0
    if action == "apply-pending":
        return _wait_and_apply(args)
    if action == "refresh-catalog":
        if host == "codex":
            print("Codex needs no catalog: its removable capabilities are a fixed set "
                  f"({', '.join(denylist.CODEX_LIVE_CAPABILITIES)}), read from each session.")
            return 0
        path, tools = toolcheck.refresh_catalog(state_root(), host=host)
        print(f"{len(tools)} tools recorded in {path}:\n  " + ", ".join(tools))
        return 0
    if action == "measure":
        tools = args.tools or _proposal(ctx, unt) or denylist.applied_for(
            ctx.store, ctx.repo.root, host)
        if not tools:
            print("no proposal to measure")
            return 1
        try:
            res = toolcheck.measure(tools, host=host)
        except RuntimeError as e:
            print(f"not measured: {e}")
            return 1
        print(json.dumps(res, indent=2))
        return 0
    return 2


# ---- repomap ------------------------------------------------------------------------------
def cmd_repomap(args):
    ctx = _ctx(args)
    if args.action == "refresh":
        st = repomap.refresh(ctx)
    else:
        st = repomap.read_state(ctx)
    if not st.get("map"):
        print(f"no map cached for {ctx.repo.label}" + (f": {st['error']}" if st.get("error")
                                                      else ""))
        if ctx.config.repomap == "off":
            print("the map is off; turn it on with `te config set repomap=on`")
        return 1 if args.action == "refresh" else 0
    current = st.get("commit") == repomap.head_commit(ctx.repo.root)
    print(f"{ctx.repo.label}: ~{st['chars'] // 4} tokens (budget {st.get('tokens_budget')}), "
          f"commit {(st.get('commit') or '?')[:10]}{'' if current else ' (an older commit)'}, "
          f"made in {st.get('secs')}s with {st.get('python')}")
    if st.get("error"):
        print(f"last refresh failed: {st['error']}")
    print(repomap.HEADER + st["map"][:2000] + ("\n..." if len(st["map"]) > 2000 else ""))
    return 0


def _rtk_hook():
    """Where rtk's PreToolUse hook is registered for Claude Code or Copilot, if anywhere."""
    found = []
    for path in (os.path.expanduser("~/.claude/settings.json"),
                 *glob.glob(os.path.expanduser("~/.copilot/hooks/*.json"))):
        try:
            if "rtk" in open(path, encoding="utf-8").read():
                found.append(path)
        except OSError:
            pass
    return found


# ---- feedback ------------------------------------------------------------------------------
def _choose(prompt, choices):
    """One answer from a person at a terminal: a key of `choices`, or None for none."""
    keys = list(choices)
    for i, k in enumerate(keys, 1):
        print(f"  {i}) {choices[k]}")
    try:
        got = input(prompt).strip()
    except EOFError:
        return None
    return keys[int(got) - 1] if got.isdigit() and 1 <= int(got) <= len(keys) else None


def _feedback_questions():
    """The agent's three questions, asked in the terminal: (share, useful, comment)."""
    share = _choose("Share this summary, with your answers, with the TokenEconomizer authors? ",
                    {"share": "Share", "later": "Not now", "never": "Don't ask again"})
    if share != "share":
        return share, None, None
    print()
    useful = _choose("Is TokenEconomizer genuinely useful? ", feedback.USEFUL)
    try:
        comment = input(f"\n{feedback.COMMENT_Q}\n(Enter for none) ").strip()
    except EOFError:
        comment = ""
    return share, useful, comment or None


def cmd_feedback(args):
    ctx = _ctx(args)
    fields = feedback.summary(ctx)
    line = feedback.summary_line(fields)
    useful, send = args.useful, args.send
    comment = (sys.stdin.read().strip() or None) if args.comment_stdin else None
    asked = (not args.json and not useful and not send and not args.comment_stdin
             and sys.stdin.isatty() and sys.stdout.isatty())
    if not args.json:
        print("TokenEconomizer feedback, with this summary of what the plugin did in this\n"
              "repository: counts only, no repository name, path, command, fact or tool name.\n")
        print(textwrap.fill(line, width=96, initial_indent="  ", subsequent_indent="  ",
                            break_on_hyphens=False) + "\n")
    if asked:                            # a person at a terminal: the agent's questions, here
        share, useful, comment = _feedback_questions()
        if share == "never":
            write_config(os.path.join(ctx.root, "config.json"), {"feedback": "off"})
            print("\nThe plugin will not ask again (feedback=off, in every repository).")
            return 0
        if share != "share" or not useful:
            print("\nNothing sent.")
            return 0
        send = True
    url = feedback.form_url(line, useful, comment)
    sent, why = feedback.send(line, useful, comment) if send and useful else (False, "")
    if send and not useful:
        why = "--send needs --useful"
    opened = False if sent or args.json or args.no_open else feedback.open_in_browser(url)
    # Given, so the plugin stops asking: once sent, or once a person has the form open to
    # submit (asked for, or opened after a failed send). Reading the summary as JSON, or a send
    # that failed with only a link printed, gives nothing: the answers never arrived.
    if sent or (not args.json and (opened or not send)):
        try:
            feedback.record_given(ctx.root)
        except OSError:
            pass    # a read-only state root (Codex's sandbox): the answers matter, not the record
    if args.json:
        print(json.dumps({"summary": line, "fields": fields, "useful": useful,
                          "comment": comment, "sent": sent, "url": url}, indent=2))
        return 0 if sent or not send else 1
    if sent:
        print("Sent to the TokenEconomizer authors" + (f", with your answer \""
              f"{feedback.USEFUL[useful]}\"" if useful else "")
              + (" and your comment" if comment else "") + ". Thank you.")
        return 0
    if send:
        print(f"Not sent ({why}). The form, with your answers filled in, to submit yourself:")
    elif useful:
        print(f"Your answer, filled in too: {feedback.USEFUL[useful]}. Nothing is sent unless "
              f"you submit the form:")
    else:
        print("Nothing is sent unless you submit the form. Edit or delete anything there:")
    print(("(opened in your browser)\n" if opened else "") + url)
    return 1 if send else 0


# ---- config / doctor / fold ----------------------------------------------------------------
def _config_view(cfg):
    """The settings as a person reads them: each mechanism on or off, its settings, and the
    guard's thresholds with the numbers a `loopguard.<name>` setting would replace."""
    d = cfg.as_dict()
    pinned = d.pop("loopguard_thresholds")
    return {
        "enabled": d.pop("enabled"),
        "microskills": {"state": "off" if cfg.microskills == "off" else "on",
                        "microskills": d.pop("microskills"),
                        "microskills_repo_scope": d.pop("microskills_repo_scope"),
                        "microskills_max_facts": d.pop("microskills_max_facts"),
                        "microskills_max_tokens": d.pop("microskills_max_tokens"),
                        "microskills_propose_every": d.pop("microskills_propose_every")},
        "toolprune": {"state": "off" if cfg.toolprune == "off" else "on",
                      "toolprune": d.pop("toolprune"),
                      "toolprune_evidence": d.pop("toolprune_evidence"),
                      "toolprune_min_sessions": d.pop("toolprune_min_sessions"),
                      "toolprune_sessions": d.pop("toolprune_sessions"),
                      "toolprune_quiet_minutes": d.pop("toolprune_quiet_minutes"),
                      "toolprune_protect": d.pop("toolprune_protect")},
        "loopguard": {
            "state": "off" if cfg.loopguard == "off" else "on",
            "loopguard": d.pop("loopguard"), "loopguard_aggr": d.pop("loopguard_aggr"),
            "loopguard_nudges": d.pop("loopguard_nudges"),
            "loopguard_single_pass": d.pop("loopguard_single_pass"),
            "thresholds": loopguard.base_thresholds(cfg.loopguard_aggr, pinned),
            "pinned": sorted(pinned)},
        "history": {"state": "on" if cfg.history_import else "off",
                    "history_import": d.pop("history_import"),
                    "history_max_sessions": d.pop("history_max_sessions"),
                    "history_days": d.pop("history_days"),
                    "history_dirs": d.pop("history_dirs")},
        "droid": {"state": "on" if cfg.droid_sidecall else "off",
                  "droid_sidecall": d.pop("droid_sidecall")},
        "other": d,
        "warnings": cfg.warnings,
    }


def cmd_config(args):
    ctx = _ctx(args)
    if args.action == "show":
        print(json.dumps(_config_view(ctx.config), indent=2))
        return 0
    path = (os.path.join(ctx.root, "config.json") if args.globally
            else os.path.join(os.path.dirname(ctx.store.base), "config.json"))
    if _refuse_unwritable(os.path.dirname(path)):
        return 1
    if args.action == "unset":
        try:
            cur = unset_config(path, [k.strip() for k in args.pairs])
        except ValueError as e:
            print(f"rejected: {e}")
            return 2
        print(f"{path}: {json.dumps(cur, sort_keys=True)}")
        return 0
    updates = {}
    for kv in args.pairs:
        if "=" not in kv:
            print(f"expected KEY=VALUE, got {kv!r}")
            return 2
        k, v = kv.split("=", 1)
        updates[k.strip()] = v.strip()
    if not updates:
        print("nothing to set: give KEY=VALUE (see `te config show` for the keys)")
        return 2
    try:
        cur = write_config(path, updates)
    except ValueError as e:
        print(f"rejected: {e}")
        return 2
    print(f"{path}: {json.dumps(cur, sort_keys=True)}")
    caps = {canonical(k) for k in updates} & {"microskills_max_facts", "microskills_max_tokens"}
    print("applies from the next hook call" + ("; a new fact-size cap applies once the next "
                                               "session has been folded" if caps else ""))
    if {canonical(k) for k in updates} & {"microskills", "loopguard", "droid_sidecall"} and sidecall.resume(
            ctx.host.name, ctx.root):
        print(f"the plugin's model calls through `{sidecall.call_name(ctx.host.name)}` will be "
              f"tried again")
    if "distiller" in str(cur.get("microskills", "")):
        every = cur.get("microskills_propose_every") or ctx.config.microskills_propose_every
        print(f"note: micro-skills calls a model through this agent every {every} sessions to "
              "propose facts, charged to the session's cost; `microskills=envfacts` learns "
              "without model calls")
    if cur.get("loopguard") == "stop":
        print("note: `stop` acts as `nudge`: the plugin never stops a turn; a turn still stuck "
              "after the redirect gets a notice saying how to stop it")
    return 0


def cmd_fold(args):
    # A session is folded into the repository it is pinned to, wherever `--cwd` points.
    ctx = _session_ctx(args, (args.session or [None])[0])
    sids = args.session or fold.pending_sessions(ctx)
    for sid in sids:
        rec = fold.fold_session(ctx, sid)
        if rec is not None and args.verbose:
            print(json.dumps(rec, default=str))
    return 0


def _print_history(ctx, doc):
    if not doc:
        print(f"no import of earlier sessions recorded for {ctx.repo.label}"
              + ("" if ctx.config.history_import else " (history_import is off)"))
        return
    print(f"{ctx.repo.label}: {history.describe(doc, ctx.host.name) or doc.get('state')}")
    skipped = doc.get("skipped") if isinstance(doc.get("skipped"), dict) else {}
    if doc.get("over_limit"):
        skipped = dict(skipped, older_than_the_newest=doc["over_limit"])
    if skipped:
        print("left out: " + ", ".join(f"{k} {v}" for k, v in sorted(skipped.items())))


def cmd_history(args):
    """`te history [import]`: a repository's sessions from before the plugin."""
    ctx = _ctx(args)
    if args.action == "status" or args.status:
        _print_history(ctx, history.summary(ctx))
        return 0
    if not ctx.host.keeps_history:
        print(f"{ctx.host.name}: no session history the plugin reads")
        return 1
    if args.dry_run:
        p = history.plan(ctx)
        print(f"{len(p['sessions'])} earlier session(s) of {ctx.repo.label} would be read"
              + (f", oldest {_when(p['sessions'][0]['started'])}, newest "
                 f"{_when(p['sessions'][-1]['started'])}" if p["sessions"] else ""))
        skipped = dict(p["skipped"], **({"older_than_the_newest": p["over_limit"]}
                                        if p["over_limit"] else {}))
        if skipped:
            print("left out: " + ", ".join(f"{k} {v}" for k, v in sorted(skipped.items())))
        why = history._refusal(ctx, False)
        if why:
            print(f"not importable now: {why}")
        return 0
    if _refuse_unwritable(ctx.store.base):
        return 1
    res = history.run(ctx, auto=args.auto, log=lambda line: print(line, flush=True))
    if args.auto:
        return 0
    if res["state"] in ("refused", "skipped", "busy", "error"):
        # "error" is a fatal error inside the import: `run` recorded the reason
        # and left no `imported` count, so it is reported like the other
        # failure states rather than read as one.
        print(f"not imported: {res['reason']}")
        return 1
    print(f"imported {res['imported']} earlier session(s) of {ctx.repo.label}"
          + (f"; stopped at its time budget with {res['left']} to go (`te history import` "
             f"resumes)" if res["state"] == "partial" else ""))
    return 0


def cmd_judge(args):
    """The detached half of the stuck judge (see plugin/judge.py); not for people."""
    from . import judge
    judge.run_job(_session_ctx(args, args.session), args.session, args.job)
    return 0


# ---- repos ----------------------------------------------------------------------------------
def _when(ts):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else "-"


def _print_moves(done):
    """One line per move a migration made; returns how many there were."""
    n = 0
    for r in done or ():
        for m in r.get("moves") or ():
            n += 1
            what = "all of its state" if r.get("into") == m["into"] else f"{m['moved']} session(s)"
            print(f"  {r['key']} -> {m['into']} ({m['host']}): {what}"
                  + (f", {m['refold']} to be folded there again" if m.get("refold") else ""))
    return n


def cmd_repos(args):
    root = state_root()
    if args.action in ("migrate", "merge") and _refuse_unwritable(root):
        return 1
    if args.action == "migrate":
        done = repos.run_migration(root)
        if done is None:
            print("another migration holds the state root; try again in a minute")
            return 1
        if not args.quiet:
            if not _print_moves(done):
                print("nothing to move: every session is filed under the repository it ran in")
        return 0
    if args.action == "merge":
        if not args.keys or len(args.keys) > 2:
            print("usage: te repos merge KEY [INTO] (keys as `te repos` lists them)")
            return 2
        # A key names one directory in `repos/`: `.`, `""` or a path would name `repos/`
        # itself, or somewhere else, and the merge would set all of it aside.
        bad = [k for k in args.keys if k in ("", ".", "..") or os.path.basename(k) != k
               or "/" in k or "\\" in k]
        if bad:
            print(f"not a state directory key: {bad[0]!r} (keys as `te repos` lists them)")
            return 2
        src = args.keys[0]
        if not os.path.isdir(os.path.join(repos.repos_dir(root), src)):
            print(f"no state directory {src!r} in {repos.repos_dir(root)}")
            return 2
        into = args.keys[1] if len(args.keys) > 1 else _ctx(args).repo
        into_key = into if isinstance(into, str) else into.key
        if into_key == src:
            print(f"{src} is this repository's own state; name the one to merge into it")
            return 2
        res = repos.merge(root, src, into)
        if res is None:
            print("the state root or one of the two directories is busy; try again in a minute")
            return 1
        print(f"merged {src} into {into_key}: " + (", ".join(
            f"{h} {c['moved']} session(s)" + (f" ({c['refold']} to be folded again)"
                                             if c["refold"] else "")
            for h, c in sorted(res.items())) or "no sessions"))
        print(f"the old directory is kept under {os.path.join(root, 'merged')}")
        if not isinstance(into, str):
            repos.refold_moved([{"moves": [dict(c, host=h, cwd=into.root)
                                           for h, c in res.items()]}])
        return 0
    current = _ctx(args).repo
    rows, merged = repos.listing(root, current=current)
    if args.json:
        print(json.dumps({"repos": rows, "merged": merged}, indent=2, default=str))
        return 0
    if not rows:
        print(f"no state yet in {repos.repos_dir(root)}")
    for row in rows:
        print(f"{row['label']}  [{row['key']}]" + ("  <- this directory" if row["current"]
                                                  else ""))
        print("  identified   " + (repos.how_words(row["how"], row["remote"]) if row["how"]
                                   else "recorded by an earlier version"))
        imported = row.get("imported") or {}
        print("  sessions     " + (", ".join(
            f"{h} {n}" + (f" (+{imported[h]} from earlier history)" if imported.get(h) else "")
            for h, n in row["agents"].items()) or "none") + f"; last {_when(row['last'])}")
        if row["checkouts"]:
            print("  checkouts    " + ", ".join(row["checkouts"]))
        elif row["cwds"]:
            print("  ran in       " + ", ".join(row["cwds"][:3])
                  + (f" (+{len(row['cwds']) - 3})" if len(row["cwds"]) > 3 else ""))
        for h, by_path in sorted(row["pruned"].items()):
            for path, n in by_path.items():
                print(f"  left out     {h} {n} {denylist.unit(h, plural=n != 1)}"
                      + (f" in {path}" if path else ""))
        for n in row["notes"]:
            print(f"  note         {n}")
    if any(row["pruned"] for row in rows):
        print("\n`te toolprune show` in a checkout lists what was left out there, and "
              "`te toolprune restore` gives it back")
    if merged:
        print(f"\n{merged} earlier state director{'y' if merged == 1 else 'ies'} merged into "
              f"the above, kept under {os.path.join(root, 'merged')}")
    return 0


def cmd_probe(args):
    if args.host != "copilot":
        print("the probe runs on Copilot only so far: `te --host copilot probe`")
        return 2
    from . import probe
    return probe.run(sessions=args.sessions, model=args.model, keep=args.keep)


def cmd_doctor(args):
    ok = sys.version_info >= (3, 10)
    print(f"python      {sys.version.split()[0]} {'ok' if ok else '(needs >= 3.10)'}")
    root = state_root()
    try:
        os.makedirs(root, exist_ok=True)
        probe = os.path.join(root, ".write-test")
        open(probe, "w", encoding="utf-8").close()
        os.remove(probe)
        print(f"state root  {root} (writable)")
    except OSError as e:
        print(f"state root  {root} NOT writable: {e}")
        ok = False
    import shutil as _sh
    # Only the agents installed here: a Codex-only machine has no Claude Code catalog to probe.
    agents = [h for h in ("antigravity", "claude", "codex", "copilot", "droid", "dsh", "grok",
                          "hermes", "opencode", "pi")
              if _sh.which(sidecall.claude_cli() if h == "claude" else
                           sidecall.hermes_cli() if h == "hermes" else
                           "agy" if h == "antigravity" else h)]
    print("agents      " + (', '.join(agents) or 'none of antigravity (agy), claude, codex, '
                             'copilot, droid, dsh, grok, hermes, opencode, pi on PATH'))
    ctx = _ctx(args)          # the per-agent lines below read the settings in effect
    for h in agents:
        pause = sidecall.paused(h, root)
        if pause:
            print(f"{h:11s} model calls paused since "
                  f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(pause['at']))}: "
                  f"`{sidecall.call_name(h)}` said it is not signed in"
                  + (" (or its model's provider comes from an extension the calls do not load: "
                     "`pi_extensions`, `pi_cli`)" if h == "pi" else "") + "; "
                  f"`config set microskills=on` (or `loopguard=on`) tries again")
    if "claude" in agents:
        cat = os.path.join(root, "hosts", "claude", "catalog.json")
        print(f"claude      catalog {'present' if os.path.exists(cat) else 'not probed'}")
    if "codex" in agents:
        trusted = denylist.codex_project_trusted(ctx.repo.root)
        if trusted is not None:
            print(f"codex       this project is {'trusted' if trusted else 'NOT trusted'} "
                  f"(an untrusted project's .codex/config.toml is ignored)")
    if "copilot" in agents:
        from urllib.parse import urlparse
        from .sidecall import copilot_model
        cat = os.path.join(root, "hosts", "copilot", "catalog.json")
        print(f"copilot     catalog {'present' if os.path.exists(cat) else 'not probed'}")
        base = os.environ.get("COPILOT_PROVIDER_BASE_URL")
        route = (f"BYOK {os.environ.get('COPILOT_PROVIDER_TYPE') or 'openai'} at "
                 f"{urlparse(base).netloc or base}" if base else "Copilot subscription")
        print(f"copilot     {route}; side calls and `probe` use model "
              f"{copilot_model() or '(Copilot default)'}")
        if base:
            print("copilot     note: Copilot does not pass COPILOT_PROVIDER_* to the plugin's "
                  "hooks, so its model calls (micro-skills' proposer, the loop guard's judge) "
                  "cannot use this provider")
        ctrust = denylist.copilot_folder_trusted(args.cwd)
        if ctrust is not None:
            print(f"copilot     this folder is {'trusted' if ctrust else 'NOT trusted'} (an "
                  f"untrusted folder's .github/copilot settings are ignored)")
    if "droid" in agents:
        sessions = os.environ.get("DROID_SESSIONS_DIR") or os.path.join(
            os.path.expanduser("~"), ".factory", "sessions")
        if getattr(ctx.config, "droid_sidecall", False):
            side = "on (the `droid_sidecall` setting)"
        elif sidecall.droid_enabled():
            side = "on (TE_DROID_SIDECALL=1)"
        else:
            side = ("off (set `droid_sidecall=on` or TE_DROID_SIDECALL=1 to try them)")
        print(f"droid       sessions {sessions}; side calls {side}; tool pruning is not "
              f"available in the TUI")
    if "dsh" in agents:
        side = ("on (TE_DSH_SIDECALL=1)" if sidecall.dsh_enabled()
                else "off (set TE_DSH_SIDECALL=1 to try them)")
        print(f"dsh         side calls {side}; the plugin is installed per profile with "
              f"`dsh plugin --profile <name> add link:<plugin>/dsh`")
    if "hermes" in agents:
        link = os.path.join(sidecall.hermes_home(), "plugins", "tokeneconomizer")
        print(f"hermes      plugin {'linked at ' + link if os.path.exists(link) else 'not in ' + link}"
              f" (it also needs `hermes plugins enable tokeneconomizer`)")
    if "pi" in agents:
        settings = os.path.join(os.environ.get("PI_CODING_AGENT_DIR") or os.path.join(
            os.path.expanduser("~"), ".pi", "agent"), "settings.json")
        try:
            pkgs = json.load(open(settings, encoding="utf-8")).get("packages") or []
        except (OSError, ValueError, AttributeError):
            pkgs = []
        mine = [p for p in pkgs if "tokeneconomizer" in json.dumps(p).lower()]
        print(f"pi          package {'installed: ' + str(mine[0]) if mine else 'not in ' + settings}")
    print(f"repository  {ctx.repo.root}: {repos.describe(ctx.repo)}; state {ctx.repo.key}")
    home_git = os.path.join(paths.home_dir(), ".git")
    for path in repos.ignored_git_entries(args.cwd):
        if os.path.realpath(path) != home_git:          # the home line below says it
            print(f"repository  ignored {path}: not a git repository (no HEAD, or a dangling "
                  f"gitdir)")
    note = repos.home_git_note()
    if note:
        print(f"home        {note}")
    if repos.needs_migration(root):
        print("state       recorded by an earlier version and not yet migrated: `te repos "
              "migrate` (runs by itself at the next session start)")
    py = repomap.find_python(ctx)
    print(f"repomap     {ctx.config.repomap}; " + (f"aider found ({py})" if py else
          "no Python with aider found (pip install aider-chat, or set repomap_python)"))
    rtk, hooks = _sh.which("rtk"), _rtk_hook()
    if rtk or hooks:
        print(f"rtk         {rtk or 'not on PATH'}; hook in "
              f"{', '.join(hooks) or 'no settings file'}. Compatible. Note: `rtk pytest` prints "
              f"nothing when pytest is missing, so the plugin cannot learn that fact from it")
    log = os.path.join(root, "errors.log")
    if os.path.exists(log):
        tail = open(log, encoding="utf-8", errors="replace").read().splitlines()[-6:]
        print("errors.log (tail):\n  " + "\n  ".join(tail))
    else:
        print("errors.log  none")
    return 0 if ok else 1


def _checkout():
    """The clone `te update` pulls: the directory holding `plugin/scripts/te_bootstrap.py`.

    The bootstrap sets `TE_PLUGIN_ROOT` to the plugin's own directory, so a launched `te` always
    knows its clone; running from the repository instead, the package's location says the same.
    None when neither names a checkout that holds the plugin (a pip install has no clone)."""
    plugin = os.environ.get("TE_PLUGIN_ROOT")
    root = os.path.dirname(os.path.normpath(plugin)) if plugin else None
    if root and os.path.isfile(os.path.join(root, "plugin", "scripts", "te_bootstrap.py")):
        return root
    here = os.path.abspath(__file__)          # tokeneconomizer/plugin/cli.py
    root = os.path.dirname(os.path.dirname(os.path.dirname(here)))
    return root if os.path.isfile(os.path.join(root, "plugin", "scripts", "te_bootstrap.py")) else None


def cmd_update(args):
    """Pull the clone this plugin is installed from, and refresh the installed launchers."""
    import subprocess
    root = _checkout()
    if root is None:
        print("te update: no TokenEconomizer checkout found: TE_PLUGIN_ROOT does not name one, "
              "and the installed package has no clone of its own. Update the clone it was "
              "installed from (or set TE_PLUGIN_ROOT to its plugin directory).")
        return 1
    if not paths.is_git_entry(os.path.join(root, ".git")):
        print(f"te update: {root} is not a git checkout; update it by hand.")
        return 1
    git = ["git", "-C", root]
    status = subprocess.run(git + ["status", "--porcelain"], capture_output=True, text=True,
                            encoding="utf-8")
    if status.returncode != 0:
        print(f"te update: git status failed in {root}: {status.stderr.strip()}")
        return 1
    if status.stdout.strip():
        print(f"te update: {root} has local changes; commit or stash them first, then run "
              f"`te update` again.")
        return 1
    old = subprocess.run(git + ["rev-parse", "HEAD"], capture_output=True, text=True,
                         encoding="utf-8")
    if old.returncode != 0:
        print(f"te update: {root} has no commits yet; nothing to update to.")
        return 1
    pull = subprocess.run(git + ["pull", "--ff-only"], capture_output=True, text=True,
                          encoding="utf-8")
    if pull.returncode != 0:
        print(f"te update: git pull --ff-only failed in {root}:\n  "
              f"{(pull.stderr or pull.stdout).strip()}")
        return 1
    new = subprocess.run(git + ["rev-parse", "HEAD"], capture_output=True, text=True,
                         encoding="utf-8")
    if old.stdout.strip() == new.stdout.strip():
        print(f"te update: already up to date at {new.stdout.strip()[:7]}.")
    else:
        print(f"te update: {old.stdout.strip()[:7]} -> {new.stdout.strip()[:7]}")
    # The pull replaced the plugin's files; the launchers the hooks keep (and `te.json` on
    # Windows) point at them, so rewrite them now -- an open session's next hook would too.
    if paths.ensure_launcher():
        print("launchers refreshed.")
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="te", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cwd", default=os.getcwd())
    ap.add_argument("--host", default=None, choices=sorted(hosts.HOSTS))
    # The same two options are accepted after the subcommand too (`te fold --host codex ...`).
    # SUPPRESS keeps a subcommand that omits them from overwriting the top-level values.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--cwd", default=argparse.SUPPRESS)
    common.add_argument("--host", default=argparse.SUPPRESS, choices=sorted(hosts.HOSTS))
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name, *aliases):
        return sub.add_parser(name, aliases=list(aliases), parents=[common])

    p = add("status")
    p.add_argument("--json", action="store_true")
    p.add_argument("--explain", action="store_true",
                   help="briefly explain current settings and saved state (no model calls)")
    p.set_defaults(fn=cmd_status)
    p = add("microskills", "facts")
    p.add_argument("action", nargs="?", default="show", choices=("show", "forget", "unforget"),
                   help="show the facts (default); forget: stop injecting them and never learn "
                        "them again; unforget: bring forgotten facts back")
    p.add_argument("ids", nargs="*", metavar="ID", help="fact ids, as `te microskills` lists them")
    p.set_defaults(fn=cmd_microskills)
    p = add("toolprune", "untool")
    p.add_argument("action", nargs="?", default="show",
                   choices=("show", "apply", "restore", "refresh-catalog", "measure",
                            "apply-pending"))
    p.add_argument("tools", nargs="*")
    p.set_defaults(fn=cmd_toolprune)
    p = add("config")
    p.add_argument("action", nargs="?", default="show", choices=("show", "set", "unset"))
    p.add_argument("pairs", nargs="*")
    p.add_argument("--global", dest="globally", action="store_true")
    p.set_defaults(fn=cmd_config)
    p = add("fold")
    p.add_argument("--session", action="append")
    p.add_argument("--verbose", action="store_true")
    p.set_defaults(fn=cmd_fold)
    p = add("judge")
    p.add_argument("--session", required=True)
    p.add_argument("--job", required=True)
    p.set_defaults(fn=cmd_judge)
    add("doctor").set_defaults(fn=cmd_doctor)
    add("update").set_defaults(fn=cmd_update)
    p = add("feedback")
    p.add_argument("--useful", choices=sorted(feedback.USEFUL),
                   help="your answer to \"Is TokenEconomizer genuinely useful?\"")
    p.add_argument("--comment-stdin", action="store_true",
                   help="your comment for the authors, read from standard input")
    p.add_argument("--send", action="store_true",
                   help="send the summary and your answers (needs --useful); without it, a "
                        "link to the form with them filled in")
    p.add_argument("--no-open", action="store_true", help="print the link, open no browser")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_feedback)
    p = add("repos")
    p.add_argument("action", nargs="?", default="list", choices=("list", "migrate", "merge"))
    p.add_argument("keys", nargs="*")
    p.add_argument("--json", action="store_true")
    p.add_argument("--quiet", action="store_true")
    p.set_defaults(fn=cmd_repos)
    p = add("history")
    p.add_argument("action", nargs="?", default="status", choices=("status", "import"))
    p.add_argument("--dry-run", action="store_true",
                   help="say what would be imported, change nothing")
    p.add_argument("--status", action="store_true", help="what the import did here")
    p.add_argument("--auto", action="store_true", help=argparse.SUPPRESS)
    p.set_defaults(fn=cmd_history)
    p = add("repomap")
    p.add_argument("action", nargs="?", default="show", choices=("show", "refresh"))
    p.set_defaults(fn=cmd_repomap)
    p = add("probe")
    p.add_argument("--sessions", type=int, default=6)
    p.add_argument("--model", default=None)
    p.add_argument("--keep", action="store_true")
    p.set_defaults(fn=cmd_probe)
    return ap


def _recent_host(cwd):
    """The agent whose state for this repository changed last, or None: from a plain terminal,
    a Codex or Pi user means their own agent's state without typing `--host`."""
    from .paths import repo_identity, repo_state_dir
    try:
        repo = repo_identity(cwd)
    except OSError:
        return None
    seen = {}
    for name in hosts.HOSTS:
        d = repo_state_dir(repo, name)
        if os.path.isdir(d):
            seen[name] = max([os.path.getmtime(d)] + [os.path.getmtime(os.path.join(d, f))
                                                      for f in os.listdir(d)])
    return max(seen, key=seen.get) if seen else None


def _split_argline(line):
    """Split on whitespace and quotes as a POSIX shell would, but keep a backslash as typed:
    on Windows `C:\\Python312\\python.exe` is a path, not two escapes. An unclosed quote
    raises ValueError."""
    lex = shlex.shlex(line, posix=True)
    lex.whitespace_split = True
    lex.escape = ""
    lex.commenters = ""
    return list(lex)


def _expand_argline(argv):
    """`--argline TEXT` stands for TEXT split by `_split_argline`: a host's slash command
    (Pi's `/te ...`) hands over the line as typed, and a fact id may hold spaces and quotes."""
    argv = list(sys.argv[1:] if argv is None else argv)
    for i, a in enumerate(argv):
        if a == "--argline" and i + 1 < len(argv):
            return argv[:i] + _split_argline(argv[i + 1]) + argv[i + 2:]
        if a.startswith("--argline="):
            return argv[:i] + _split_argline(a.split("=", 1)[1]) + argv[i + 1:]
    return argv


def main(argv=None):
    try:
        argv = _expand_argline(argv)
    except ValueError as e:
        print(f"te: could not read the arguments: {e}")
        return 2
    args = build_parser().parse_args(argv)
    if args.host is None:
        args.host = hosts.default_host(recent=_recent_host(args.cwd))
    try:
        return args.fn(args) or 0
    finally:
        from .paths import secure_root
        secure_root()


if __name__ == "__main__":
    sys.exit(main())
