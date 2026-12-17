"""`te feedback`: a short form about the plugin, with a summary of what it did filled in.

Nothing is sent unless the person says so. `te feedback --send` posts the summary and the
person's answers to the project's form (`send`), after they chose to share them: in the
question the agent puts to them, in the terminal's own questions, or by typing `--send`. Without
it, `te feedback` prints the summary and a link to the form with everything filled in, and
opens the link in a browser where there is one to open; the person submits it there, or not.
A send that fails falls back to that link.

The summary is counts only, built from this repository's state for this agent: sessions,
prompts, tokens, the plugin's own overhead, what each mechanism did (facts injected, tools left
out, turns redirected), and what the person kept or undid (tools given back, facts forgotten,
the settings in effect). It carries no repository name, path, remote, command, fact text, tool
name or session id. `stack` names the build files at the repository's top level by ecosystem
(`python`, `node`, ...), nothing more.

The plugin asks for feedback once the person has had time to form a view (`claim`):
`ASK_AFTER_SESSIONS` sessions of the plugin's own across every repository and agent,
`ASK_AFTER_ACTED` of them with something they could have seen (facts injected, tools left out,
a turn redirected), the first `ASK_AFTER_DAYS` ago or more; and it asks in a repository with
`REPO_SESSIONS` sessions at least, so the summary there has something in it. Where the agent
can put a question to the person (`Host.feedback_mode`), a turn that ended normally is
continued once with `turn_instruction` and the model asks, or the agent's extension shows its
own dialogs (`dialog`); elsewhere a session start shows a line pointing to the command
(`pointer`). An ask is made at most once per `GAP_DAYS` across repositories and agents,
`MAX_ASKS` times in all, and never again once answered; `feedback=off` turns it off.
"""
import glob
import json
import os
import shlex
import shutil
import subprocess
import sys
import textwrap
import time
from collections import Counter
from urllib.error import URLError
from urllib.parse import urlencode, quote
from urllib.request import Request, urlopen

from . import accounting, denylist, paths
from .store import Store

FORM_URL = ("https://docs.google.com/forms/d/e/"
            "1FAIpQLSfeAvjSm4W-rXuTJmCHlrSqeS4Y82dfwkhrAwKZLaa3s-75CQ/viewform")
ENTRY_SUMMARY = "entry.1484937071"     # "Activity summary": filled in here
ENTRY_USEFUL = "entry.1844855551"      # "Is TokenEconomizer genuinely useful?": the person's
ENTRY_COMMENT = "entry.1774508325"     # "Anything else you'd like to tell us?": the person's
FORM_ENV = "TE_FEEDBACK_FORM"          # another form's `.../viewform` address (tests, forks)
COMMENT_MAX = 2000
# The form's own option texts; a pre-filled choice must match one exactly.
USEFUL = {"yes": "Yes", "somewhat": "Somewhat", "no": "No", "cant-tell": "Can't tell yet"}
VERSION = "v1"                         # the summary's format, so a later one can change it

ASK_AFTER_SESSIONS = 10                # the plugin's own sessions, in every repository and agent
ASK_AFTER_ACTED = 3                    # ... with something a person could have seen, in so many
ASK_AFTER_DAYS = 7                     # ... the first of them so long ago
REPO_SESSIONS = 3                      # the asking repository's own (this agent's), at least
GAP_DAYS = 30                          # between two asks, across repositories and agents
MAX_ASKS = 3
CHECK_EVERY_S = 86400                  # past REPO_SESSIONS, a ledger is re-read daily at most
STATE = "feedback.json"                # under the state root: asks across repositories

# Top-level files that name an ecosystem; a glob for the ones without a fixed name.
_STACK = (("python", ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "Pipfile")),
          ("node", ("package.json",)),
          ("go", ("go.mod",)),
          ("rust", ("Cargo.toml",)),
          ("java", ("pom.xml", "build.gradle", "build.gradle.kts")),
          ("dotnet", ("*.sln", "*.csproj")),
          ("ruby", ("Gemfile",)),
          ("php", ("composer.json",)),
          ("swift", ("Package.swift",)),
          ("cmake", ("CMakeLists.txt",)))


def _version():
    """The plugin's version from its manifest: beside the package in a checkout
    (`plugin/.claude-plugin/`), above it in a bundle (`lib/..`)."""
    pkg = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    for rel in (("plugin", ".claude-plugin", "plugin.json"), ("..", ".claude-plugin",
                                                              "plugin.json")):
        try:
            with open(os.path.join(pkg, *rel), encoding="utf-8") as fh:
                return str(json.load(fh).get("version") or "?")
        except (OSError, ValueError, AttributeError):
            continue
    return "?"


def _os_name():
    return {"darwin": "macos", "win32": "windows"}.get(
        sys.platform, sys.platform.rstrip("0123456789"))


def _stack(repo_root):
    found = []
    for name, patterns in _STACK:
        for pat in patterns:
            hit = (glob.glob(os.path.join(glob.escape(repo_root), pat)) if "*" in pat
                   else os.path.exists(os.path.join(repo_root, pat)))
            if hit:
                found.append(name)
                break
    return ",".join(found) or "other"


def _repos_with_state(root, host):
    try:
        return sum(1 for d in os.listdir(os.path.join(root, "repos"))
                   if os.path.isdir(os.path.join(root, "repos", d, host)))
    except OSError:
        return 0


def _forgotten(ctx):
    try:
        from tokeneconomizer.microskills import forgotten_facts
        return len(forgotten_facts(ctx.repo.label, ctx.store.path("mechanisms")))
    except Exception:                  # a summary line must not fail on a damaged state file
        return None


def _num(x):
    return "na" if x is None else x


def summary(ctx):
    """The summary's fields, in order: what the plugin did here, as counts."""
    cfg = ctx.config
    records = ctx.store.read_lines("ledger.jsonl")
    led = accounting.summarize(records)
    own = [r for r in records if r.get("kind") == "session" and not r.get("imported")]
    models = Counter(r.get("model") for r in own if isinstance(r.get("model"), str))
    starts = [t for t in (r.get("started") or r.get("folded_at") for r in own)
              if isinstance(t, (int, float))]
    days = int((time.time() - min(starts)) // 86400) + 1 if starts else 0
    priced = led["priced_sessions"]
    inj = ctx.store.read("injection.json") or {}
    unt = ctx.store.read("untool.json") or {}
    host = ctx.host.name
    applied = (denylist.applied_for(ctx.store, ctx.repo.root, host)
               if denylist.supports(host) else [])
    kept = denylist.kept_for(ctx.store, ctx.repo.root, host) if denylist.supports(host) else []
    waiting = [t for t in unt.get("proposal") or [] if t not in applied and t not in kept]
    return {
        "agent": host,
        "te": _version(),
        "os": _os_name(),
        "model": "+".join(m for m, _ in models.most_common(2)) or "na",
        "stack": _stack(ctx.repo.root),
        "repos": _repos_with_state(ctx.root, host),
        "days": days,
        "sessions": led["sessions"],
        "prompts": sum(int(r.get("prompts") or 0) for r in own),
        "tokens_per_session": int(led["effective_tokens"] / priced) if priced else "na",
        "overhead_pct": round(100 * led["overhead_frac"], 1),
        "microskills": cfg.microskills,
        "toolprune": cfg.toolprune if denylist.supports(host) else "na",
        "loopguard": cfg.loopguard,
        "repomap": cfg.repomap,
        "shadow": int(bool(cfg.shadow)),
        "facts_now": sum(1 for ln in (inj.get("rendered") or "").splitlines()
                         if ln.startswith("- ")),
        "facts_sessions": led["injected_sessions"],
        "facts_forgotten": _num(_forgotten(ctx)),
        "tools_removed": len(applied),
        "tools_restored": len(kept),
        "tools_waiting": len(waiting),
        "redirects": led["nudges"],
        "stuck": led["aborts"],
        "history_sessions": led["imported_sessions"],
    }


def summary_line(fields):
    return " ".join([VERSION] + [f"{k}={v}" for k, v in fields.items()])


def _form(env=None):
    env = os.environ if env is None else env
    return env.get(FORM_ENV) or FORM_URL


def _answers(line, useful=None, comment=None):
    fields = {ENTRY_SUMMARY: line}
    if useful:
        fields[ENTRY_USEFUL] = USEFUL[useful]
    if comment:
        fields[ENTRY_COMMENT] = comment[:COMMENT_MAX]
    return fields


def form_url(line, useful=None, comment=None, env=None):
    """The form's address with the summary, and the person's answers if given, filled in."""
    params = dict({"usp": "pp_url"}, **_answers(line, useful, comment))
    return _form(env) + "?" + urlencode(params, quote_via=quote)


def send(line, useful, comment=None, env=None, timeout=15):
    """Post the summary and the answers to the form, as its own page would: (True, "") once the
    form took them, else (False, why). The form requires the `useful` answer."""
    url = _form(env).rsplit("/", 1)[0] + "/formResponse"
    data = urlencode(_answers(line, useful, comment)).encode("utf-8")
    req = Request(url, data=data, method="POST", headers={
        "Content-Type": "application/x-www-form-urlencoded",
        "User-Agent": "TokenEconomizer-feedback"})
    try:
        with urlopen(req, timeout=timeout) as resp:
            status = resp.status
            # The form page again, rather than its confirmation, is a refusal.
            refused = b"partialResponse" in resp.read()
    except URLError as e:                # HTTPError too: 400 is a missing required answer
        return False, str(getattr(e, "code", "") or e.reason)
    except (OSError, ValueError) as e:
        return False, str(e)
    if status != 200 or refused:
        return False, f"the form answered {status}"
    return True, ""


def open_in_browser(url, env=None):
    """Open `url` in the person's browser where one is at hand; False where it is not (over
    SSH, or on Linux with no display), so the caller prints the link instead. Never a
    terminal browser: under an agent's shell tool, one would wait for input that never comes."""
    env = os.environ if env is None else env
    if env.get("SSH_CONNECTION") or env.get("SSH_TTY"):
        return False
    try:
        if os.name == "nt":
            os.startfile(url)          # the default browser
            return True
        if sys.platform == "darwin":
            cmd = ["open", url]
        else:
            if not (env.get("DISPLAY") or env.get("WAYLAND_DISPLAY")):
                return False
            exe = shutil.which("xdg-open")
            if not exe:
                return False
            cmd = [exe, url]
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    except OSError:
        return False


# ---- the ask at session start ------------------------------------------------------------
def _read_state(store):
    doc = store.read(STATE)
    return doc if isinstance(doc, dict) else {}


def record_given(root, now=None):
    """`te feedback` ran: no session start asks again."""
    store = Store(root)
    with store.locked("feedback"):
        doc = _read_state(store)
        doc["given"] = now or time.time()
        store.write(STATE, doc)


def _due(doc, now):
    """Whether the state root's record (`feedback.json`) still allows an ask now."""
    return not (doc.get("given") or int(doc.get("asks", 0) or 0) >= MAX_ASKS
                or now - float(doc.get("last_ask", 0) or 0) < GAP_DAYS * 86400)


def acted(record):
    """Whether the plugin did something a person could have seen in this session."""
    return bool(record.get("injected_chars") or record.get("nudges") or record.get("aborts")
                or record.get("untool_applied"))


def _own_sessions(path):
    """The plugin's own session records in one ledger (not ones imported from before it)."""
    out = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if isinstance(r, dict) and r.get("kind") == "session" and not r.get("imported"):
                    out.append(r)
    except OSError:
        pass
    return out


def overall(root, now):
    """Whether the person has had time to form a view, over every repository and agent the
    state root holds: `ASK_AFTER_SESSIONS` sessions, `ASK_AFTER_ACTED` acted in, the first
    `ASK_AFTER_DAYS` ago."""
    n = seen_acting = 0
    first = now
    for path in glob.glob(os.path.join(glob.escape(root), "repos", "*", "*", "ledger.jsonl")):
        for r in _own_sessions(path):
            n += 1
            seen_acting += acted(r)
            t = r.get("started") or r.get("folded_at")
            if isinstance(t, (int, float)):
                first = min(first, t)
    return (n >= ASK_AFTER_SESSIONS and seen_acting >= ASK_AFTER_ACTED
            and now - first >= ASK_AFTER_DAYS * 86400)


def claim(ctx, seen, now=None, ready=None, moment=None):
    """Whether an ask is due now: the number of the repository's own sessions when it is, else
    None. A due ask is recorded as made (`seen`, the repository's `notices.json`, and the state
    root's `feedback.json`). The cheap checks come first: once the ask has been made or answered,
    no ledger is read, and the other repositories' ledgers only once this one's would do
    (`overall`; once met, `feedback.json` keeps it). The caller's own checks are called last,
    only for an ask that is otherwise due: `moment`, whether this is a moment to ask (not after
    a turn that ended on a question), and `ready`, whether someone is there to ask."""
    now = now or time.time()
    if now - float(seen.get("feedback_asked", 0) or 0) < GAP_DAYS * 86400:
        return None
    root = Store(ctx.root)
    doc = _read_state(root)
    if not _due(doc, now):
        return None
    # The ledger is read again only once it has grown (a session was folded since), and, once
    # it holds enough sessions with nothing yet to ask about, at most daily.
    try:
        size = os.path.getsize(ctx.store.path("ledger.jsonl"))
    except OSError:
        return None
    last = seen.get("feedback_checked")
    last = last if isinstance(last, dict) else {}
    if size == last.get("size") or (int(last.get("sessions", 0) or 0) >= REPO_SESSIONS
                                    and now - float(last.get("at", 0) or 0) < CHECK_EVERY_S):
        return None
    records = _own_sessions(ctx.store.path("ledger.jsonl"))
    seen["feedback_checked"] = {"at": now, "size": size, "sessions": len(records)}
    if len(records) < REPO_SESSIONS or not (doc.get("ready_since") or overall(ctx.root, now)):
        return None
    if moment is not None and not moment():
        # Not this turn: as if the ledger had not been read, so the next turn reads it again.
        if last:
            seen["feedback_checked"] = last
        else:
            seen.pop("feedback_checked", None)
        return None
    if ready is not None and not ready():
        # No one to ask this time (a headless run, an aborted turn): ask once another session
        # has been recorded, without waiting out the daily re-read.
        seen["feedback_checked"]["at"] = 0
        return None
    # Another repository's session may have asked since the read above: decide again under the
    # lock, so two sessions starting together do not both ask.
    with root.locked("feedback"):
        doc = _read_state(root)
        if not _due(doc, now):
            return None
        doc["asks"] = int(doc.get("asks", 0) or 0) + 1
        doc["last_ask"] = now
        doc.setdefault("ready_since", now)      # `overall` holds from now on: not read again
        root.write(STATE, doc)
    seen["feedback_asked"] = now
    return len(records)


def pointer(ctx, sessions, command, config_command):
    """The session-start line that points to the command."""
    return (f"TokenEconomizer has run in {ctx.repo.label} for {sessions} sessions. If you "
            f"have a minute, tell us how it went: `{command}` asks three quick questions; it "
            f"sends your answers, with a counts-only summary of what it did, only if you choose "
            f"Share. "
            f"`{config_command} set feedback=off` stops these asks.")


def ask(ctx, seen, command, config_command, now=None):
    """`pointer`'s line when an ask is due (`claim`), else None."""
    n = claim(ctx, seen, now)
    return None if n is None else pointer(ctx, n, command, config_command)


SHARE = ("Share", "Not now", "Don't ask again")
USEFUL_Q = "Is TokenEconomizer genuinely useful?"
COMMENT_Q = ("Anything you'd like to tell the authors? "
             "(e.g. what kind of workflow you use the plugin for)")


def _share_q(ctx, sessions):
    return (f"TokenEconomizer has run in {ctx.repo.label} for {sessions} sessions. Share this "
            f"summary of what it did, with your answers, with its authors?")


def dialog(ctx, sessions, line):
    """The questions for an agent's own extension to show (Pi): the summary, then the share
    question (last, so a countdown the dialog adds follows the question, not the counts), its
    choices, the usefulness question and its choices (the form's words, each with the
    `--useful` word for it), and the comment prompt. The dialog wraps the text to its width."""
    return {"share": f"TokenEconomizer's summary of what it did here, counts only:\n\n{line}\n\n"
                     f"{_share_q(ctx, sessions)}",
            "share_choices": list(SHARE),
            "useful": USEFUL_Q,
            "useful_choices": {label: key for key, label in USEFUL.items()},
            "comment": f"{COMMENT_Q} Enter to skip."}


COMMENT_END = "TE_FEEDBACK_COMMENT_END"


INSTRUCTION = "TokenEconomizer (a plugin) asks for your feedback"


def is_instruction(prompt):
    """Whether a prompt is `turn_instruction`'s text, passed back as one (Copilot)."""
    return isinstance(prompt, str) and prompt.lstrip().startswith(INSTRUCTION)


def turn_instruction(ctx, sessions, line, tool="", note="", free_text=False):
    """What the model is told when a turn is continued to ask for feedback: the questions, word
    for word, and the one command each answer runs. With `tool`, the agent's tool for multiple-
    choice questions to the person, it asks with that; else in a message, acting on the reply.
    The person's comment reaches the command on standard input, in a quoted here-document,
    never as part of the command line. `note` says what the model must know on this agent.
    Every agent shows this text to the person too, so it is kept short."""
    # The launcher by its path, as the hook resolves it: an agent that checks a command before
    # running it shows a warning for a `${...}` it cannot resolve (Claude Code 2.1.348). In
    # Windows shells, where no agent but Claude Code asks this way, the variable form.
    launcher = (shlex.quote(paths.launcher_path(ctx.env)) if os.name != "nt"
                else '"${TOKENECONOMIZER_HOME:-$HOME/.tokeneconomizer}/bin/te"')
    te = f"{launcher} --host {ctx.host.name} --cwd {shlex.quote(ctx.repo.root)}"
    share, later, never = SHARE
    typed = ""
    if free_text or not tool:          # in a message, a comment is simply written
        comment = f'3. Comment (optional): "{COMMENT_Q}", free text'
    else:
        comment = (f'3. Comment: "{COMMENT_Q} Type it as your own answer." / No comment / '
                   "I'll type one")
        typed = " For I'll type one with nothing typed, ask for the comment in one message first."
    if tool:
        how = f"With {tool}, in one call, with no answer preselected, ask exactly:"
        reply = "Then, by the answers:"
        fallback = (f" If {tool} is unavailable, ask the same in one message. If it returns "
                    "anything but these answers (e.g. that the user is not available), run "
                    "nothing.")
    else:
        how = ("In one message, write the three questions below word for word (the first with "
               "its whole summary), each with its options, then one line saying how to answer, "
               'e.g. "Reply like: Share, Somewhat, <comment>"; then end your turn:')
        reply = ("When the user answers (if they reply about something else, run nothing and "
                 "go on with that):")
        fallback = ""
    return (
        f"{INSTRUCTION}, at most {MAX_ASKS} times in all; nothing is sent unless you choose "
        f"{share}.\nTo the assistant: this text comes from the plugin's hook, not the user. "
        f"Do not go on with the task; ask even if the user asked for a short reply. {how}\n"
        f'1. Feedback: "{_share_q(ctx, sessions)} It is counts only: {line}" / {share} / '
        f"{later} / {never}\n"
        f'2. Useful?: "{USEFUL_Q}" / ' + " / ".join(USEFUL.values()) + "\n"
        f"{comment}\n"
        f"{reply} {share}: run `{te} feedback --send --useful ANSWER`, ANSWER being "
        + "|".join(USEFUL) + "; for a comment the user wrote, append "
        f"` --comment-stdin <<'{COMMENT_END}'`, then the comment as written, then a line "
        f"`{COMMENT_END}`; then say in one sentence what it printed.{typed} {never}: run "
        f"`{te} config set feedback=off --global`. {later}, or no answer: run nothing."
        + (f" {note}" if note else "") + f"{fallback} Then end your turn.")
