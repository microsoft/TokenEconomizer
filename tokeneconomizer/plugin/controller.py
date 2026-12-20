"""`LiveController`: what the plugin does at each hook.

    SessionStart      inject the repository's micro-skills (cached by the last fold), and
                      fold any earlier session that ended without its SessionEnd being seen;
                      the first time in a repository (Claude Code, with `history_import`
                      on), start the import of its sessions from before the plugin
                      (`history`), in the background; with `repomap` on, refresh a stale map
                      in the background; now and then, a line pointing to `te feedback`
                      (`feedback`)
    UserPromptSubmit  open a prompt-turn for the loop guard; on a session's first prompt, add
                      the repository map (`repomap=on`)
    PostToolUse       fold the call into the turn's guard; a redirect when it first says the
                      turn is stuck, then a notice to the person saying how to stop it
    Stop              close the turn; an ended-green turn feeds the repository's envelope
    SessionEnd        hand the session to a detached `te fold`

Every handler returns quickly and fails open. A hook that raises would break the user's session
for a cost optimization, so `hook.main` turns any exception into an empty output, and nothing
here waits on the network: injection reads a cached render, and the only model call a hook can
cause -- the sampled stuck judge -- runs only when the guard's free gate is open, and then in a
detached job (`judge`), never in the hook itself.

Every visible action is announced in one `systemMessage` line, so a person can see why the agent
changed course; `shadow` computes and logs every decision without acting on any of them.
"""
import hashlib
import os
import time
import traceback

from .. import loopguard
from ..trace import droid as droid_trace
from . import denylist, feedback, fold, history, hookqueue, repomap, repos, sidecall
from .hosts import awaits_reply, command_name, merge_outputs
from .paths import ensure_launcher

TURN_HISTORY = 200

# Droid versions whose PostToolUse drops failed tool calls (#231), as [first,
# past-last): 1.12.0 and 1.12.1 are the versions verified to drop them. 0.233.0
# still dispatches failures, and a later release may restore the dispatch, so the
# range is bounded rather than open-ended: outside it the log is never read for
# failures, and a failure PostToolUse already folded is never counted twice.
_DROID_DROPS_FAILURES = ((1, 12, 0), (1, 13, 0))


class LiveController:
    def __init__(self, ctx, payload):
        self.ctx = ctx
        self.p = payload or {}
        self.host = ctx.host
        self.store = ctx.store
        self.cfg = ctx.config
        self.sid = self.host.session_id(self.p)
        self.replaying = False      # a queued event applied later: no one reads its answer

    # ---- plumbing -----------------------------------------------------------------------
    def _sess_name(self):
        return os.path.join("sessions", f"{self.sid}.json")

    def _session(self):
        s = self.store.read(self._sess_name())
        if not isinstance(s, dict):
            # Where the session started (its first hook's directory): what `repos` resolves
            # to tell which repository the session belongs to, when its log does not say.
            s = {"session_id": self.sid, "host": self.host.name, "started": time.time(),
                 "cwd": self.host.cwd(self.p, self.ctx.env), "turns": [], "nudges": 0,
                 "aborts": 0, "judge_tokens": 0.0, "writer_tokens": 0.0,
                 **self.host.session_state(self.ctx.env)}
        return s

    def _save(self, s):
        tp = self.host.transcript(self.p)
        if tp:
            s["transcript"] = tp
        s["updated"] = time.time()
        self.store.write(self._sess_name(), s)

    def _cmd(self, name):
        """How a person runs one of the plugin's commands on this host."""
        return command_name(self.host.name, name)

    def _log(self, kind, **fields):
        self.store.append("events.jsonl", dict(
            fields, kind=kind, at=time.time(), session_id=self.sid, shadow=self.cfg.shadow))

    def handler(self, event):
        # PostToolUseFailure: Copilot reports a failed tool there, not in PostToolUse.
        return {"SessionStart": self.session_start, "UserPromptSubmit": self.user_prompt,
                "PostToolUse": self.post_tool, "PostToolUseFailure": self.post_tool,
                "Stop": self.stop, "SessionEnd": self.session_end}.get(event)

    def handle(self):
        # A payload without a session id is not a hook call any host makes; recording it would
        # leave an "unknown" session behind.
        if not self.cfg.enabled or not self.host.session_id(self.p):
            return {}
        self.ctx.settle()
        self.cfg = self.ctx.config
        event = self.p.get("hook_event_name") or ""
        if event in ("SessionStart", "UserPromptSubmit"):
            try:
                ensure_launcher(self.ctx.env)
            except OSError:
                self._record_error()
        handler = self.handler(event)
        return hookqueue.run(self, event, handler) if handler else {}

    # ---- SessionStart -----------------------------------------------------------------
    def session_start(self):
        source = self.p.get("source") or "startup"
        s = self._session()
        s["source"] = source
        if self.host.name == "hermes" and "hermes_deny" not in s:
            # Pin the list even when empty: a resume must not invalidate the prompt prefix.
            applied = denylist.applied_for(self.store, self.ctx.repo.root, "hermes")
            s["hermes_deny"] = (fold.unprotected(self.ctx, applied)
                                if self.cfg.toolprune != "off" and not self.cfg.shadow else [])
        s.setdefault("cwd", self.host.cwd(self.p, self.ctx.env))
        outputs = []
        seen = self.store.read("notices.json") or {}
        seen_before = dict(seen)

        if self.cfg.microskills != "off":
            inj = self.store.read("injection.json") or {}
            text = inj.get("rendered") or ""
            # A resumed or forked conversation already carries what the first start injected,
            # where the agent replays it; a cleared or compacted one has lost it. ("new" is
            # Copilot's word for "startup".)
            fresh = source in ("startup", "new", "clear", "compact")
            if not fresh and not self.host.keeps_start_context:
                # The agent rebuilt the conversation without what its first start added: the
                # same text again puts it back as it was (and as its prompt cache has it), so a
                # session that started without facts gets none either.
                text = s.get("injected_text", text if s.get("injected_chars") else "")
            if text and (fresh or not self.host.keeps_start_context):
                n_facts = sum(1 for ln in text.splitlines() if ln.startswith("- "))
                self._log("inject", chars=len(text), facts=n_facts, source=source)
                if not self.cfg.shadow:
                    outputs.append(self.host.context("SessionStart", text))
                    s["injected_chars"] = len(text)
                    s["injected_text"] = text
                    if "rendered_ids" in inj:     # which facts, for this session's fold
                        s["injected_ids"] = list(inj["rendered_ids"])
                    digest = hashlib.sha1(text.encode("utf-8")).hexdigest()
                    if seen.get("injection") != digest:
                        outputs.append(self.host.notice(
                            f"TokenEconomizer: added {n_facts} learned fact(s) about "
                            f"{self.ctx.repo.label} to this session's context "
                            f"(review with `{self._cmd('microskills')}`)."))
                        seen["injection"] = digest

        if (self.cfg.toolprune != "off" and denylist.supports(self.host.name)
                and not self.cfg.shadow):
            outputs.extend(self._toolprune_notices(seen))

        pause = sidecall.paused(self.host.name, self.ctx.root)
        calls_a_model = "distiller" in self.cfg.microskills or self.cfg.loopguard != "off"
        if (pause and calls_a_model and not self.cfg.shadow
                and seen.get("sidecall_paused") != pause["at"]):
            # Pi answers with `/login` too when the model's provider is one this call did not
            # load, so its notice names the settings for that.
            why = {"copilot": " (with your own model key, Copilot does not pass it to the "
                              "plugin's hooks)",
                   "pi": " (Pi also answers this when the model's provider comes from an "
                         "extension, which these calls load only from `pi_extensions`; `pi_cli` "
                         "names the `pi` they run)"}.get(self.host.name, "")
            outputs.append(self.host.notice(
                f"TokenEconomizer: the plugin's own model calls go through "
                f"`{sidecall.call_name(self.host.name)}`, "
                f"which answered that it is not signed in{why}, so they are paused; facts that "
                f"need no model call are still learned, and the loop guard redirects only at its "
                f"backstop. `{self._cmd('config')} set microskills=on` (or `loopguard=on`) tries "
                f"again."))
            seen["sidecall_paused"] = pause["at"]

        note = repos.migration_notice(self.ctx.root, self._cmd("repos"))
        if note and not self.cfg.shadow:
            outputs.append(self.host.notice(note))

        if not self.cfg.shadow:
            try:
                note = history.notice(self.ctx)
            except Exception:           # a malformed history.json must not cost the output
                note = None
                self._record_error()
            if note:
                outputs.append(self.host.notice(note))

        if source in ("startup", "new") and not self.host.feedback_mode():
            note = self._feedback_ask(seen)
            if note:
                outputs.append(self.host.notice(note))

        if self.cfg.repomap != "off":
            if repomap.stale(self.ctx):
                repomap.spawn_refresh(self.ctx)
            at_start = self.cfg.repomap == "start" or not self.host.prompt_context
            if at_start and source in ("startup", "new", "clear", "compact"):
                outputs.extend(self._inject_map(s, seen, repomap.cached_block(self.ctx),
                                                "SessionStart", "cached"))
                s["repomap_done"] = True

        if seen != seen_before:
            self.store.write("notices.json", seen)
        self._save(s)
        repos.note_repo(self.ctx.root, self.ctx.repo)
        repos.prune_pins(self.ctx.root, self.host.name)
        repos.start_migration(self.ctx)
        try:
            history.maybe_start(self.ctx)
        except Exception:
            self._record_error()
        # Not while an import of earlier sessions runs: it folds these once it is done.
        fold.spawn_fold(self.ctx, fold.pending_sessions(self.ctx, exclude=(self.sid,)))
        result = merge_outputs(*outputs)
        if self.host.name == "hermes" and self.cfg.toolprune != "off" and not self.cfg.shadow:
            result["hermes_deny"] = s["hermes_deny"]
        return result

    def _feedback_due(self, seen, ready=None, moment=None):
        """The number of the repository's sessions when a feedback ask is due here and now
        (`feedback.claim`, which records it as made), else None. Never in `shadow`, a headless
        run, a subagent or a queued event no one reads, nor when `ready` says no. Those checks
        that cost something (a process listing, a session log) run only for a due ask."""
        if (self.cfg.feedback == "off" or self.cfg.shadow or self.replaying
                or self.host.is_subagent(self.p)):
            return None

        def someone_there():
            return (not self.ctx.is_headless(self.host.transcript(self.p))
                    and (ready is None or ready()))
        try:
            return feedback.claim(self.ctx, seen, ready=someone_there, moment=moment)
        except Exception:
            self._record_error()
            return None

    def _feedback_ask(self, seen):
        """The session-start line pointing to `te feedback`, when one is due: only where the
        person sees a start notice without the model repeating it."""
        if not self.host.start_notice_shown(self.ctx.env):
            return None
        n = self._feedback_due(seen)
        return None if n is None else feedback.pointer(self.ctx, n, self._cmd("feedback"),
                                                       self._cmd("config"))

    def _feedback_turn(self):
        """The Stop answer that asks for feedback at the end of a turn which ended normally,
        when an ask is due, else None: the turn continued once for the model to put the
        questions to the person (`feedback.turn_instruction`), or the questions for the agent's
        extension to show (`feedback.dialog`), by `Host.feedback_mode`."""
        mode = self.host.feedback_mode()
        # Cheap checks first, so a turn that is no moment to ask leaves the next one free to.
        if not mode or not self.host.stopped_normally(self.p) or awaits_reply(self.p):
            return None
        seen = self.store.read("notices.json") or {}
        before = dict(seen)
        n = self._feedback_due(seen, ready=lambda: self.host.can_ask(self.p),
                               moment=lambda: not self.host.awaits_reply(self.p))
        if seen != before:              # a check or an ask to record; most turns have neither
            self.store.write("notices.json", seen)
        if n is None:
            return None
        try:
            line = feedback.summary_line(feedback.summary(self.ctx))
        except Exception:
            self._record_error()
            return None
        self._log("feedback_ask", sessions=n, mode=mode)
        if mode == "dialog":
            return {"feedback": feedback.dialog(self.ctx, n, line)}
        if self.cfg.loopguard != "off":
            # The calls of the continued turn (the question, the command) are not the task's:
            # no turn of the guard's, until the person's next prompt.
            s = self._session()
            s["feedback_turn"] = True
            self._save(s)
        return self.host.continue_turn(feedback.turn_instruction(
            self.ctx, n, line, self.host.question_tool, self.host.command_note,
            self.host.question_text))

    def _record_error(self):
        """A traceback in `errors.log` for a step that failed open without failing the hook."""
        try:
            os.makedirs(self.ctx.root, exist_ok=True)
            with open(os.path.join(self.ctx.root, "errors.log"), "a", encoding="utf-8") as fh:
                fh.write(f"--- {time.strftime('%Y-%m-%dT%H:%M:%S')} pid={os.getpid()}\n")
                fh.write(traceback.format_exc())
        except Exception:
            pass

    def _toolprune_notices(self, seen):
        """The deny list's lines at session start, each said once: what `auto` removed from this
        checkout's sessions (from this one on), and a proposal still waiting -- under `propose`,
        or when `auto` could not write the settings file."""
        out = []
        cmd, unit = self._cmd("toolprune"), denylist.unit(self.host.name)
        unt = self.store.read("untool.json") or {}
        root = self.ctx.repo.root
        mine = sorted(denylist.applied_for(self.store, root, self.host.name))

        def few(items):
            return ", ".join(items[:4]) + ("..." if len(items) > 4 else "")
        if self.cfg.toolprune == "auto" and seen.get("untool_applied", "") != ",".join(mine):
            if mine:
                trusted = (denylist.codex_project_trusted(root) if self.host.name == "codex" else
                           denylist.copilot_folder_trusted(root) if self.host.name == "copilot"
                           else None)
                out.append(self.host.notice(
                    f"TokenEconomizer removed {len(mine)} {unit}(s) this repository's sessions "
                    f"never used ({few(mine)}), from this session on. Review with `{cmd}`; "
                    f"`{cmd} restore` gives them back."
                    + (" (The agent reads that setting only in a trusted folder: trust this "
                       "one.)" if trusted is False else "")))
            seen["untool_applied"] = ",".join(mine)
        # What this checkout already applied, or gave back, is no news here (another clone may
        # not have).
        kept = set(denylist.kept_for(self.store, root, self.host.name))
        prop = [t for t in unt.get("proposal") or [] if t not in mine and t not in kept]
        refused = unt.get("auto_apply_refused") if self.cfg.toolprune == "auto" else None
        # Under `auto`, a list waiting for the repository to go quiet is no news yet: the
        # session start after it is written says so (above). A refusal is, and so is what
        # rests on sessions from before the plugin, which `auto` leaves to the person.
        history_only = False
        if self.cfg.toolprune == "auto" and not refused:
            waiting = set(unt.get("needs_apply") or [])
            prop = [t for t in prop if t in waiting]
            history_only = bool(prop)
        if prop and seen.get("untool") != ",".join(prop):
            out.append(self.host.notice(
                f"TokenEconomizer: {len(prop)} {unit}(s) went unused in this repository's recent "
                f"sessions ({few(prop)})"
                + (", counting sessions from before the plugin" if history_only else "")
                + f". Review with `{cmd}`; "
                + (f"they could not be applied ({refused}), and `{cmd} apply` tries again."
                   if refused else f"nothing changes until you run `{cmd} apply`.")))
            seen["untool"] = ",".join(prop)
        return out

    def _inject_map(self, s, seen, block, event, how):
        """The outputs that put the repository map in context (and say so, once per repository)."""
        self._log("repomap", chars=len(block), how=how)
        if not block or self.cfg.shadow:
            return []
        s["repomap_chars"] = len(block)
        out = [self.host.context(event, block)]
        if not seen.get("repomap"):
            out.append(self.host.notice(
                f"TokenEconomizer: added a map of {self.ctx.repo.label}'s key files and symbols "
                f"to this session's context (~{len(block) // 4} tokens; `repomap=off` to stop)."))
            seen["repomap"] = True
        return out

    # ---- prompt-turns -------------------------------------------------------------------
    def _close_turn(self, s, stopped_normally):
        data = s.get("turn")
        if not data:
            return None
        g = loopguard.TurnGuard(data=data)
        if g.held:                  # reached on a queued call; the turn ended before the next one
            self._log("undelivered", action=g.held[0], reason=g.held[1])
        summary = g.summary(stopped_normally)
        if g.cum_turns and stopped_normally:
            loopguard.record_turn(self.store, g, level=self.cfg.loopguard_aggr,
                              overrides=self.cfg.loopguard_thresholds)
        s["turns"] = (s.get("turns") or [])[-(TURN_HISTORY - 1):] + [summary]
        s["judge_tokens"] = float(s.get("judge_tokens", 0) or 0) + g.judge_tokens
        s["writer_tokens"] = float(s.get("writer_tokens", 0) or 0) + g.writer_tokens
        s["turn"] = None
        return summary

    def user_prompt(self):
        # The feedback ask continuing a turn comes back as a prompt on some agents (Copilot).
        if feedback.is_instruction(self.p.get("prompt")):
            return {}
        if self.cfg.loopguard == "off" and not (self.cfg.repomap == "on"
                                             and self.host.prompt_context):
            return {}
        s = self._session()
        s.pop("feedback_turn", None)        # the person's own prompt: the feedback ask is over
        outputs = []
        if self.cfg.repomap == "on" and self.host.prompt_context and not s.get("repomap_done"):
            # Once per session, on its first prompt: a map ranked toward what the prompt names.
            s["repomap_done"] = True
            seen = self.store.read("notices.json") or {}
            block, how = repomap.for_prompt(self.ctx, self.p.get("prompt") or "")
            outputs = self._inject_map(s, seen, block, "UserPromptSubmit", how)
            if outputs:
                self.store.write("notices.json", seen)
        if self.cfg.loopguard != "off":
            # A turn still open here never reached Stop -- the person interrupted it. Its
            # outcome is unknown, so it is recorded but does not feed the envelope.
            self._close_turn(s, stopped_normally=False)
            s["turn"] = loopguard.TurnGuard(turn_key=self.host.turn_key(self.p)).to_dict()
            if self.host.name == "droid":
                # The log's calls so far belong to turns already closed: the new turn
                # reconciles only what comes after this mark (#231). Only a Droid that drops
                # failed calls has its log read here.
                path = self._droid_log(s)
                try:
                    s["droid_log_seen"] = len(droid_trace.droid_session_calls(path)) \
                        if path else 0
                except OSError:
                    s.pop("droid_log_seen", None)
        self._save(s)
        return merge_outputs(*outputs) if outputs else {}

    def stop(self):
        # A Stop that comes from a turn the plugin (or another hook) continued is not a new one.
        if self.p.get("stop_hook_active"):
            return {}
        aborted = False
        if self.cfg.loopguard != "off":
            s = self._session()
            data = s.get("turn")
            if data:
                g = loopguard.TurnGuard(data=data)
                self._reconcile_droid_failures(s, g)
                s["turn"] = g.to_dict()
                aborted = g.abort_delivered
            summary = self._close_turn(s, stopped_normally=self.host.stopped_normally(self.p))
            if summary:
                self._log("turn", **summary)
            self._save(s)
        # Not after a turn the guard said was still stuck: the person has other things to do.
        return (None if aborted else self._feedback_turn()) or {}

    def _droid_log(self, s):
        """This Droid session's log -- the payload's transcript, else the one the session
        state kept from an earlier hook -- when it was written by a Droid whose PostToolUse
        drops failed calls (#231); "" otherwise, so other versions never read it."""
        if self.host.name != "droid":
            return ""
        path = self.host.transcript(self.p) or (s or {}).get("transcript") or ""
        if not path or not os.path.exists(path):
            return ""
        version = droid_trace.droid_version(path)
        if version is None or not (_DROID_DROPS_FAILURES[0] <= version < _DROID_DROPS_FAILURES[1]):
            return ""
        return path

    def _reconcile_droid_failures(self, s, g, thr=None):
        """Fold the failed calls of this Droid session that PostToolUse never
        delivered (#231): on Droid 1.12.x it fires only for successes, so a failed
        call is invisible to the live guard unless the session log is read. Only the
        failures are folded -- a success in the log already has its own hook, or is
        about to get one. `s["droid_log_seen"]` counts the log's calls already
        accounted for, so a failure is folded exactly once across the session's
        hooks. Judge-free and envelope-free, with the backstop nulled: the fold
        only accumulates the failure signals, and the call that follows (or the
        turn's close) decides on them -- a reconcile never spends a nudge or an
        abort itself."""
        path = self._droid_log(s)
        if not path:
            return
        try:
            calls = droid_trace.droid_session_calls(path)
        except OSError:
            return
        seen = s.get("droid_log_seen")
        if not isinstance(seen, int) or seen < 0:
            # No turn opened one (a resumed session, or a turn whose UserPromptSubmit
            # the plugin never saw): skip what came before rather than pulling an
            # old turn's failures into this one.
            seen = len(calls)
        for name, args, text, ok in calls[seen:]:
            if ok:
                continue
            g.fold(name, args, text, 1,
                   envelope=None,
                   thr=dict(thr, backstop_turns=None) if thr is not None else None,
                   judge=None)
        s["droid_log_seen"] = len(calls)

    # ---- PostToolUse ---------------------------------------------------------------------
    def _judge(self, thr, envelope):
        """The stuck judge, run in the background (`judge.AsyncJudge`): with the guard on, it
        makes every call to redirect but the backstop's. The hook only starts a job, and a later
        call picks up its verdict with the redirect already written, so the agent never waits.

        None before this repository has an envelope -- the guard does not act on a repository
        whose usual turns it has not learned (the rule fallback never acts without one either).
        While this agent's model calls are paused, or it has none (`sidecall.NO_SIDE_CALLS`),
        a judge that never answers: the turn is spared, as a missing verdict is, rather than
        redirected on the rule alone."""
        from .judge import AsyncJudge, NoVerdict
        if envelope is None:
            return None
        if self.host.name in sidecall.NO_SIDE_CALLS:
            return NoVerdict()
        # A local judge (`local_model`) needs no login, so it still answers while the host's
        # CLI is paused (signed out). Only the settings are read here, as this runs on every
        # tool call; the job checks that the model answers, and with none spares the turn.
        if (sidecall.paused(self.host.name, self.ctx.root)
                and not sidecall.local_routes("judge", self.ctx.config)):
            return NoVerdict()
        return AsyncJudge(self.ctx, self.sid, thr.get("judge_confidence"))

    def post_tool(self):
        if self.cfg.loopguard == "off" or self.host.is_subagent(self.p):
            return {}
        # The answer names the event it answers: Claude Code rejects a PostToolUseFailure answer
        # labelled PostToolUse ("Hook returned incorrect event name", 2.1.306) and drops it whole,
        # redirect and notice -- and a stuck turn's calls are mostly failures.
        event = self.p.get("hook_event_name") or "PostToolUse"
        s = self._session()
        if s.get("feedback_turn"):
            return {}                       # the feedback ask's own calls (`_feedback_turn`)
        key = self.host.turn_key(self.p)
        data = s.get("turn")
        if data and key and data.get("turn_key") and data["turn_key"] != key:
            self._close_turn(s, stopped_normally=False)     # a turn we never saw end
            data = None
        g = loopguard.TurnGuard(data=data) if data else loopguard.TurnGuard(turn_key=key)
        name, args, text, code = self.host.tool_call(self.p)
        tracker = loopguard.load_envelope(self.store, level=self.cfg.loopguard_aggr,
                                      overrides=self.cfg.loopguard_thresholds)
        envelope = tracker.envelope
        thr = loopguard.thresholds(tracker, self.cfg.loopguard_thresholds)
        # The judge is woken only by a sign of trouble -- a repeated failure, or dense errors --
        # once a turn has run `min_turns` calls; never merely because the turn outran this
        # repository's usual length, which interactive turns do all the time (the experiments'
        # agents ran under a turn cap, hence their envelope gate).
        thr = dict(thr, gate_over_envelope=False,
                   gate_min_turns=max(thr["gate_min_turns"], thr["min_turns"]))
        # On Droid 1.12.x PostToolUse fires only for successes, so a failed call
        # never reaches this fold: recover the failures the session log shows
        # before judging this call, or the judge never wakes on a failure loop.
        self._reconcile_droid_failures(s, g, thr)
        decision = g.fold(name, args, text, code, envelope=envelope, thr=thr,
                          judge=self._judge(thr, envelope),
                          nudge_budget=self.cfg.loopguard_nudges)
        # A queued call's hook has already answered, so a decision reached on it waits, untouched
        # and uncounted, for the turn's next call: acting on it here would spend the turn's redirect
        # on an answer no one reads.
        if self.replaying:
            g.held = g.held or decision
            decision = None
        elif g.held:
            decision, g.held = g.held, None
        out = {}
        if decision:
            action, reason = decision
            short = reason.split(":")[0]
            if action == "nudge":
                body = g.nudge_body(envelope)
                g.after_nudge()
                s["nudges"] = int(s.get("nudges", 0)) + 1
                self._log("nudge", reason=reason, tool_calls=g.cum_turns, envelope=envelope)
                if not self.cfg.shadow:
                    out = merge_outputs(
                        self.host.context(event, body),
                        self.host.notice(f"TokenEconomizer nudged this turn ({short}): the "
                                         f"same failure kept recurring."))
            elif action == "abort" and not g.abort_delivered:
                # Still stuck after the redirect. The plugin never stops a turn itself -- the
                # agents' hooks cannot all do it, and the person decides -- so the last rung is
                # a notice that says how to stop it, the same on every agent and in every mode.
                g.abort_delivered = True
                s["aborts"] = int(s.get("aborts", 0)) + 1
                self._log("abort", reason=reason, tool_calls=g.cum_turns, envelope=envelope,
                          delivered="notice")
                if not self.cfg.shadow:
                    headless = self.ctx.is_headless(self.host.transcript(self.p))
                    text = (f"TokenEconomizer: this turn still looks stuck after a redirect "
                            f"({short}, {g.cum_turns} tool calls). {self.host.stop_hint(headless)}")
                    out = self.host.notice(text)
                    if self.host.relays_notices:
                        # Where the agent keeps hook messages out of the person's view, the
                        # model passes the notice on in its reply, which they do see.
                        out = merge_outputs(out, self.host.context(event, self.host.relay(text)))
        s["turn"] = g.to_dict()
        self._save(s)
        return out

    # ---- SessionEnd ---------------------------------------------------------------------
    def session_end(self):
        # An end with no start and no session log is no session to learn from: Codex 0.163.0
        # sends one for a thread that never ran a prompt (`codex debug prompt-input`), and
        # recording it would only leave an unreadable fold in the ledger.
        tp = self.host.transcript(self.p)
        if not os.path.exists(self.store.path(self._sess_name())) and not (
                tp and os.path.exists(tp)):
            return {}
        s = self._session()
        self._close_turn(s, stopped_normally=self.host.completed_at_end(self.p))
        if self.host.name == "hermes":
            for key in ("hermes_catalog", "hermes_used", "hermes_removed"):
                if key in self.p:
                    s[key] = self.p[key]
        s["ended"] = time.time()
        s["end_reason"] = self.p.get("reason")
        self._save(s)
        fold.spawn_fold(self.ctx, [self.sid])
        return {}
