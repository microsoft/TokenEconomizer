"""`te feedback`: a short form about the plugin, pre-filled with a summary of what it did.

Nothing here sends anything. `te feedback` prints the summary and a link to the project's form
with the summary filled in, and opens the link in a browser where there is one to open; the
person reads, edits or deletes what is filled in, answers, and submits it there, or does not.

The summary is counts only, built from this repository's state for this agent: sessions,
prompts, tokens, the plugin's own overhead, what each mechanism did (facts injected, tools left
out, turns redirected), and what the person kept or undid (tools given back, facts forgotten,
the settings in effect). It carries no repository name, path, remote, command, fact text, tool
name or session id. `stack` names the build files at the repository's top level by ecosystem
(`python`, `node`, ...), nothing more.

At a session start (`controller`), a one-line ask points to the command, once enough has
happened in the repository to have a view on: `ASK_AFTER_SESSIONS` sessions of the plugin's own,
at least one of which it visibly acted in. It is said at most once per `REPO_GAP_DAYS` per
repository, once per `GLOBAL_GAP_DAYS` across repositories and agents, `MAX_ASKS` times in all,
and never again once `te feedback` has run; `feedback=off` turns it off.
"""
import glob
import json
import os
import shutil
import subprocess
import sys
import time
from collections import Counter
from urllib.parse import urlencode, quote

from . import accounting, denylist
from .store import Store

FORM_URL = ("https://docs.google.com/forms/d/e/"
            "1FAIpQLSfeAvjSm4W-rXuTJmCHlrSqeS4Y82dfwkhrAwKZLaa3s-75CQ/viewform")
ENTRY_SUMMARY = "entry.1484937071"     # "Activity summary": filled in here
ENTRY_USEFUL = "entry.1844855551"      # "Is TokenEconomizer genuinely useful?": the person's
# The form's own option texts; a pre-filled choice must match one exactly.
USEFUL = {"yes": "Yes", "somewhat": "Somewhat", "no": "No", "cant-tell": "Can't tell yet"}
VERSION = "v1"                         # the summary's format, so a later one can change it

ASK_AFTER_SESSIONS = 10
REPO_GAP_DAYS = 30
GLOBAL_GAP_DAYS = 7
MAX_ASKS = 3
CHECK_EVERY_S = 86400                  # past ASK_AFTER_SESSIONS, the ledger is re-read daily at most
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


def form_url(line, useful=None):
    """The form's address with the summary, and the person's answer if given, filled in."""
    params = {"usp": "pp_url", ENTRY_SUMMARY: line}
    if useful:
        params[ENTRY_USEFUL] = USEFUL[useful]
    return FORM_URL + "?" + urlencode(params, quote_via=quote)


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
                or now - float(doc.get("last_ask", 0) or 0) < GLOBAL_GAP_DAYS * 86400)


def acted(records):
    """Whether the plugin did something a person could have seen in these sessions."""
    led = accounting.summarize(records)
    return bool(led["injected_sessions"] or led["nudges"] or led["aborts"]
                or any(r.get("untool_applied") for r in records
                       if r.get("kind") == "session" and not r.get("imported")))


def ask(ctx, seen, command, config_command, now=None):
    """The line to show at this session start, or None; when there is one, it is recorded as
    said (`seen`, the repository's `notices.json`, and the state root's `feedback.json`).
    The cheap checks come first: once the ask has been made or answered, the ledger is not read."""
    now = now or time.time()
    if now - float(seen.get("feedback_asked", 0) or 0) < REPO_GAP_DAYS * 86400:
        return None
    root = Store(ctx.root)
    if not _due(_read_state(root), now):
        return None
    # The ledger is read again only once it has grown (a session was folded since), and, once
    # it holds enough sessions with nothing yet to ask about, at most daily.
    try:
        size = os.path.getsize(ctx.store.path("ledger.jsonl"))
    except OSError:
        return None
    last = seen.get("feedback_checked")
    last = last if isinstance(last, dict) else {}
    if size == last.get("size") or (int(last.get("sessions", 0) or 0) >= ASK_AFTER_SESSIONS
                                    and now - float(last.get("at", 0) or 0) < CHECK_EVERY_S):
        return None
    records = [r for r in ctx.store.read_lines("ledger.jsonl") if r.get("kind") == "session"
               and not r.get("imported")]
    seen["feedback_checked"] = {"at": now, "size": size, "sessions": len(records)}
    if len(records) < ASK_AFTER_SESSIONS or not acted(records):
        return None
    # Another repository's session may have asked since the read above: decide again under the
    # lock, so two sessions starting together do not both ask.
    with root.locked("feedback"):
        doc = _read_state(root)
        if not _due(doc, now):
            return None
        doc["asks"] = int(doc.get("asks", 0) or 0) + 1
        doc["last_ask"] = now
        root.write(STATE, doc)
    seen["feedback_asked"] = now
    return (f"TokenEconomizer has run in {ctx.repo.label} for {len(records)} sessions. If you "
            f"have a minute, tell us how it went: `{command}` opens a short form with a summary "
            f"of what it did filled in; nothing is sent unless you submit it. "
            f"`{config_command} set feedback=off` stops these asks.")
