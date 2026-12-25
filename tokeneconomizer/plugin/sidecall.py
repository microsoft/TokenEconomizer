"""Side calls -- the proposer, the stuck judge, the nudge writer -- on the user's own agent.

The mechanisms call an optimizer as `runner(prompt, model) -> (text, effective_tokens)`
(`runner.AgentRunner.optimizer_call`). In the harness that call went to the agent's model through
the harness's own routing. Here it goes through the host CLI the user is already signed in to,
so no extra API key is needed and the call is billed where the session is:

  * Claude Code: `claude -p --output-format json --tools "" --max-turns 1`, with none of the
    person's MCP servers (`--strict-mcp-config` and an empty `--mcp-config`, where the CLI has
    them), on `paid_model` (default `haiku`). This is a deliberate departure from the
    experiments, which ran every optimizer call on the agent's own model so overhead could not
    look cheaper than the arm it was charged to; in a user's session the cheapest capable model
    is the right default, and the ledger records the real cost either way.
  * Codex: `codex exec --json --disable hooks --ephemeral -s read-only`. Each such call carries
    Codex's full base prompt (~25k tokens, mostly cached) on the user's plan quota, one reason
    micro-skills (whose proposer calls it) defaults off and the loop guard's judge is woken
    only by a sign of trouble.
  * Copilot CLI: `copilot -p` as a pure text completion, as `te_harness.copilot.optimizer_call`
    runs it: a neutral cwd, no custom instructions, no built-in MCP server, every tool denied
    and excluded. Its usage is read from the call's own session log (`result.sessionId` ->
    `session-state/<id>/events.jsonl`), the same `session.shutdown` the ledger prices sessions
    from. The model is `copilot_model`'s choice: under BYOK, Copilot has no router to fall back
    on, and `COPILOT_MODEL=auto` -- a common setting, the subscription's router -- made the call
    answer nothing (1.0.83, an Anthropic provider).
  * Pi: `pi --print --mode json` with nothing loaded but the model -- no tools, extensions,
    skills, prompt templates, context files, MCP servers or saved session. With no `paid_model`
    it runs on the person's own default provider and model, under whatever login Pi holds for
    it (a subscription signed in with `/login`, or an API key). A model whose provider an
    extension registers needs that extension loaded (`pi_extensions`); `pi_cli` names the `pi`
    to run, where the first on PATH is a wrapper the calls should not go through. oh-my-pi's
    `omp` runs the same flags (`pi_cli` again): it is preferred inside an omp session, else
    used with no `pi` on PATH, and only from 19.2.0, where `--no-tools` loads no MCP either
    (see `_omp_mcp_off`).

  * opencode: `opencode run --format json` in a throwaway directory, on the person's default
    model, with `bash`, `edit`, `webfetch` and `websearch` denied, no other plugin (`--pure` on
    1.x, `--standalone` on 2.x) and its session deleted afterwards.
  * Grok: `grok -p <prompt> --output-format json` in a throwaway directory, on the person's default
    model, with only the read-only `read_file` tool allowed (`--tools read_file`), grok's MCP
    dispatchers removed (`--disallowed-tools`) and the shell, edit, write, web and subagent
    tools denied (`--deny`); no approval flag is passed. It leaves a session under
    `~/.grok/sessions/`, which no hook tracks (they do nothing under `TE_SIDECALL`).
  * Antigravity: none. `agy` has no option that runs a turn without tools, and a side call's
    prompt holds text a repository controls, so its micro-skills keep to the LLM-free facts and
    its loop guard never asks a judge (`NO_SIDE_CALLS`).
  * Hermes: `hermes chat -Q --oneshot --source tool --ignore-rules --max-turns 1 -t bot_room` on
    the person's default model. Never `hermes -z`, which auto-approves dangerous commands: a side
    call's prompt holds text a repository controls, and this form offers it no tool. See
    `hermes_call` for why `TE_SIDECALL` is not how it avoids the plugin's hooks.
  * Factory Droid: `droid exec --output-format json --disable-builtin-skills --only-tools Read`,
    in a throwaway directory at Droid's default read-only autonomy, on the person's default
    model, with only the read-only `Read` tool allowed. OFF unless `droid_sidecall` is on (or
    `TE_DROID_SIDECALL=1`): Droid writes a session log of its own for the call, and cannot be
    left with no tool at all. Its usage is read from the call's result or from the settings file
    beside that log.
  * DeepSeek Harness: `dsh --profile headless --permission-mode read-only --json -` in a
    throwaway directory, with a `--patch` overlay that disables every tool row of the base
    profile (`dsh_overlay`), on the profile's default model unless `dsh_paid_model` names one. OFF unless `TE_DSH_SIDECALL=1`:
    the run writes a session log of its own under `~/.dsh/sessions`.

Every side call but Hermes's runs with `TE_SIDECALL=1`, which the plugin's hook entry point treats as "do
nothing": without it the nested agent would run this plugin's hooks and recurse. A call that
returns no reply -- a CLI that is not signed in, say -- leaves one line in the plugin's
errors.log, which `te doctor` shows. One that answered it is not signed in also pauses that
host's side calls (`paused`): every later call would fail the same way, and Copilot's leave an
empty session behind each time. One that answered that a usage limit is reached pauses them for
`LIMIT_PAUSE_S`. Nothing here runs unless micro-skills is on (the proposer)
or the loop guard is (the judge and the nudge writer).
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

from .. import trace
from . import accounting


def _obj(v):
    """`v` when it is a dict, else {}: agent CLI output is not schema-bound,
    so a nested non-object where an object is expected must be skipped, not
    trusted (#182)."""
    return v if isinstance(v, dict) else {}

TIMEOUT_S = 180


def _env():
    return dict(os.environ, TE_SIDECALL="1")


# What a CLI says when it is not signed in -- Copilot's "To authenticate, ... run the '/login'
# command" under BYOK, Claude Code's "Please run /login".
_SIGNED_OUT_RE = re.compile(r"To authenticate|/login\b|\b[Nn]ot (?:logged|signed) in")
# What a CLI says when the account is at its usage limit: Claude Code's "You've hit your limit"
# (or "session limit", "monthly spend limit"), "You're out of extra usage" and
# `usage_limit_reached`, Codex's "You've hit your usage limit". A rate limit (429) is not one:
# it can clear in seconds.
_USAGE_LIMIT_RE = re.compile(r"usage[_ ]limit[_ ]reached"
                             r"|\bhit your (?:(?!rate )[^.\n]){0,40}?limit\b"
                             r"|\bout of (?:extra usage|usage credits)", re.IGNORECASE)
# How long such an answer pauses the calls. The reset time is worded differently by each CLI, so
# it is not read: a call after each pause finds out.
LIMIT_PAUSE_S = 3600


def _log(text):
    """One entry in the plugin's errors.log, which `te doctor` shows."""
    import time
    from .paths import state_root
    try:
        root = state_root()
        os.makedirs(root, exist_ok=True)
        with open(os.path.join(root, "errors.log"), "a", encoding="utf-8") as fh:
            fh.write(f"--- {time.strftime('%Y-%m-%dT%H:%M:%S')} {text}")
    except OSError:
        pass


def _noted(host, call):
    """`call`, with a side call that raises noted in errors.log before it propagates. Both
    callers catch it -- the judge records a short `runner-error`, the proposer skips its tick --
    so without this note a CLI that keeps failing would leave no trace of why. One line, and
    never the command: most hosts take the prompt on argv, a `TimeoutExpired` names its whole
    command, and `te doctor` prints this file's tail."""
    def run(prompt, model="agent"):
        try:
            return call(prompt, model)
        except subprocess.TimeoutExpired as e:
            _log(f"sidecall {host}: no reply (timed out after {e.timeout:g}s)\n")
            raise
        except subprocess.CalledProcessError as e:
            _log(f"sidecall {host}: no reply (exit {e.returncode})\n")
            raise
        except Exception as e:
            what = " ".join(str(e).split())[:200]
            _log(f"sidecall {host}: failed ({type(e).__name__}: {what})\n")
            raise
    run.__wrapped__ = call
    return run


def _no_reply(host, out):
    """Note a side call that came back empty, which nothing else would show -- as under
    Copilot's BYOK, which does not pass the provider's variables to the hooks that start it.
    A CLI that said it is not signed in pauses the host's side calls; one at its usage limit
    pauses them for `LIMIT_PAUSE_S`."""
    import time
    from .paths import state_root
    stderr = getattr(out, "stderr", "") or ""
    # Hermes says why on stdout, with a non-zero exit.
    tail = " ".join((stderr + " " + (getattr(out, "stdout", "") or "")).split())[-300:]
    _log(f"sidecall {host}: no reply (exit {getattr(out, 'returncode', '?')}) {tail}\n")
    said = stderr + (getattr(out, "stdout", "") or "")
    pause = {"at": time.time(), "reason": tail[-200:]}
    if not _SIGNED_OUT_RE.search(said):
        if not _USAGE_LIMIT_RE.search(said):
            return
        pause["until"] = pause["at"] + LIMIT_PAUSE_S
    try:
        path = _pause_path(host, state_root())
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(pause, fh)
    except OSError:
        pass


def _pause_path(host, root=None):
    from .paths import state_root
    return os.path.join(root or state_root(), "hosts", host, "sidecall.json")


def paused(host, root=None):
    """The pause on this host's side calls ({"at", "reason"}) since its CLI said it is not
    signed in, or None. One for a usage limit also has "until", and is over by then. `te config
    set` of `microskills` or `loopguard` lifts either (`resume`)."""
    import time
    try:
        with open(_pause_path(host, root), encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict) or not d.get("at"):
        return None
    return None if d.get("until") and time.time() >= d["until"] else d


def resume(host, root=None):
    """Lift the pause; True if there was one."""
    try:
        os.remove(_pause_path(host, root))
        return True
    except OSError:
        return False


# oh-my-pi from 19.2.0 turns MCP off itself: `--no-tools` (in PI_FLAGS below) is "allow only
# the built-in tools named in --tools; load no MCP, LSP, extensions, custom tools or memory".
# Before that a call still started the person's MCP servers and offered the model their tools
# (96 of them, verified live on 19.1.1), and omp's only MCP-off switch is an SDK option its own
# internal calls use (`enableMCP: false`), which the CLI cannot pass -- so those builds cannot
# host a side call.
_OMP_MCP_OFF_VERSION = (19, 2)
_OMP_VERSIONS = {}


def _omp_mcp_off(cli):
    """Whether this `omp`'s `--no-tools` turns MCP off too, read once per executable from
    `omp --version` (it says `omp/19.4.0`). Unreadable counts as no, so an old or broken `omp`
    is never chosen for a side call."""
    if cli not in _OMP_VERSIONS:
        try:
            out = subprocess.run([*program(cli), "--version"], capture_output=True,
                                 encoding="utf-8", errors="replace", timeout=30, env=_env(),
                                 stdin=subprocess.DEVNULL)
            m = re.search(r"(\d+)\.(\d+)", out.stdout or "")
            _OMP_VERSIONS[cli] = tuple(int(g) for g in m.groups()) if m else ()
        except (OSError, subprocess.SubprocessError):
            _OMP_VERSIONS[cli] = ()
    return _OMP_VERSIONS[cli][:2] >= _OMP_MCP_OFF_VERSION


def pi_cli():
    """The Pi executable side calls run: `pi` on PATH, else oh-my-pi's `omp`, the fork this
    plugin also serves -- and inside oh-my-pi (`OMPCODE=1`) `omp` first, so the calls go through
    the CLI the session runs in. An `omp` whose `--no-tools` does not turn MCP off (before
    19.2.0) is skipped: the call would offer the model the person's MCP tools. Falls back to
    `pi`, so the error stays the CLI-not-found one."""
    omp = shutil.which("omp")
    if omp and (os.environ.get("OMPCODE") or not shutil.which("pi")) and _omp_mcp_off(omp):
        return omp
    return shutil.which("pi") or "pi"


def claude_cli():
    """The Claude Code executable to start: `claude` on PATH (with PATHEXT on Windows, so a
    `claude.cmd` shim too), else the native installer's `~/.local/bin/claude` -- which is often
    not on PATH, a shell reaching it through an alias or a profile function that a subprocess
    does not see. Falls back to the bare name, so the error stays the CLI-not-found one."""
    found = shutil.which("claude")
    if found:
        return found
    exe = os.path.expanduser(os.path.join("~", ".local", "bin",
                                          "claude.exe" if os.name == "nt" else "claude"))
    return exe if os.path.isfile(exe) else "claude"


# How npm's `.cmd` shim for a CLI ends: its target and `%*`. A script runs through the program
# its shebang names -- `"%_prog%" "%dp0%\node_modules\...\cli.js" %*`, `_prog` being the
# `node.exe` beside the shim or else `node` -- and an executable directly,
# `"%dp0%\node_modules\...\cli.exe" %*`; pnpm and npm 6 spell the folder `%~dp0`.
_SHIM_TARGET_RE = re.compile(r'"%~?dp0%?\\([^"]+)"\s*%\*')
_SHIM_PROG_RE = re.compile(r'SET "_prog=([^"%]+)"')


def _shim_argv(path):
    """What the npm shim at `path` runs, as an argv ([program, script] or [executable]), or None
    when it is not one that can be read so."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return None
    targets = _SHIM_TARGET_RE.findall(text)
    if not targets:
        return None
    base = os.path.dirname(path)
    target = os.path.normpath(os.path.join(base, targets[-1].replace("\\", os.sep)))
    if not os.path.isfile(target):
        return None
    if target.lower().endswith(".exe"):
        return [target]
    m = _SHIM_PROG_RE.search(text)
    name = m.group(1) if m else "node"
    beside = os.path.join(base, name + ".exe")
    prog = beside if os.path.isfile(beside) else shutil.which(name)
    return [prog, target] if prog else None


def program(cli):
    """The argv that starts the agent CLI `cli` (a name or a path), with no shell in between.

    On Windows an npm-installed CLI is a `.cmd` shim, which `subprocess` does not find by its
    bare name (it reads no PATHEXT) and, started by its path, runs through cmd.exe -- which
    parses every argument again: a newline ends the command, `%VAR%` expands, and a quote left
    open lets `&` start another command. A side call's prompt is session content, so the shim is
    read for what it runs, and that is started directly. A batch file that cannot be read so is
    not run (FileNotFoundError, as for a CLI that is not installed)."""
    if os.name != "nt":
        return [cli]
    found = shutil.which(cli)
    if not found or os.path.splitext(found)[1].lower() not in (".cmd", ".bat"):
        return [found or cli]
    argv = _shim_argv(found)
    if argv is None:
        raise FileNotFoundError(f"{found}: a batch file that is not an npm shim, whose "
                                f"arguments cmd.exe would parse again")
    return argv


_HELP = {}


def _claude_help(cli):
    """`claude --help`, read once per executable: which flags this Claude Code has."""
    if cli not in _HELP:
        try:
            _HELP[cli] = subprocess.run([cli, "--help"], capture_output=True,
                                        encoding="utf-8", errors="replace", timeout=30,
                                        stdin=subprocess.DEVNULL).stdout or ""
        except (OSError, subprocess.SubprocessError):
            _HELP[cli] = ""
    return _HELP[cli]


def claude_flags(cli=None):
    """`--no-session-persistence` when this Claude Code has it: a side call or a measurement is
    not a session of the person's, and should not appear in their history (`claude --resume`)."""
    cli = cli or claude_cli()
    return ["--no-session-persistence"] if "--no-session-persistence" in _claude_help(cli) else []


def claude_no_mcp(cli, cwd):
    """`--strict-mcp-config` with an empty `--mcp-config`, when this Claude Code has them: a side
    call needs none of the person's MCP servers. `--tools ""` removes only the built-in tools,
    ToolSearch with them, so every MCP server stayed attached and its tools were sent in full:
    with 503 of them (31 servers, Claude Code 2.1.301) a one-line Haiku call came to ~570k
    effective tokens, ~14k without. The empty config is a file in the call's own directory, so no
    `claude.cmd` shim re-quotes it on Windows. Not for the catalog probes, which need the tools."""
    if "--strict-mcp-config" not in _claude_help(cli):
        return []
    path = os.path.join(cwd, "mcp.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"mcpServers": {}}, fh)
    return ["--strict-mcp-config", "--mcp-config", path]


def claude_safe_mode(cli):
    """`--safe-mode` when this Claude Code has it: a side call starts without the person's
    customizations -- CLAUDE.md, installed plugins and their hooks, skills, output styles --
    which it would otherwise load, pay for on every judge and proposer call, and run its hooks
    inside (#162). Auth, model selection and the settings file's `env` still apply (verified on
    2.1.329), so a provider set there is still the one called. Not for the catalog probes, which
    measure the person's real session."""
    return ["--safe-mode"] if "--safe-mode" in _claude_help(cli) else []


def claude_json(stdout):
    """The result object of a `claude -p --output-format json` run, {} when there is none. With
    `"verbose": true` in the person's settings (or `--verbose`), Claude Code prints the whole
    event list instead -- `system`, `assistant`, ..., `result` -- and its `result` event carries
    the fields the object would (#131). Taking the event, rather than passing
    `--settings '{"verbose":false}'`, needs no probe of which flags this Claude Code has."""
    try:
        data = json.loads(stdout or "{}")
    except ValueError:
        return {}
    if isinstance(data, list):
        data = next((ev for ev in reversed(data)
                     if isinstance(ev, dict) and ev.get("type") == "result"), {})
    return data if isinstance(data, dict) else {}


def claude_call(prompt, model="haiku", cli=None, timeout=TIMEOUT_S, effort=""):
    cli = cli or claude_cli()
    with tempfile.TemporaryDirectory(prefix="te-side-", ignore_cleanup_errors=True) as cwd:
        # `--mcp-config` takes several values, so an option follows it, never a bare argument.
        cmd = ([cli, "-p", "--output-format", "json", "--max-turns", "1", "--tools", ""]
               + claude_no_mcp(cli, cwd) + ["--model", model or "haiku"] + claude_flags(cli)
               + claude_safe_mode(cli)
               + (["--effort", effort] if effort and "--effort" in _claude_help(cli) else []))
        out = subprocess.run(cmd, input=prompt, capture_output=True,
                             encoding="utf-8", errors="replace", timeout=timeout, env=_env(),
                             cwd=cwd)
    data = claude_json(out.stdout)
    # An error result carries its message as `result` ("... Please run /login"): not a reply,
    # and a signed-out one pauses the host's side calls.
    failed = data.get("is_error") or not data.get("result")
    if failed:
        _no_reply("claude", out)
    usage = dict(data.get("usage") or {})
    usage["model"] = next(iter(data.get("modelUsage") or {}), None) or (model or "claude")
    eff, _ = accounting.effective(usage)
    return "" if failed else data["result"], eff


def codex_call(prompt, model="", cli="codex", timeout=TIMEOUT_S, effort=""):
    cmd = [*program(cli), "exec", "--json", "--disable", "hooks", "--ephemeral", "-s",
           "read-only", "--skip-git-repo-check"]
    if model:
        cmd += ["-m", model]
    if effort:
        cmd += ["-c", f'model_reasoning_effort="{effort}"']
    cmd.append(prompt)
    with tempfile.TemporaryDirectory(prefix="te-side-", ignore_cleanup_errors=True) as cwd:
        out = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace",
                             timeout=timeout, env=_env(), cwd=cwd)
    text, usage = "", None
    for line in (out.stdout or "").splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        item = _obj(ev.get("item"))
        if ev.get("type") == "item.completed" and item.get("type") == "agent_message":
            text = item.get("text") or text
        elif ev.get("type") == "turn.completed":
            usage = _obj(ev.get("usage")) or usage
    if not text:
        _no_reply("codex", out)
    eff = None
    if usage:
        inp = int(usage.get("input_tokens") or 0)
        cached = int(usage.get("cached_input_tokens") or 0)
        cw = int(usage.get("cache_write_input_tokens") or 0)
        eff, _ = accounting.effective({
            "input_tokens": max(0, inp - cached - cw), "cache_read_input_tokens": cached,
            "cache_creation_input_tokens": cw,
            # Codex's output_tokens already holds its reasoning_output_tokens.
            "output_tokens": int(usage.get("output_tokens") or 0),
            "model": model or "codex"})
    return text, eff


# Pi before 1.0 has no `--no-mcp` (and no built-in MCP to switch off); it rejects the flag.
PI_FLAGS = ("--print", "--mode", "json", "--no-session", "--no-tools", "--no-extensions",
            "--no-skills", "--no-prompt-templates", "--no-context-files", "--offline")

# The only flags a side call may leave out when the CLI rejects one: neither drop gives the
# call anything new (`--no-mcp` repeats what `--no-tools` already ensures -- Pi before 1.0 has
# no built-in MCP, and oh-my-pi from 19.2.0 loads none under `--no-tools`; a prompt template
# only picks the system prompt). Every other flag keeps a call whose prompt a repository
# controls tool-less, extension-less and print-mode, so it is never dropped: the run fails as
# it is rather than retry with the CLI's bash, edit and write tools back, or with `--mode`'s
# `json` left behind as a positional message.
_DROPPABLE_FLAGS = frozenset({"--no-mcp", "--no-prompt-templates"})

# A flag this CLI does not have: Pi says `Unknown option: --no-mcp`; oh-my-pi says
# `unknown flags: --no-prompt-templates, --no-mcp` (one line, any number of names).
_UNKNOWN_FLAG_RE = re.compile(r"unknown (?:option|flag)s?:?\s*(.*)", re.IGNORECASE)


def _unknown_flags(stderr):
    """The `--flags` a CLI's error names as unknown: the two Pi implementations do not have
    the same set (oh-my-pi drops `--no-prompt-templates` and `--no-mcp`), and probing `--help`
    would cost a second start. Which of them a side call may leave out is `_DROPPABLE_FLAGS`
    above, not this set."""
    m = _UNKNOWN_FLAG_RE.search(stderr or "")
    return set(re.findall(r"--[\w-]+", m.group(1))) if m else set()


def pi_extension_args(extensions):
    """`--extension <path>` for each extension a side call loads despite `--no-extensions` (Pi
    loads explicit ones still): a provider registered by an extension -- a company gateway, a
    package's -- has no model in the call otherwise. Paths are made absolute, since the call runs
    in a throwaway directory; `builtin:<name>` is passed as it is. `--no-tools` keeps any tools
    such an extension adds out of the call."""
    return [a for p in extensions or () for a in (
        "--extension",
        p if p.startswith("builtin:") else os.path.abspath(os.path.expanduser(p)))]


def pi_call(prompt, model="", cli="pi", timeout=TIMEOUT_S, extensions=()):
    model_args = ["--model", model] if model else []
    ext_args = pi_extension_args(extensions)
    exe = program(cli)
    flags = [*PI_FLAGS, "--no-mcp"]     # Pi before 1.0 and oh-my-pi reject the last one
    with tempfile.TemporaryDirectory(prefix="te-side-", ignore_cleanup_errors=True) as cwd:
        for _ in range(len(_DROPPABLE_FLAGS) + 1):
            cmd = [*exe, *flags, *ext_args, *model_args, "--", prompt]
            out = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace",
                                 timeout=timeout, env=_env(), cwd=cwd,
                                 stdin=subprocess.DEVNULL)
            unknown = _unknown_flags(out.stderr)
            if not unknown or not unknown <= _DROPPABLE_FLAGS:
                break   # nothing rejected, or a flag the call cannot lose: this run is it
            flags = [f for f in flags if f not in unknown]
    text, usage = trace.pi_json_reply(out.stdout)
    if not text:
        _no_reply("pi", out)
    eff = None
    if usage:
        usage.pop("cost_usd", None)
        usage["model"] = usage.get("model") or model or "pi"
        eff, _ = accounting.effective(usage)
    return text, eff


# A side call only answers, so what can change anything or reach out is denied. Its directory is
# an empty throwaway one, which is why the read-only tools are left alone: opencode 1.19.5 stalls
# at startup, with no output, when `read`, `task` or `*` is denied (it waits on a prompt nobody
# sees).
OPENCODE_CONFIG = json.dumps({"permission": {"bash": "deny", "edit": "deny", "webfetch": "deny",
                                             "websearch": "deny"},
                              "share": "disabled", "autoupdate": False})


_OC_FLAGS = {}


def opencode_flags(cli="opencode"):
    """The flags a side call adds, by what this opencode's `run --help` lists: `--pure` (1.x: no
    external plugins) and `--standalone` (2.x: a private server of its own, since plugins there
    run in a shared background service that does not inherit `TE_SIDECALL`, and the nested
    session would run this plugin's hooks)."""
    if cli not in _OC_FLAGS:
        try:
            help_text = subprocess.run([*program(cli), "run", "--help"], capture_output=True,
                                       encoding="utf-8", errors="replace", timeout=30,
                                       stdin=subprocess.DEVNULL).stdout
        except (OSError, subprocess.SubprocessError):
            help_text = ""
        _OC_FLAGS[cli] = [f for f in ("--pure", "--standalone") if f in help_text]
    return list(_OC_FLAGS[cli])


def opencode_call(prompt, model="", cli="opencode", timeout=TIMEOUT_S):
    """A side call through `opencode run`: no external plugins where the CLI can say so, every
    tool that changes anything denied, in a throwaway directory, on the person's own default
    model unless `model` names one. The session it creates is deleted afterwards, so it is not
    in their history."""
    model_args = ["--model", model] if model else []
    env = dict(_env(), OPENCODE_CONFIG_CONTENT=OPENCODE_CONFIG)
    exe = program(cli)
    with tempfile.TemporaryDirectory(prefix="te-side-", ignore_cleanup_errors=True) as cwd:
        # The message goes on stdin, never on argv: Windows stops a command line at 32,767
        # characters, and the proposer's prompt (eight task digests plus the facts) outgrows
        # that -- CreateProcess failed with WinError 206 before a session existed. `opencode
        # run` reads the message from stdin when it is given none (opencode 2.3.0).
        out = subprocess.run([*exe, "run", *opencode_flags(cli), "--format", "json",
                              *model_args],
                             input=prompt, capture_output=True, encoding="utf-8",
                             errors="replace", timeout=timeout, env=env, cwd=cwd)
        text, usage, sid = trace.opencode_run_reply(out.stdout)
        if sid:
            try:
                subprocess.run([*exe, "session", "delete", sid], capture_output=True,
                               timeout=30, env=env, cwd=cwd, stdin=subprocess.DEVNULL)
            except (OSError, subprocess.SubprocessError):
                pass
    if not text:
        _no_reply("opencode", out)
    eff = None
    if usage:
        usage.pop("cost_usd", None)
        usage["model"] = model or "opencode"
        eff, _ = accounting.effective(usage)
    return text, eff


def cursor_call(prompt, model="", cli="cursor-agent", timeout=TIMEOUT_S):
    """Use Cursor Agent's read-only Ask mode for optimizer calls in an empty directory.

    Cursor's current CLI JSON result does not expose token usage, so the call is useful for the
    judge/proposer but its cost remains unpriced in TokenEconomizer's ledger.
    """
    with tempfile.TemporaryDirectory(prefix="te-side-", ignore_cleanup_errors=True) as cwd:
        cmd = [*program(cli), "--print", "--output-format", "json", "--mode", "ask", "--trust"]
        if model:
            cmd += ["--model", model]
        cmd.append(prompt)
        out = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace",
                             timeout=timeout, env=_env(), cwd=cwd, stdin=subprocess.DEVNULL)
    try:
        data = json.loads(out.stdout or "{}")
    except ValueError:
        data = {}
    text = data.get("result") if isinstance(data, dict) else ""
    if not text:
        _no_reply("cursor", out)
    return text or "", None


# A Grok side call only answers, and its prompt quotes commands the session ran, so it must not
# be able to act. An allowlist fails closed where a deny list does not: `grok -p` runs in `auto`
# permission mode, and a deny list naming a tool by a wrong name removes nothing (grok 1.0.70 ran
# a shell command with `--disallowed-tools run_terminal_cmd`; its shell is `run_terminal_command`)
# -- nor does `--tools ""`, which grok reads as no filter at all. `--tools` cannot be empty, so it
# keeps the one read-only tool; `use_tool` / `search_tool`, the MCP dispatchers grok adds to any
# allowlist, are removed, and deny rules back the shell and writers in case a tool is renamed.
# Verified on 1.0.70: the session's tool_definitions.json lists only `read_file`, and a prompt
# asking for a shell command and a file write leaves the directory untouched.
GROK_TOOLS = "read_file"
GROK_REMOVED = "use_tool,search_tool"
GROK_DENY_RULES = ("Bash", "Edit", "Write", "WebFetch", "WebSearch", "Task")


def grok_call(prompt, model="", cli="grok", timeout=TIMEOUT_S):
    """A side call through `grok -p --output-format json` in an empty throwaway directory, on the
    person's default model unless `model` names one. Grok reports input without the cached
    reads, as the ledger does."""
    cmd = [*program(cli), "-p", prompt, "--output-format", "json", "--no-auto-update",
           "--tools", GROK_TOOLS, "--disallowed-tools", GROK_REMOVED,
           *(a for rule in GROK_DENY_RULES for a in ("--deny", rule))]
    if model:
        cmd += ["--model", model]
    with tempfile.TemporaryDirectory(prefix="te-side-", ignore_cleanup_errors=True) as cwd:
        out = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace",
                             timeout=timeout, env=_env(), cwd=cwd, stdin=subprocess.DEVNULL)
    text, usage = trace.grok_json_reply(out.stdout)
    if not text:
        _no_reply("grok", out)
    eff = None
    if usage:
        usage["model"] = usage.get("model") or model or "grok"
        eff, _ = accounting.effective(usage)
    return text, eff


HERMES_SOURCE = "tool"
# Hermes refuses a `--source` it does not know (`invalid_params`, 0.22.5, though its docs say any
# value is stored), and `tool` is the one meant for this: hidden from its session pickers, and not
# a source the plugin follows. `-t` must name a real toolset, and `bot_room` holds no tool (0.22.5):
# with one on offer, `clarify`, a model spent the call's only turn on asking and never answered.
HERMES_FLAGS = ("chat", "-Q", "--oneshot", "--source", HERMES_SOURCE, "--ignore-rules",
                "--max-turns", "1", "-t", "bot_room")
HERMES_DELETE_TIMEOUT_S = 60
HERMES_TITLE_WAIT_S = 3.0
# A call killed at its timeout leaves a session with no end, which it will never get. By this long
# after it, the session's one turn is over, so what it spent can be read.
HERMES_ABANDON_S = 600
_HERMES_ID_RE = re.compile(r"^session_id:\s*(\S+)", re.M)


def hermes_cli():
    """`hermes` on PATH, else the installer's `~/.local/bin/hermes`, which a gateway started by a
    service may not have on PATH. Falls back to the bare name."""
    found = shutil.which("hermes")
    if found:
        return found
    exe = os.path.expanduser(os.path.join("~", ".local", "bin", "hermes"))
    return exe if os.path.isfile(exe) else "hermes"


def hermes_home(env=None):
    """The Hermes home in effect: the plugin names its profile's in `HERMES_HOME`."""
    env = os.environ if env is None else env
    return env.get("HERMES_HOME") or os.path.join(os.path.expanduser("~"), ".hermes")


def _hermes_db(env=None):
    return os.path.join(hermes_home(env), "state.db")


def _hermes_env():
    """The call's environment. It must not carry `TE_SIDECALL`: a Hermes session runs in the
    gateway, which does not read this process's environment, so the variable would protect
    nothing; and when no gateway is running this call STARTS one, which keeps every variable it
    is given (seen on 0.22.5), so all of the person's later sessions would run with the plugin
    silently off. `PYTHONPATH` is `context.spawn`'s, for this process only."""
    env = dict(os.environ)
    for key in ("TE_SIDECALL", "TE_HERMES_MODE", "PYTHONPATH"):
        env.pop(key, None)
    return env


def _hermes_ledger():
    """Side-call sessions not yet settled, under their own lock: a judge and a fold can run at
    once, and a session must be charged once."""
    from .paths import state_root
    from .store import Store
    return Store(os.path.join(state_root(), "hosts", "hermes"))


def _hermes_charge(session_id, wait_s=None, abandoned=False):
    """What a finished side call's session spent, in effective tokens, every usage row of it: the
    reply's and the title Hermes generates for it, which may be priced on another model. None
    while the session has not ended or cannot be read: it is then not safe to delete. An
    `abandoned` session will not end, and is read as it stands."""
    import time
    wait_s = HERMES_TITLE_WAIT_S if wait_s is None else wait_s
    db, deadline = _hermes_db(), time.time() + wait_s
    while True:
        row, usage = trace.hermes_session_row(db, session_id)
        ended = bool(row and row.get("ended_at"))
        titled = bool(row and row.get("title")) or any(
            u.get("task") == "title_generation" for u in usage)
        if (ended and titled) or time.time() >= deadline:
            break
        time.sleep(0.25)
    if not ended and not (abandoned and row):
        return None
    total = 0.0
    for u in usage:
        eff, _ = accounting.effective(dict(trace.hermes_row_usage(u),
                                           model=u.get("model") or "hermes"))
        total += eff or 0.0
    return total


def _hermes_delete(session_id, cli):
    """Delete a side call's session, so it is not in the person's history; whether it went."""
    try:
        subprocess.run([cli, "sessions", "delete", "--yes", session_id], capture_output=True,
                       encoding="utf-8", errors="replace", timeout=HERMES_DELETE_TIMEOUT_S,
                       env=_hermes_env(), stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return False
    return trace.hermes_session_row(_hermes_db(), session_id)[0] is None and os.path.exists(
        _hermes_db())


def _hermes_settle(session_id, cli, charged=False, wait_s=None, abandoned=False):
    """Charge a side call's session, then delete it: in that order, since its usage rows go with
    it. (effective tokens spent now, or 0; whether anything is left to do later)."""
    spent = 0.0
    if not charged:
        spent = _hermes_charge(session_id, wait_s, abandoned)
        if spent is None:
            return 0.0, {"charged": False}
    return spent, (None if _hermes_delete(session_id, cli) else {"charged": True})


def _hermes_defer(session_id, left):
    import time
    store = _hermes_ledger()
    with store.locked("sidecalls"):
        doc = store.read("sidecalls.json") or {}
        doc[session_id] = dict(left, at=left.get("at") or time.time())
        store.write("sidecalls.json", doc)


def _hermes_settle_earlier(cli):
    """Settle the sessions an earlier call left, so what they spent is charged to this one: a
    call killed at its timeout may still have been running, and a delete may have failed. One
    with no end by `HERMES_ABANDON_S` later is charged as it stands. A session that is gone, or
    was never readable and is days old, is dropped."""
    import time
    store = _hermes_ledger()
    with store.locked("sidecalls"):
        doc = store.read("sidecalls.json") or {}
        if doc:
            store.write("sidecalls.json", {})
    spent = 0.0
    for sid, entry in doc.items():
        if trace.hermes_session_row(_hermes_db(), sid)[0] is None:
            continue
        abandoned = time.time() - float(entry.get("at") or 0) >= HERMES_ABANDON_S
        now, left = _hermes_settle(sid, cli, charged=bool(entry.get("charged")), wait_s=0,
                                   abandoned=abandoned)
        spent += now
        if left and time.time() - float(entry.get("at") or 0) < 7 * 86400:
            _hermes_defer(sid, dict(left, at=entry.get("at")))
    return spent


def hermes_call(prompt, model="", cli=None, timeout=TIMEOUT_S):
    """A side call through `hermes chat`, in the gateway that runs the person's sessions.

    The gateway runs the plugin's hooks for this session too, and `TE_SIDECALL` cannot reach it
    (`_hermes_env`), so the plugin follows only sessions whose row says a person started them, and
    `--source tool` is not one of those. Nothing here blocks the gateway: this runs in a detached
    job, and a hook only starts it.

    Its session is deleted once its usage is read, title generation's included. One that cannot
    be read yet, as after a timeout, is kept and settled by a later call, so nothing it spent is
    lost and no session is deleted with its usage still in it. A prompt goes by file, since a
    digest can outgrow a command line, and a file is not re-read by a shell on Windows."""
    import time
    cli = cli or hermes_cli()
    spent = _hermes_settle_earlier(cli)
    model_args = ["--model", model] if model else []
    started, out = time.time(), None
    with tempfile.TemporaryDirectory(prefix="te-side-") as cwd:
        query = os.path.join(cwd, "query.txt")
        with open(query, "w", encoding="utf-8") as fh:
            fh.write(prompt)
        try:
            out = subprocess.run([cli, *HERMES_FLAGS, *model_args, "--query-file", query],
                                 capture_output=True, encoding="utf-8", errors="replace",
                                 timeout=timeout, env=_hermes_env(), cwd=cwd,
                                 stdin=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            out = None
    m = _HERMES_ID_RE.search((out.stderr or "") if out is not None else "")
    sid = m.group(1) if m else trace.hermes_find_session(_hermes_db(), HERMES_SOURCE, prompt,
                                                         started - 1)
    # Hermes prints why it could not start on stdout, with a non-zero exit: that is no reply.
    text = (out.stdout or "").strip() if out is not None and out.returncode == 0 else ""
    if not text:
        _no_reply("hermes", out if out is not None else subprocess.CompletedProcess(
            [], "timeout", "", "no reply within the time limit"))
    if sid:
        now, left = _hermes_settle(sid, cli)
        spent += now
        if left:
            _hermes_defer(sid, left)
    return text, spent if spent else None


# Everything the Copilot CLI offers (1.0.83 names), so the completion is offered nothing; a name
# the installed CLI does not know is ignored.
COPILOT_TOOLS = ("bash", "read_bash", "write_bash", "stop_bash", "list_bash", "view", "grep",
                 "rg", "glob", "edit", "create", "str_replace", "apply_patch", "web_fetch",
                 "web_search", "ask_user", "session_store_sql", "sql", "task", "skill",
                 "list_agents", "read_agent", "write_agent", "fetch_copilot_cli_documentation")


# The cheapest capable model by BYOK provider type, in the ids that provider expects.
BYOK_DEFAULT_MODEL = {"anthropic": "claude-haiku-4-5"}


def copilot_model(paid_model="", env=None):
    """The model a Copilot side call names: `paid_model`; else a concrete model the person's
    environment names; else, under BYOK, the provider's cheap default; else "" (Copilot's own
    default, which on the subscription is its router)."""
    env = os.environ if env is None else env
    if paid_model:
        return paid_model
    for k in ("COPILOT_PROVIDER_MODEL_ID", "COPILOT_MODEL"):
        v = (env.get(k) or "").strip()
        if v and v.lower() != "auto":
            return v
    base = env.get("COPILOT_PROVIDER_BASE_URL") or ""
    if "openrouter.ai" in base:            # OpenRouter's own ids, on either wire
        return "anthropic/claude-haiku-4.5"
    if base:
        return BYOK_DEFAULT_MODEL.get((env.get("COPILOT_PROVIDER_TYPE") or "openai").lower(), "")
    return ""


def copilot_call(prompt, model="", cli="copilot", timeout=TIMEOUT_S):
    from .. import trace
    from . import hosts
    model = copilot_model(model)
    cmd = [*program(cli), "-p", prompt, "--output-format", "json", "--no-color",
           "--no-auto-update", "--no-custom-instructions", "--disable-builtin-mcps"]
    # The person's own MCP servers too: a completion needs none of them to connect.
    for server in sorted(trace.copilot_mcp_servers() - {"github-mcp-server"}):
        cmd += ["--disable-mcp-server", server]
    for t in COPILOT_TOOLS:
        cmd += ["--deny-tool", t, "--excluded-tools", t]
    if model:
        cmd += ["--model", model]
    with tempfile.TemporaryDirectory(prefix="te-side-", ignore_cleanup_errors=True) as cwd:
        out = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace",
                             timeout=timeout, env=_env(), cwd=cwd, stdin=subprocess.DEVNULL)
    text, sid = "", None
    for line in (out.stdout or "").splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        if ev.get("type") == "assistant.message":
            text = _obj(ev.get("data")).get("content") or text
        elif ev.get("type") == "result":
            sid = ev.get("sessionId") or sid
    if not text:
        _no_reply("copilot", out)
    eff = None
    if sid:
        log = os.path.join(hosts.copilot_home(), "session-state", sid, "events.jsonl")
        hosts.Copilot().settle(log, wait_s=5.0)
        usage = trace.copilot_session_usage(log)
        usage["model"] = usage.get("model") or model or "copilot"
        eff, _ = accounting.effective(usage)
    return text, eff


# Hosts the plugin makes no model call for: their CLI cannot run a prompt with every tool off.
NO_SIDE_CALLS = frozenset({"antigravity"})


# ---- an on-device model for some side calls (`local_model`, `local_roles`) -------------------
# Apple's Foundation Models CLI, `/usr/bin/fm` on macOS 27 with Apple Intelligence on. It runs a
# ~3B model on the Neural Engine and GPU with a 4,096-token window, needs no login or key, and
# takes the prompt on stdin. `--schema` constrains its decoding to a JSON schema, which is what
# makes the judge usable: in free text it often wraps or contradicts its verdict, under a schema
# it returns the object every time. A call it cannot make returns None, and the caller falls back
# to the agent's own CLI, so turning this on never costs a verdict.

# Apple's Foundation Models CLI: macOS 27 ships it here, so it is run by this path, never looked
# up on PATH, and only on macOS.
FM_CLI = "/usr/bin/fm"
FM_TIMEOUT_S = 60
# The judge's verdict, as `loopguard.judge.llm_stuck_judge` parses it.
JUDGE_SCHEMA = {
    "title": "Verdict", "type": "object", "additionalProperties": False,
    "x-order": ["stuck", "confidence", "reason"], "required": ["stuck", "confidence", "reason"],
    "properties": {
        "stuck": {"type": "boolean"},
        "confidence": {"type": "number", "description": "0.0 to 1.0"},
        "reason": {"type": "string", "description": "short leakage-safe justification"}}}
ROLE_SCHEMAS = {"judge": JUDGE_SCHEMA}
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
# `fm models`' line for the on-device model: its mark (a symbol, `✓` or `✗`), then `system`.
_FM_SYSTEM_RE = re.compile(r"^[ \t]*([^\w\s]+)[ \t]+system\b.*$", re.M)
_fm_ok = {}


def _macos():
    return sys.platform == "darwin"


def local_routes(role, config):
    """Whether `local_model` sends `role`'s side call on-device: the settings and the platform
    alone, no subprocess, so a hook can ask on every tool call. Whether the model answers is
    `fm_available`'s to say, in the judge's own job."""
    return (_macos() and getattr(config, "local_model", "off") == "fm"
            and role in (getattr(config, "local_roles", None) or ()))


def _fm_system_ready(cli):
    """(ready, why not) for the on-device model `fm_call` uses, `system`. `fm models` (the new
    name of `fm available` by macOS 27.2.1, which still takes the old one) prints a line per
    provider, `✓ system (...)` or `✗ pcc (...)`, and exits 1 when ANY provider is unavailable --
    Private Cloud Compute is whenever the caller is not the Terminal app, as a hook's job never
    is -- so the `system` line decides, not the exit status (#360). An `fm` that prints no such
    line is asked `fm available`, and its exit status and wording ("System model unavailable:
    ...") are its answer."""
    for sub in ("models", "available"):
        try:
            out = subprocess.run([cli, sub], capture_output=True, encoding="utf-8",
                                 errors="replace", timeout=30, env=_env(),
                                 stdin=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError) as e:
            return False, f"fm {sub}: {type(e).__name__}"
        text = _ANSI_RE.sub("", out.stdout or "")
        line = _FM_SYSTEM_RE.search(text)
        if line:
            return line.group(1) in ("✓", "✔"), f"fm {sub}: {' '.join(line.group(0).split())}"
    if out.returncode == 0 and "unavailable" not in text.lower():
        return True, ""
    first = (text.strip() or _ANSI_RE.sub("", out.stderr or "").strip()).splitlines()
    return False, f"fm available: exit {out.returncode}" + (f": {first[0][:160]}" if first else "")


def fm_available(cli=FM_CLI):
    """Whether `fm` is installed (macOS only) and reports its on-device model ready (once per
    process). Only `local_runner` asks, once `local_model` routes a call on-device, so a model it
    cannot use leaves a line in errors.log rather than a silent fallback."""
    if cli not in _fm_ok:
        ok = False
        if _macos():
            ok, why = _fm_system_ready(cli) if os.access(cli, os.X_OK) else (False, "not installed")
            if not ok:
                _log(f"sidecall fm: {cli} not used ({why}); local_model's side calls go to the "
                     f"agent's CLI\n")
        _fm_ok[cli] = ok
    return _fm_ok[cli]


def fm_call(prompt, schema=None, cli=FM_CLI, timeout=FM_TIMEOUT_S):
    """(text, 0) from the on-device model, or (None, 0) when it gave no usable reply. Greedy
    decoding, so the same digest gets the same verdict; `schema` (a JSON schema dict) constrains
    the output. A prompt over the model's window fails here and falls back."""
    with tempfile.TemporaryDirectory(prefix="te-fm-", ignore_cleanup_errors=True) as tmp:
        cmd = [cli, "respond", "--no-stream", "--greedy"]
        if schema:
            path = os.path.join(tmp, "schema.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(schema, fh)
            cmd += ["--schema", path]
        try:
            out = subprocess.run(cmd, input=prompt, capture_output=True, encoding="utf-8",
                                 errors="replace", timeout=timeout, env=_env(), cwd=tmp)
        except (OSError, subprocess.SubprocessError) as e:
            _log(f"sidecall fm: no reply ({type(e).__name__})\n")
            return None, 0
    text = _ANSI_RE.sub("", out.stdout or "").strip()
    if out.returncode != 0 or not text or text.startswith("Error:"):
        err = _ANSI_RE.sub("", (out.stderr or out.stdout or "").strip())[:200]
        _log(f"sidecall fm: no reply (exit {out.returncode}): {err}\n")
        return None, 0
    return text, 0


def local_runner(role, config, fallback=None):
    """The side-call runner for `role` when `local_model` routes it on-device, else None. On a
    failed local call the runner tries `fallback` (the agent's own runner), so a turned-on local
    model never loses a verdict; with no fallback (a host in `NO_SIDE_CALLS`) it returns ''."""
    if not local_routes(role, config) or not fm_available():
        return None
    schema = ROLE_SCHEMAS.get(role)

    def run(prompt, model="agent"):
        text, eff = fm_call(prompt, schema=schema)
        run.answered_locally = text is not None
        if text is not None:
            return text, eff
        return fallback(prompt, model) if fallback is not None else ("", 0)
    run.local = "fm"
    run.answered_locally = False
    return run


def droid_enabled(env=None):
    """Whether `TE_DROID_SIDECALL` allows Droid side calls. The `droid_sidecall` setting does
    the same from the config file, which is the only way from the desktop app. They are OFF by
    default: `droid exec` writes a session log of its own under `~/.factory/sessions`, so a
    person enables them knowingly."""
    env = os.environ if env is None else env
    return str(env.get("TE_DROID_SIDECALL") or "").strip().lower() in ("1", "true", "yes", "on")


def _droid_sessions_root():
    return os.environ.get("DROID_SESSIONS_DIR") or os.path.join(
        os.path.expanduser("~"), ".factory", "sessions")


def _droid_usage(d):
    """A Droid usage object (camelCase from its settings, snake_case from `exec`) as the
    breakdown `accounting.effective` reads."""
    if not isinstance(d, dict):
        return None

    def key(camel, snake):
        return d.get(snake, d.get(camel))
    usage = {"input_tokens": key("inputTokens", "input_tokens"),
             "cache_read_input_tokens": key("cacheReadTokens", "cache_read_input_tokens"),
             "cache_creation_input_tokens": key("cacheCreationTokens",
                                                "cache_creation_input_tokens"),
             "output_tokens": key("outputTokens", "output_tokens"),
             "model": d.get("model")}
    return usage if usage["input_tokens"] is not None else None


def _droid_settings_usage(sid):
    """The usage Droid wrote beside a side call's own session log, or None."""
    if not sid:
        return None
    root = _droid_sessions_root()
    try:
        folders = os.listdir(root)
    except OSError:
        return None
    for folder in folders:
        path = os.path.join(root, folder, f"{sid}.settings.json")
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            continue
        return _droid_usage(dict(data.get("tokenUsage") or {}, model=data.get("model")))
    return None


# A Droid side call only answers, and its prompt quotes commands the session ran, so it must not
# be able to act. Droid's default read-only autonomy still lists `Execute`, the web tools and every
# MCP tool as allowed (0.233.0, `droid exec --list-tools`), so the call names its tools with
# `--only-tools`, an allowlist. It cannot be empty -- `--only-tools ""` reads as no filter, and a
# name droid does not know is refused -- so it keeps the one read-only tool, as Grok's does.
# Verified on 0.233.0: with the call's own flags, `--list-tools` reports `Read` as the only
# tool allowed, MCP tools included.
DROID_TOOLS = "Read"


def droid_call(prompt, model="", cli="droid", timeout=TIMEOUT_S):
    """A text-only completion through `droid exec`, in a throwaway directory, with only the
    read-only `Read` tool allowed (`--only-tools`, see `DROID_TOOLS`).

    Droid cannot be left with no tool at all, and `droid exec` writes a session log of its own,
    so this is off unless the person turns it on (`droid_enabled`, or the `droid_sidecall`
    setting). `TE_SIDECALL=1` makes this plugin's own hooks no-ops inside the nested session, so
    a side call cannot recurse. Its own usage is read from the `exec` result or from the
    settings file beside the session it wrote, so the call is charged rather than guessed."""
    cmd = [*program(cli), "exec", "--output-format", "json", "--disable-builtin-skills",
           "--only-tools", DROID_TOOLS, "--append-system-prompt",
           "Answer with text only. Do not call any tool. Your entire reply is the answer."]
    if model:
        cmd += ["--model", model]
    cmd.append(prompt)
    with tempfile.TemporaryDirectory(prefix="te-side-", ignore_cleanup_errors=True) as cwd:
        out = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                             errors="replace", timeout=timeout, env=_env(), cwd=cwd,
                             stdin=subprocess.DEVNULL)
    text, sid, usage = "", "", None
    for line in (out.stdout or "").splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        sid = ev.get("session_id") or sid
        data = ev.get("data") if isinstance(ev.get("data"), dict) else {}
        usage = _droid_usage(ev.get("usage")) or _droid_usage(data.get("usage")) or usage
        for key in ("result", "text", "message"):
            if isinstance(ev.get(key), str) and ev[key].strip():
                text = ev[key]
        for key in ("content", "result", "text"):
            if isinstance(data.get(key), str) and data[key].strip():
                text = data[key]
    if not text and (out.stdout or "").strip():
        # `--output-format json` that answers plain text (an older build): take it as-is.
        text = out.stdout.strip()
    if not text:
        _no_reply("droid", out)
    eff = None
    usage = usage or _droid_settings_usage(sid)
    if usage:
        usage.setdefault("model", model or None)
        eff, _ = accounting.effective(usage)
    return text, eff


def dsh_enabled(env=None):
    """Whether `TE_DSH_SIDECALL` allows dsh side calls. OFF by default: a headless dsh run
    writes a session log of its own under `~/.dsh/sessions`."""
    env = os.environ if env is None else env
    return str(env.get("TE_DSH_SIDECALL") or "").strip().lower() in ("1", "true", "yes", "on")


# The base profile's rows that register model-facing tools (dsh 0.2.2-rc.5,
# `@deepseek-ai/dsh-base/cordis.patch.yml`), each disabled for a side call, which only answers.
# `tool-executor-native` stays: it runs tools rather than registering any. `session-title-llm`
# goes too: it titles a new session from its first prompt with a model request of its own,
# which the call's usage would not count.
DSH_TOOL_ROWS = ("tool-plugin-manager", "tool-working-directory", "tool-bash", "tool-pwsh",
                 "tool-jobs", "tool-fs", "tool-fs-search", "tool-skill", "plan-mode",
                 "tool-agent-team", "tool-subagent-control", "tool-subagent",
                 "tool-subagent-fork", "tool-workflow", "tool-todo", "tool-goal", "tool-web",
                 "mcp-resources", "session-title-llm")


def dsh_overlay(model=""):
    """The `--patch` overlay of a dsh side call: every tool row disabled and, when `model`
    names one (`provider/model`, or a DeepSeek model id), the default model row replaced."""
    rows = [f"- id: {row}\n  disabled: true\n" for row in DSH_TOOL_ROWS]
    if model:
        provider, mid = dsh_model(model)
        rows.append("- id: agent-default-model\n  config:\n"
                    f"    provider: {json.dumps(provider)}\n"
                    f"    model: {json.dumps(mid)}\n")
    return "".join(rows)


def dsh_model(model):
    """(provider, model id) of a `provider/model` setting, split at the first slash: a model id
    can hold slashes of its own (`magpie/opencode-go/deepseek-v4.1-flash`). A bare id is
    DeepSeek's own."""
    provider, sep, mid = str(model).partition("/")
    return (provider, mid) if sep else ("deepseek-official", provider)


def dsh_call(prompt, model="", cli="dsh", timeout=TIMEOUT_S):
    """A text-only completion through `dsh --profile headless --json`, in a throwaway directory,
    with every tool row disabled (`dsh_overlay`) and the base profile's `read-only` permission
    preset, so a tool that slips through cannot write. The prompt goes on stdin (`-`).
    `TE_SIDECALL=1` makes this plugin a no-op inside the nested run, so a side call cannot
    recurse."""
    with tempfile.TemporaryDirectory(prefix="te-side-", ignore_cleanup_errors=True) as cwd:
        overlay = os.path.join(cwd, ".te-overlay.yml")
        with open(overlay, "w", encoding="utf-8") as fh:
            fh.write(dsh_overlay(model))
        out = subprocess.run([*program(cli), "--profile", "headless", "--patch", overlay,
                              "--permission-mode", "read-only", "--json", "-"],
                             input=prompt, capture_output=True, encoding="utf-8",
                             errors="replace", timeout=timeout, env=_env(), cwd=cwd)
    text, usage, _sid, _reason = trace.dsh_headless_reply(out.stdout)
    if not text:
        _no_reply("dsh", out)
    eff = None
    if usage:
        usage["model"] = dsh_model(model)[1] if model else "deepseek-flash"
        eff, _ = accounting.effective(usage)
    return text, eff


# The command each agent's side calls run, as the notices name it; the rest run `<agent> -p`.
_CALLS = {"codex": "codex exec", "droid": "droid exec", "opencode": "opencode run",
          "cursor": "cursor-agent -p", "hermes": "hermes chat",
          "dsh": "dsh --profile headless"}


def call_name(host_name):
    """How a notice names this agent's side-call command: `claude -p`, `codex exec`, ..."""
    return _CALLS.get(host_name, f"{host_name} -p")


def runner_for(host_name, config, role=None):
    """The optimizer callable for this host. Each host's calls go through that host's own CLI,
    never another agent's. The caller decides whether a call is allowed: micro-skills' proposer
    when micro-skills is on, the loop guard's judge when the guard is. None for a host in
    `NO_SIDE_CALLS`. A call that raises is noted in errors.log (`_noted`).

    `role` (`judge`, `nudge`, `proposer`) lets `local_model` run that call on-device instead
    (`local_runner`), falling back to the host's CLI when the local call fails; on a host in
    `NO_SIDE_CALLS` the local model is the only runner."""
    call = _host_call(host_name, config)
    host = None if call is None else _noted(host_name, call)
    if role is not None:
        local = local_runner(role, config, fallback=host)
        if local is not None:
            return local
    return host


def _host_call(host_name, config):
    if host_name in NO_SIDE_CALLS:
        return None
    model = getattr(config, f"{host_name}_paid_model", "") or config.paid_model
    effort = getattr(config, f"{host_name}_paid_effort", "")
    kw = {"effort": effort} if effort else {}
    if host_name == "pi":
        cli = os.path.expanduser(config.pi_cli) if config.pi_cli else pi_cli()
        extensions = list(config.pi_extensions)
        return lambda prompt, _m="agent": pi_call(prompt, model=model, cli=cli,
                                                  extensions=extensions)
    if host_name == "opencode":
        return lambda prompt, _m="agent": opencode_call(prompt, model=model)
    if host_name == "cursor":
        return lambda prompt, _m="agent": cursor_call(prompt, model=model)
    if host_name == "grok":
        return lambda prompt, _m="agent": grok_call(prompt, model=model)
    if host_name == "hermes":
        cli = os.path.expanduser(config.hermes_cli) if config.hermes_cli else None
        return lambda prompt, _m="agent": hermes_call(prompt, model=model, cli=cli)
    if host_name == "codex":
        return lambda prompt, _m="agent": codex_call(prompt, model=model, **kw)
    if host_name == "copilot":
        return lambda prompt, _m="agent": copilot_call(prompt, model=model)
    if host_name == "droid":
        # Off unless the person turned it on, by the setting or the variable: see
        # `droid_enabled`. No runner means the free layer still learns; only the paid proposer
        # and the judge wait.
        if not (droid_enabled() or getattr(config, "droid_sidecall", False)):
            return None
        return lambda prompt, _m="agent": droid_call(prompt, model=model)
    if host_name == "dsh":
        # Off unless TE_DSH_SIDECALL=1: see `dsh_enabled`. `microskills=envfacts` learns
        # without a runner.
        if not dsh_enabled():
            return None
        return lambda prompt, _m="agent": dsh_call(prompt, model=model)
    return lambda prompt, _m="agent": claude_call(prompt, model=model or "haiku", **kw)
