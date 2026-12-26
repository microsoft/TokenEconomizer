# TokenEconomizer plugin

How to install and use TokenEconomizer in Claude Code, Codex, the GitHub Copilot CLI, Pi, Cursor
(experimental), Grok Build (experimental), opencode (experimental), Hermes Agent (experimental),
the Antigravity CLI (experimental), Factory Droid (experimental) and DeepSeek Harness (dsh,
experimental). For OpenClaw, see the [experimental adapter](#openclaw). What the plugin does and
why is in the [main README](../README.md); its design and the verified behaviour of each agent are
in [`docs/PLUGIN.md`](../docs/PLUGIN.md).

- [Before you start](#before-you-start)
- Install and use it on [Claude Code](#claude-code) · [Codex](#codex) ·
  [Copilot CLI](#copilot-cli) · [Pi](#pi) · [Cursor](#cursor) · [Grok Build](#grok-build) · [opencode](#opencode) ·
  [Hermes Agent](#hermes-agent) · [Antigravity CLI](#antigravity-cli) · [Factory Droid](#factory-droid) ·
  [DeepSeek Harness](#deepseek-harness-dsh) · [OpenClaw](#openclaw)
- [What to expect](#what-to-expect) · [Commands](#commands) · [Settings](#settings)
- [Repository map](#repository-map) · [Using with rtk](#using-with-rtk) ·
  [Model calls and API keys](#model-calls-and-api-keys) · [Troubleshooting](#troubleshooting)

## Before you start

- [ ] Your agent installed and signed in, any way it supports (a subscription or an API key), at a
  supported version ([Supported versions](../README.md#supported-versions))
- [ ] Python 3.10 or newer on `PATH` (or set `TE_PYTHON=/path/to/python3.10+`)
- [ ] Copilot CLI only: the repository's folder trusted by Copilot (it asks the first time you
  start it there: choose **Yes, and remember this folder for future sessions**); Copilot ignores a
  folder's `.github/copilot` settings otherwise

No extra API key is needed. Plugins load when a session starts, so start a new session after
installing. Claude Code, Codex and the Copilot CLI install from a clone of this repository:

```bash
git clone https://github.com/microsoft/TokenEconomizer.git
```

Keep the clone where it is: the installed plugin runs from it.

> **Where commands go.** Lines starting with `/` or `$` (`/plugin …`, `/tokeneconomizer:…`,
> `$tokeneconomizer:…`, `/te …`) are typed into **the agent's prompt**, not your shell. Shell
> commands are in `bash` blocks.

## Claude Code

**1. Install.**

```bash
claude plugin marketplace add /path/to/TokenEconomizer
claude plugin install tokeneconomizer@tokeneconomizer
claude plugin list        # should show tokeneconomizer@tokeneconomizer ... enabled
```

(Inside Claude Code the same thing is `/plugin marketplace add …` and `/plugin install …`.)

On Windows, the hooks run under Git for Windows' `sh`, which Claude Code uses for its shell.
Give the marketplace as an absolute path with forward slashes (`C:/path/to/TokenEconomizer`)
and keep the clone in place: a checkout without symlinks has no package in the install copy,
which finds it in that clone. Python is taken as `python3`, `python`, then `py -3`; the
Microsoft Store alias is skipped when it runs nothing.

**2. Check it.** Start Claude Code in any project (`cd my-project && claude`) and type
`/tokeneconomizer:status`. It should print a short status block, not an error. Claude Code may ask
permission to run the plugin's script; allow it always.

**3. Record the tool list, once.**

```text
/tokeneconomizer:toolprune refresh-catalog
```

This records which tools a Claude Code session loads, with no model call. Do it once on this
machine, and again after Claude Code updates. **Don't skip it:** without it the deny list sees
only the few tools Claude Code defers, not the ones every session loads.

**4. Work normally.** When the plugin leaves tools out ([What to expect](#what-to-expect) says
when), the next session start says so once. To see or undo it:

```text
/tokeneconomizer:toolprune            # the tools it left out, and the evidence
/tokeneconomizer:toolprune restore    # give them back, from your next session; they stay back
```

The deny rules go into this repository's `.claude/settings.local.json`, which the plugin keeps
out of git; deny rules you wrote are never touched. To approve each deny list yourself instead:
`/tokeneconomizer:config set toolprune=propose`, then `/tokeneconomizer:toolprune apply`.

**Where its messages appear.** Claude Code 2.1.306 showed the plugin's one-line messages (facts
added, tools left out) only in its detailed transcript: press **Ctrl+O**, where they read
`<event> says: TokenEconomizer: …`. Claude Code 2.1.337 shows the ones from a session start in
the conversation itself, as `SessionStart:startup says: …`; the versions in between were not
checked. The exception is a turn that still looks stuck: the plugin also asks Claude to repeat
that line word for word, so it shows in Claude's reply (under `claude -p`, in the final reply).
Claude may word it differently or leave it out; the detailed transcript always has it. Press **Esc** to stop the turn; under `claude -p`, Ctrl+C ends the
run. With `--output-format stream-json --verbose`, every message also arrives as a
`hook_response` event. When the plugin asks for feedback ([Feedback](../README.md#feedback)),
the request it hands Claude at a turn's end shows as `Stop hook says: …` (2.1.329, 2.1.348),
and Claude asks you with its question picker.

Each slash command costs one model turn; the same commands are free from a terminal, as
`~/.tokeneconomizer/bin/te --host claude <command>` run inside the repository
([Commands](#commands)). To try the plugin for one session without installing it:
`claude --plugin-dir /path/to/TokenEconomizer/plugin`.

**Update.** `git pull` in the clone, then start a new session (or `/reload-plugins`): Claude Code
runs the plugin straight from the clone. If `/tokeneconomizer:status` still shows the old
behaviour, run `claude plugin update tokeneconomizer@tokeneconomizer`.

**Uninstall.**

1. In each repository where the plugin left tools out (`/tokeneconomizer:repos` lists them):
   `/tokeneconomizer:toolprune restore`.
2. `claude plugin uninstall tokeneconomizer@tokeneconomizer`, then
   `claude plugin marketplace remove tokeneconomizer`.
3. Optional: `rm -rf ~/.tokeneconomizer` to delete what it learned. (A line the plugin added to a
   repository's `.git/info/exclude` stays; it is harmless.)

## Codex

**1. Install.**

```bash
codex plugin marketplace add /path/to/TokenEconomizer
codex plugin add tokeneconomizer@tokeneconomizer
```

**2. Approve its hooks.** Start `codex` in a repository. Codex asks whether to trust the folder
(**Trust and continue**), then shows **Hooks need review**: choose **Trust all and continue**.
Hooks run from the next session on (the session in which you approve gets no session-start
injection), so quit with `/exit` and start `codex` again. To approve later: `/hooks`.

**3. Check it.** Type `$tokeneconomizer:status`. Codex has no plugin slash commands, so the
plugin's commands are Codex skills with the same names as on the other agents:
`$tokeneconomizer:status`, `:microskills`, `:toolprune`, `:config` and `:repos`, each followed by
its arguments (`$tokeneconomizer:config set loopguard=off`); type `$tokeneconomizer` to pick one.
Name the skill rather than asking in plain words: a question such as *"what has TokenEconomizer
learned here?"* may be answered from the plugin's files without running its command. Commands
that change something (`config set` or `unset`, `toolprune apply` or `restore`, `repos migrate`
or `merge`) write to `~/.tokeneconomizer`, which Codex's sandbox keeps read-only, so Codex asks
first: choose **Yes, proceed**. In a Bash terminal inside the repository, run
`~/.tokeneconomizer/bin/te --host codex <command>` after the first session. In Windows
PowerShell, follow the [native PowerShell example](codex-skills/status/SKILL.md#windows-powershell)
to run the Python interpreter and bootstrap named in `bin/te.json`.

**4. Work normally.** See [What to expect](#what-to-expect). On Codex the deny list can turn off
the sub-agent (`collaboration`), `goals` and image (`image_media`) packages, each only after it
has been loaded and gone unused long enough; a package you used even once is kept. Web access,
asking you questions and the bundled skills are never turned off. The list is written to the
project's `.codex/config.toml`, which Codex reads **only in a trusted project** (otherwise the
session start that announces it says so), and never into a `config.toml` your repository
commits: that stays a proposal, and the session start says why.
`$tokeneconomizer:toolprune restore` gives the packages back, and `toolprune measure` shows the
difference with no model call.

**Messages.** Under `codex exec`, Codex prints no hook messages, so the plugin's notices are not
shown, though a loop guard redirect still reaches the model. In the terminal UI, a turn still
stuck after its redirect shows "↳ Hook · TokenEconomizer: … Press Esc to interrupt it, then /stop
to end a command it left running": Esc interrupts the turn, but a command it started keeps
running in the background until `/stop`. Under `codex exec`, Ctrl+C ends the run and its command.

**When a session is learned from.** Quitting interactive Codex (`/exit`) keeps the session open
for `codex resume` and sends no session end, so the plugin learns from it at a later session
start, once it has been quiet for ten minutes. `codex exec` sessions are learned from as they
end.

**Update.** `git pull` in the clone, then `codex plugin add tokeneconomizer@tokeneconomizer`
again to refresh Codex's installed copy. Your hook approval is kept unless the update changed the
hooks themselves; then Codex asks again (**Hooks need review**, or `/hooks`).

**On Windows,** Codex runs each hook's `commandWindows` in its native shell rather than `sh`; it
starts the hook with the `python` on PATH (3.10 or later), which `TE_PYTHON` does not change.

**Uninstall.**

1. In each repository where the plugin turned packages off (`~/.tokeneconomizer/bin/te --host
   codex repos` lists them): `~/.tokeneconomizer/bin/te --host codex toolprune restore` (it
   leaves an empty `.codex/`).
2. `codex plugin remove tokeneconomizer@tokeneconomizer`, then
   `codex plugin marketplace remove tokeneconomizer`.
3. Optional: `rm -rf ~/.tokeneconomizer`.

**A self-contained install.** Codex copies an installed plugin, and the copy uses the package in
your clone. To install a copy that carries the package itself, so the clone can move or go:

```bash
python3 /path/to/TokenEconomizer/scripts/build_plugin.py --out ~/te-marketplace
codex plugin marketplace add ~/te-marketplace
codex plugin add tokeneconomizer@tokeneconomizer
```

To update it, rebuild the bundle and run `codex plugin add tokeneconomizer@tokeneconomizer` again.

## GitHub Copilot in VS Code

Requires Python >= 3.10 on PATH and Copilot signed in inside VS Code.

**1. Install.**

1. Open your project and select **Copilot** as the chat session target.
2. Press **Ctrl+Shift+P**, run **Chat: Manage Plugin Marketplaces**, and choose **Add Marketplace**.
3. Enter `microsoft/TokenEconomizer` (or the path to your local clone).
4. Select the `tokeneconomizer` marketplace, choose **Browse**, and install `tokeneconomizer`.

If you install from GitHub rather than a local clone (or on Windows without Git symlink
support), the copied plugin directory holds only `plugin/` without the Python package; either
install from a bundle built with `python scripts/build_plugin.py`, or clone the repository to
`~/.tokeneconomizer/src` (or set `TE_CORE_PATH` to your clone).

See [VS Code's plugin installation guide](https://code.visualstudio.com/docs/agent-customization/agent-plugins).
GitHub CLI and standalone Copilot CLI are not needed for installation.

**2. Optional: use without Copilot CLI.** Skip this step to keep your current settings.
To enable model-free micro-skills without the standalone CLI, enter this in a new Copilot chat:

```text
/tokeneconomizer:config set microskills=envfacts toolprune=off loopguard=off
```

This is not required for installation. It disables the model-based proposer and loop guard,
which invoke the standalone CLI, and tool pruning, which has not been verified in VS Code.
These settings apply to this repository.

**3. Check it.** Enter `/tokeneconomizer:status` in chat and check that it reports the
`copilot` host. If the command is missing, check **Chat: Open Customizations** > **Plugins**
and start a fresh chat with the plugin enabled.

**Update.** Run **Chat: Update Plugins**, then start a new chat.

**Uninstall.** Open **Chat: Open Customizations** > **Plugins**, select TokenEconomizer,
and choose **Uninstall**.

## Copilot CLI

**1. Install.**

```bash
copilot plugin marketplace add /path/to/TokenEconomizer
copilot plugin install tokeneconomizer@tokeneconomizer
copilot plugin list       # tokeneconomizer@tokeneconomizer ... (enabled)
```

Copilot loads the plugin from the clone directly, without copying it.

On Windows, its hooks and slash commands invoke Python directly from PowerShell commands;
Git Bash is not required. They work under `Restricted` without changing execution policy or
using `-ExecutionPolicy Bypass`. Copilot's normal command approval still applies;
application-control policies that block Python still apply too.
From a PowerShell terminal in the clone, use a Python >= 3.10 executable, for example:
`python -X utf8 .\plugin\scripts\te_bootstrap.py cli --host copilot status`.
The hooks run `TE_PYTHON` as named when set. Otherwise they try `python3`, `python`, and `py`,
selecting Python >= 3.10 and preferring
interpreters outside WindowsApps. If only an older Python exists, the bootstrap still handles
the refusal. The slash commands reuse the interpreter selected by the hook.

**2. Check it.** In Copilot's interactive mode, type `/tokeneconomizer:status`. Each slash command
is a model turn, and Copilot asks before running the plugin's script; choose **Yes**. Slash
commands work only in interactive mode; the plugin's notices also appear under `copilot -p`.

**3. Record the tool list, once.**

```text
/tokeneconomizer:toolprune refresh-catalog
```

With no model call. Do it once on this machine, and again after Copilot updates.

**4. Work normally.** See [What to expect](#what-to-expect). Copilot cannot remove a single
built-in tool, only turn off a whole MCP server, so the deny list turns off a server only when
**all** of its tools have gone unused long enough: one of yours from
`~/.copilot/mcp-config.json`, or the built-in `github-mcp-server`, which loads only when you are
signed in to GitHub. It is written to `.github/copilot/settings.local.json`, and the next session
start says so. `/tokeneconomizer:toolprune restore` turns the server back on, and
`toolprune measure` shows the difference with no model call.

From a terminal, inside the repository: `~/.tokeneconomizer/bin/te --host copilot <command>` (the
launcher appears after the first session). In PowerShell, read the launch paths as data and
invoke Python directly, replacing `status` with the command you want:

```powershell
$root = if ($env:TOKENECONOMIZER_HOME) { $env:TOKENECONOMIZER_HOME } else { Join-Path $HOME '.tokeneconomizer' }
$launcher = Get-Content -LiteralPath (Join-Path $root 'bin\te.json') -Raw -ErrorAction Stop | ConvertFrom-Json
$OutputEncoding = [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding
& $launcher.python -X utf8 $launcher.bootstrap cli --host copilot --cwd (Get-Location).Path status
```

Session-start and prompt hooks create or repair the launchers and `te.json`, so an open session
picks up the native launch paths on its next prompt after updating.
A turn that is still stuck after the loop guard's
redirect shows "● TokenEconomizer: …" in the conversation (and on stdout under `copilot -p`); press
**Esc** twice to interrupt it, or Ctrl+C to end a `copilot -p` run.

**Update.** `git pull` in the clone; Copilot loads the plugin from it, so nothing else is needed.

**Uninstall.**

1. In each repository where the plugin turned a server off (`/tokeneconomizer:repos` lists them):
   `/tokeneconomizer:toolprune restore`.
2. `copilot plugin uninstall tokeneconomizer@tokeneconomizer`, then
   `copilot plugin marketplace remove tokeneconomizer`.
3. Optional: `rm -rf ~/.tokeneconomizer`.

**With your own model key (BYOK).** If Copilot answers *"Access denied by policy settings"*, your
organization's policy refuses its models, and Copilot can use your own provider instead. The
plugin works the same way there, except for its model calls (below). In your shell profile:

```bash
export COPILOT_PROVIDER_TYPE=anthropic                  # or openai, azure
export COPILOT_PROVIDER_BASE_URL=https://api.anthropic.com
export COPILOT_PROVIDER_API_KEY=...                     # your provider's key
```

Then start Copilot with a model id your provider knows, for example `copilot --model
claude-sonnet-5` (an Anthropic provider wants its own ids, such as `claude-haiku-4-5`, not the
subscription's `claude-haiku-4.5`). Through **OpenRouter**, keep Copilot on the Anthropic wire, so
prompt caching works, and give it both ids:

```bash
export COPILOT_PROVIDER_TYPE=anthropic
export COPILOT_PROVIDER_BASE_URL=https://openrouter.ai/api
export COPILOT_PROVIDER_BEARER_TOKEN=...                 # your OpenRouter key
export COPILOT_PROVIDER_MODEL_ID=claude-haiku-4.5        # the id Copilot configures itself for
export COPILOT_PROVIDER_WIRE_MODEL=anthropic/claude-haiku-4.5   # the id OpenRouter bills
```

Copilot does not pass these variables to the plugin's hooks, so under BYOK its model calls
(micro-skills' proposer, the loop guard's judge) cannot reach your
provider: `copilot -p` asks to sign in instead. The first such answer leaves a line in
`~/.tokeneconomizer/errors.log` and pauses those calls, and the next session start says so once;
the facts that need no model call are still learned (`microskills=envfacts` keeps only those).
Everything else, including `refresh-catalog` and `measure`, needs no provider.
`~/.tokeneconomizer/bin/te --host copilot doctor` shows the route it sees, and a pause.

To check the whole plugin on your own setup:

```bash
~/.tokeneconomizer/bin/te --host copilot probe      # 7 short real sessions, in a temp repo
```

It builds a throwaway repository that is set up for pytest, without pytest installed, and whose
tests pass under `python -m unittest`. It runs the same prompt in real Copilot sessions with the
plugin, under a state directory of its own, and reports for each session whether the fact the
plugin learned was in the context and which test command the model ran first. Then it applies the
deny list it proposed, shows the tool-definition tokens of one more session, and restores the
list. It makes real model calls on your key or quota, and leaves those sessions in Copilot's
history.

## Pi

**1. Install.** The repository is a Pi package, so Pi installs it like any other:

```bash
pi install git:github.com/microsoft/TokenEconomizer
```

(Over SSH: `pi install git:git@github.com:microsoft/TokenEconomizer`. From a clone:
`pi install /path/to/TokenEconomizer`.) On Pi 0.99.x, install nothing: clone the repository and
start each session with `pi --extension /path/to/TokenEconomizer/plugin/pi/tokeneconomizer.ts`,
using your clone's full path; `git pull` in the clone updates it.

**2. Check it.** Start a new Pi session and type `/te status`. The commands are `/te status`,
`/te microskills`, `/te config …` and `/te repos`; from a terminal, inside the repository,
`~/.tokeneconomizer/bin/te --host pi <command>`. oh-my-pi (`omp`) loads the same extension; its
sessions count as Pi's, and in a shell `omp` runs, `te` picks `pi` by itself. Tool pruning does
not apply: Pi loads four tools. In print and JSON modes the plugin's notices go to stderr. A turn
that is still stuck after the loop guard's redirect gets a notice: press **Esc** to abort it, or
Ctrl+C to end a `pi -p` run (a command Pi started then runs on until it finishes).

**3. Work normally.** See [What to expect](#what-to-expect).

**Model calls.** The proposer and the loop guard's judge run `pi --print` with no extensions,
on your default model (`paid_model` names another). If that model's provider comes from an
extension (a company gateway, a package's provider), list the extension's file in
`pi_extensions` so the calls can reach it; it loads with no tools. If the first `pi` on your PATH
is a wrapper the calls should not run, set `pi_cli` to the real one. oh-my-pi's `omp` runs the
same calls: inside an omp session it is preferred, and with no `pi` on PATH `pi_cli` falls back
to it; a side call leaves out the flags that CLI reports unknown (`--no-prompt-templates`,
`--no-mcp`). Only `omp` 19.2.0 or newer is chosen -- there `--no-tools` turns MCP off as well --
and what has been run on omp itself is one such side call on 19.4.0, its text and usage read
back ([docs/PLUGIN.md](../docs/PLUGIN.md)); an omp session with the plugin loaded has not been
run here (#166 reports one).

**Update.** `pi update --extensions` (plain `pi update` does not update extensions).

**Uninstall.** `pi remove git:github.com/microsoft/TokenEconomizer` (the source you installed
from); `pi config` turns it off without removing it. Optional: `rm -rf ~/.tokeneconomizer`.

## Cursor

**1. Install.** From the TokenEconomizer checkout, build a local Cursor plugin:

```sh
python scripts/build_plugin.py --out ~/.cursor/plugins/local/
```

Reload Cursor. In **Customize**, confirm `tokeneconomizer` is installed, then open a repository and
send a prompt.

**2. Check it.** From a terminal in that repository:

```sh
~/.tokeneconomizer/bin/te --host cursor status
```

Cursor's command hooks provide the session, prompt, successful and failed tool, and completion
events used by the adapter. The transcript format is private and its hooks do not report per-session
token usage. TokenEconomizer records only the relevant hook events under its private state folder,
uses them to learn repository facts and watch for loops, and reports Cursor session cost as
unavailable. The loop guard's model calls use `cursor-agent` in read-only Ask mode; their token
usage is also unavailable in the current CLI output. Headless runs (`cursor-agent -p`, verified on
2026.11.05) deliver no prompt or stop hook, so the adapter counts prompts from Cursor's own
transcript and closes the turn when the run ends as completed. Cursor support is macOS and Linux only.
On Windows, Cursor runs these hook commands through PowerShell, which cannot run the POSIX
`te-hook` launcher.

Tool pruning follows the global setting and is not applied to Cursor. Cursor commands run from a terminal:
`~/.tokeneconomizer/bin/te --host cursor <command>`.

## Grok Build

Experimental; verified on grok 1.0.70. Grok runs Claude Code plugins and their hooks, so the plugin
installs as the Claude Code one does:

```sh
git clone https://github.com/microsoft/TokenEconomizer.git
grok plugin marketplace add "$PWD/TokenEconomizer"
grok plugin install tokeneconomizer --trust
```

Without `--trust`, grok shows the source, warns that installing activates the plugin's hooks, and
stops. Grok (1.0.112) copies the plugin directory without its `lib` link to the package; the
copy finds the package in the checkout grok's `installed-plugins/registry.json` records, so keep
that clone where it is. Grok leaves plugins off until they are enabled: check `grok plugin list` (`grok plugin enable
tokeneconomizer` if it is off), then start a new session. If TokenEconomizer is already installed for Claude Code, grok runs it from `~/.claude/plugins`
too, and nothing more is needed. Either way the hook file passes no `--host`: the plugin tells grok
from Claude Code by the fields only grok sends (`hookEventName`) and by its session folder
(`~/.grok/sessions`), and a hook run from a Claude Code session is still Claude Code.

**Check it.** From a terminal in the repository: `~/.tokeneconomizer/bin/te --host grok status`.
Grok's tool shell and plugin slash commands were not checked, so run commands from a terminal.

What grok does differently, and so what to expect:

* **Micro-skills arrive with the first tool call.** Grok reads only a message for you from a
  `SessionStart` hook, and discards a `UserPromptSubmit` hook's output; the one channel to the
  model is a `PostToolUse` hook's `additionalContext`. The plugin saves the session's start context
  (under `~/.tokeneconomizer/grok-start/`) and adds it to the first tool result, once. A session that
  answers without a tool call never gets it. A resumed session is not given it again, as grok keeps
  that note in the conversation.
* **No tool pruning.** Micro-skills and the loop guard only.
* **Stopping a stuck turn** is Ctrl+C; Esc does not cancel a turn in grok. Grok shows a hook's
  message to you only from `SessionStart`, so the still-stuck line is also passed on by the model.
* **Interrupted turns** (`StopCancelled`) are closed when your next prompt arrives, as on Claude
  Code. At the end of a session grok fires one more, observe-only `Stop` (reason `shutdown`); the
  plugin ignores it.
* **Cost.** The session's tokens come from the `usage.json` grok keeps with the session; xAI models
  are not in the price table, so they are priced on the labelled fallback curve.
* **Model calls.** The proposer and the judge run through `grok -p --output-format json` in a
  throwaway folder on your default model (`paid_model` names another), with the shell, edit, write,
  web and subagent tools removed. Each such call leaves a session under `~/.grok/sessions/` that
  the plugin does not track.

**Uninstall.** `grok plugin uninstall tokeneconomizer`. Optional: `rm -rf ~/.tokeneconomizer`.

## opencode

**1. Install.** One plugin file serves opencode 1.x (the `server` entry) and 2.x (the `setup`
entry). Link it where opencode looks for plugins, keeping it next to `scripts/` and `lib/`:

```bash
mkdir -p ~/.config/opencode/plugins
ln -s /path/to/TokenEconomizer/plugin/opencode/tokeneconomizer.ts ~/.config/opencode/plugins/tokeneconomizer.ts
```

(Per repository: `.opencode/plugins/`.) Python 3.10+ must be on `PATH`, or named by `TE_PYTHON`.

**A copied plugin, not a link,** has no `scripts/` beside it, so it cannot find the dispatcher on
its own. Point it at the checkout: `TE_CORE_PATH=/path/to/TokenEconomizer`, or `TE_PLUGIN_ROOT`
at the directory that holds `scripts/`. Without one of them a copied plugin starts no hook at all.
The state launcher (`~/.tokeneconomizer/bin/te`) is written once a hook has reached the
dispatcher, so it cannot make the first one work. On 2.x the variable must reach the service —
`opencode service restart` from a shell where it is set (see below).

**2. Check it.** Run a session, then `~/.tokeneconomizer/bin/te --host opencode status` in the
repository, or `/tokeneconomizer/status` in an opencode 2.x session. On 2.x the plugin also
registers `/tokeneconomizer/microskills`, `/tokeneconomizer/config` and
`/tokeneconomizer/repos`; on 1.x every command runs from a terminal. Tool pruning does not
apply. Micro-skills is off by default: `te --host opencode config set microskills=on` (or
`envfacts`, without model calls).

**Environment variables on 2.x.** opencode 2.x runs plugins in its background service, not in
the terminal you start it from, so a `TE_` variable you set there (`TE_DISABLE=1`, `TE_PYTHON`,
...) reaches the plugin only once the service restarts: `opencode service restart` from a shell
where it is set. Settings made with `te config` need no restart.

**How it hands a session over.** On 1.x the plugin exports the session with `opencode export` at
the end of every turn and sends the path; on 2.x, which has no export command, it records the
session from its events and writes the same JSON (where that copy holds no prompt, the fold reads
2.x's `opencode session export` instead). A turn ends at 2.x's `session.execution.*` events or
the documented `session.idle`, whichever the release emits; a headless `opencode run` is folded
when its turn ends and a deleted session when it is deleted. Quitting the TUI gives a plugin no
chance to say so, so the plugin hands a session over itself once it has been quiet for 10
minutes — the window TE's own recovery uses (`fold.STALE_S`; `TE_OPENCODE_QUIET_MS` overrides it,
floor 10 s) — whether or not a later session start ever arrives.

**Model calls.** The proposer and the loop guard's judge run through `opencode run` on your
default opencode model (`paid_model` names another): tools that change anything are denied,
the session is deleted afterwards, and no other plugin runs (`--pure` on 1.x; `--standalone` on
2.x). On 2.x a reply that used no tool carries no usage, so its cost is estimated.

**Verified live,** on opencode 1.19.5 and 2.2.0 (Python 3.12), with a scripted local model
endpoint and, on 1.19.5, the free `opencode/big-pickle` model; the 2.x entry is also exercised
against 2.2.5 in CI:
the plugin loads; sessions are folded with real usage and model; facts learned over five sessions
reach the next session through the system prompt; the loop guard's judge ran, nudged a
failing edit-and-test loop, and the redirect arrived in the model's next tool results; the
still-stuck notice was printed (`opencode run`) and the first notice shown as a TUI toast
(1.19.5); a session quit with Ctrl+D in the TUI was folded by the next start.

**Not covered:** the 2.x TUI, and notices on 2.x, which go to the server's stderr rather than a
toast. A `read`, `task` or `*` permission denial stalls opencode 1.19.5 at start-up, which is why
the side call denies only `bash`, `edit`, `webfetch` and `websearch`.

## Hermes Agent

Experimental, and narrower than the other agents: **micro-skills and the loop guard**, on Hermes's
**classic CLI** (`hermes`, `hermes chat`), **one-shot runs** (`hermes -z`, `hermes chat --oneshot`),
the **terminal UI** (`hermes --tui`), the **Desktop app**, and gateway sessions (the API server and
messaging platforms such as Discord and Telegram) and `cron` runs, with `terminal.backend: local`.
Tested on 0.22.5; the terminal UI on 1.0.2 only, in one live session with a scripted model; Desktop
on 1.0.3, against the real gateway with a scripted model but not in the app itself (reported in
#402). The gateway and `cron` sessions have been exercised against a recorded `state.db` and not
against a live platform. Where Hermes has `register_command`, `/te` runs the command line below.

**1. Install.** Link the plugin directory, keeping it next to `scripts/` and `lib/`, enable it, and
restart the gateway, which is what runs your sessions:

```bash
ln -s /path/to/TokenEconomizer/plugin/hermes ~/.hermes/plugins/tokeneconomizer
hermes plugins enable tokeneconomizer
hermes gateway restart
```

Do not use `hermes plugins install`: installing a subdirectory fetches only that folder, and its
security scan refuses the whole repository (`experiments/` holds shell lines it rates critical,
which `--force` does not override). A named
profile has its own `plugins/` directory (`~/.hermes/profiles/<name>/plugins/`), which has not been
tested. The plugin runs under the Python that runs Hermes; `TE_PYTHON` names another.

**2. Check it.** Run a session, then `~/.tokeneconomizer/bin/te --host hermes status` in the
repository (`doctor` says whether the link is in place). Commands run from a terminal. Micro-skills
is off by default: `te --host hermes config set microskills=on` (or `envfacts`, without model calls).

**Environment variables.** Hooks run in the gateway, not in the terminal you start `hermes` from,
so a `TE_` variable you set there (`TE_DISABLE=1`, `TE_PYTHON`, ...) reaches the plugin only once
the gateway restarts from a shell where it is set. Settings made with `te config` need no restart.

**How it hands a session over.** When a session is folded, the plugin copies its rows from
Hermes's `state.db`, read-only, to `~/.tokeneconomizer/hermes-sessions/<id>.json`, which is private
to you and holds the tool calls and their results; a prompt is kept as a placeholder, and what the
model replied is not kept. A one-shot run is folded when its turn ends. A session in the classic CLI,
the terminal UI or Desktop is folded when Hermes finalizes it. One that never reaches an end (a
killed terminal, a gateway that died in a turn) is folded by the next session's start in that
repository, once its hooks have been quiet for 10 minutes. A session whose rows cannot be read then
stays unfolded and is tried again at each later start in that repository, for a week after its last
hook; after that it is recorded as unreadable.

**Which repository.** Each session names its own directory, so sessions in different repositories
can run at once in the one gateway; the gateway's working directory and `TERMINAL_CWD` are never
used. A session's directory is its row's `cwd` in Hermes's `state.db`. A gateway or `cron` session
whose row records none takes the `terminal_cwd` of its chat's routing entry (`gateway_routing`),
then the directory Hermes scopes to the running turn; with none of these it is not followed yet,
and is looked at again at its next hook. Any other session with no directory on this machine is not
followed. A `cron` run is one turn and ends with it; a gateway chat ends at `/new` (a finalize or a
reset), at shutdown, or, if neither fires, when the next session starts in its repository after 10
quiet minutes.

**`/te`.** It runs in the repository of the session that typed it, found as above and by the chat's
`session_key`. `/te --cwd PATH status` names another. A session with no directory gets
`te: no working directory for this session; pass --cwd PATH`.

**Model calls.** The proposer and the loop guard's judge run through `hermes chat --oneshot --source
tool` on your default Hermes model (`paid_model` names another; `hermes_cli` or `TE_HERMES_CLI`
names the `hermes` to run). The call offers the model no tool (`-t bot_room`, an empty toolset)
and loads no rules or memory. It runs in your gateway, from a background job, and the plugin skips `tool` sessions, so
sessions you run yourself with `--source tool` are not followed either. Hermes also generates a
title for each call: what the call and its title spent is charged to the ledger, and then the
session is deleted. One that cannot be read yet, after a timeout, is kept and settled by a later
call, and one that still has no end 10 minutes after the timeout is charged for what it spent so
far, so either can sit in `hermes sessions list --source tool` until the next call.

**A redirect** arrives as a first key, `tokeneconomizer_redirect`, in the tool's JSON result, which
stays valid JSON with every other byte as it was. Hermes marks `web_*`, `browser_*` and `mcp_*`
results as untrusted data the model must not obey, so a redirect waits for the next other tool
result in the turn, and is dropped if there is none.

**Verified,** on 0.22.5 (Python 3.14) with an isolated `HERMES_HOME` and a scripted local model
(`tests/test_hermes_plugin.py`; run it with `TE_HERMES_E2E=1 TE_HERMES_BIN=<hermes>`):
`hermes plugins validate` passes, and a linked plugin enables and loads; facts reach the system
prompt; two repositories' sessions ran at once and were folded and priced apart; in a failing
one-shot turn the judge ran through a side call into the same gateway, the redirect arrived in a
tool result, and the side call's sessions were charged and gone; a compression in a turn stayed
one session.

**Verified with a real model** (`upstage/solar-mini4:free`, a person's own Hermes): a classic CLI
session that left with `/exit` and a run of `hermes -z` were folded and priced, the fold's token
counts matching Hermes's; in five one-shot sessions `envfacts` learned that bare `pytest` fails in
a repository where `python -m pytest` works, and the next session's first test command took the
working form; a side call answered, its reply and title were charged, and its session was deleted;
the judge ran on a real turn and spared it.

Later, in forced failure loops with a seeded envelope and lowered thresholds: the judge called turns
stuck at 0.80 and 0.90 and spared one at 0.62, a redirect it wrote and two from the backstop reached
the agent in tool results, and the still-stuck notice fired twice. With `microskills=on`, the
proposer ran after the 2nd and 5th sessions and recorded the working test command. A session cut
off in mid-turn by a gateway that died, and two timed-out side calls, were recovered as described above.

**Not covered:**

* Whether a redirect changes a real model's course. In the loops above the agent was told to keep
  repeating, or ran beside another session in one directory.
* The still-stuck notice reaching a person: in both turns where it fired the model did not repeat it
  while it worked, and both were cut off before a final reply. Killing `hermes -z` from outside
  (SIGTERM) left its turn running in the gateway; whether the notice's Ctrl+C stops one is untested.
* Facts in a real session's system prompt are seen in the plugin's log only: `state.db` held no
  `system_prompt` for those sessions. A scripted run shows them in the request.
* `/new`, Ctrl+D and a killed terminal. A compression that changes the session's id is tested
  offline only; the ones seen kept the id.
* A session resumed after it was folded: its later turns are neither learned from nor priced, since
  a session folds once. That rule is shared by every agent. It matters more here, because a one-shot
  run folds as soon as its turn ends, so `hermes -c` after `hermes -z` always lands on it.
* Sessions created over ACP are ignored, on purpose: nothing has been verified there. So are
  subagents, whose tokens are counted with their session and whose tool calls are not.
* Desktop has been run against the gateway, not in the app's own window; its tests use the `gui`
  and `local` rows seen on Hermes 1.0.3, both with `created_source` `desktop`. Rebuilding the
  agent does not end the conversation.
* In the terminal UI, a chat moved to another folder (`desktop_project`) keeps the repository it
  started in; resuming another session ends the one it leaves, so if that one is resumed later, its
  new turns are not learned from; and a notice at a session's end is not shown, since the gateway
  has no viewer left to show it.
* Remote terminal backends, named profiles and `plugins.isolation: host`.
* Tool pruning. Hermes has no per-repository tool setting. `llm_request` middleware removed a tool
  from a request in a probe, but keeping a session's list stable across its cache has not been built.
* Notices. Nothing a hook can call was seen to reach the person (`post_message` returned ok and
  printed nothing under `hermes -z`). The still-stuck line goes through the model, as on Claude Code;
  other notices are logged, and returned when Hermes finalizes the session.
* Edits made inside `execute_code` do not count as edits, and a call made by a subagent does not
  reach the guard. Hermes has a repeated-failure warning of its own, which runs beside this one.

A turn whose model runs its tests from a script it wrote does not count them as verification (a
limit on every agent, [`docs/PLUGIN.md`](../docs/PLUGIN.md) §5), so a failed one can end "green". A
judge call on a real turn cost about 14k effective tokens, far more than a short side call, because
a turn's digest is what it reads.

Micro-skills' block must fit Hermes's 4,000-character prompt section, which it does at the default
`microskills_max_tokens`; a much larger one is dropped with a warning in Hermes's log. Hermes may also
log a warning for the empty section of a session with no facts.

**Uninstall.** `hermes plugins disable tokeneconomizer`, `rm ~/.hermes/plugins/tokeneconomizer`,
`hermes gateway restart`. Optional: `rm -rf ~/.tokeneconomizer`.


## Antigravity CLI

Experimental: **micro-skills' LLM-free facts**, tested against `agy` 1.5.1 and 1.5.2 on Windows 11, macOS and Linux.

**1. Install.** Build the self-contained plugin, which copies the package into it, and install the
directory:

```bash
python scripts/build_plugin.py --out dist/marketplace
agy plugin install dist/marketplace/tokeneconomizer
```

`agy plugin validate dist/marketplace/tokeneconomizer` checks it. agy reads the plugin's hooks
from `hooks.json` at the plugin root; the `hooks/hooks.json` beside it is Claude Code's, and agy's
validator says it is never loaded.

**2. Check it.** Run a session, then `~/.tokeneconomizer/bin/te --host antigravity status` in the
repository (on Windows, `<plugin>\scripts\te.cmd --host antigravity status` in the repository;
`<plugin>` is the folder above `scripts\te_bootstrap.py` in `%USERPROFILE%\.tokeneconomizer\bin\te.json`, which the first session writes).
agy plugins load no slash commands, so every command runs from a terminal. Micro-skills
is off by default: `te --host antigravity config set microskills=envfacts` (on Windows: `<plugin>\scripts\te.cmd --host antigravity config set microskills=envfacts`).

**How it works, and what it does not do.**

- Three hooks are registered: `SessionStart` (injects the learned facts), `PreInvocation` (before
  every model call: opens a turn at a new prompt and reads the tool results since the last call)
  and `Stop`.
- It never registers `PreToolUse`: a `PreToolUse` hook that prints `{}` makes agy deny the tool.
  `PostToolUse` is unused: its payload holds no tool result, so the results are read from the
  conversation's `transcript_full.jsonl` instead. A cursor into it is kept in
  `~/.tokeneconomizer/antigravity-sessions/`, private to you.
- agy has no `SessionEnd`: a conversation is folded by the next session start in that repository,
  once its transcript has been quiet for 10 minutes.
- Tool pruning is not available. Calls a subagent makes are not in the transcript and are not seen.
  The transcript names no model, so session cost is priced on a labelled fallback, and older agy
  versions leave token counts out of most of it.
- The plugin makes no model call through `agy`: it has no option that runs a prompt with every
  tool off, and such a call's prompt holds text a repository controls. So micro-skills' paid
  proposer never runs, and the loop guard, which needs a judge's verdict to act, never redirects
  a turn.

## Factory Droid

Experimental. Full notes are in [`docs/DROID.md`](../docs/DROID.md).

**1. Install.** Droid needs a native plugin layout, so build the Droid bundle (it copies the
Python package into `lib/`, since Droid copies the plugin directory into its cache):

```sh
python scripts/build_plugin.py --droid
droid plugin marketplace add "$PWD/dist/tokeneconomizer-droid"
droid plugin install tokeneconomizer@tokeneconomizer-droid --scope user
```

Start a new Droid session: hooks are snapshotted at startup.

**2. Check it.** Run `/tokeneconomizer-status`, or from a terminal in the repository
`~/.tokeneconomizer/bin/te --host droid status`.

**3. Import earlier sessions.** Droid's own logs are read by the same history import as the
other hosts:

```sh
~/.tokeneconomizer/bin/te --host droid history import
```

It runs only into a repository with nothing folded yet and makes no model call. Start sessions
in the project's own folder: a directory that holds several repositories is learned as one.

**What works.** Micro-skills, the loop guard and session cost. Droid writes each session's
`tokenUsage` to `<session id>.settings.json` beside its log, and the plugin prices the session
from it (an unknown model is labelled `fallback`). **What does not:** tool pruning, because the
TUI has no persistent per-tool setting (Factory issue #65). **Model calls** run through
`droid exec` and are off until `config set droid_sidecall=on` (or `TE_DROID_SIDECALL=1` in a
terminal session): that command writes a session log of its own, so enabling it is a deliberate
choice. When on, they run with `--only-tools Read`, so `Read` is the only tool they may use;
Droid has no setting for none at all. With it off, `microskills=envfacts` still learns.

**Verified live on 2026-11-05:** a fact reaching a live Droid model. A new session
(`bb18c4fc`) received the 793-character block as `hookSpecificOutput.additionalContext`, and the
model repeated it verbatim. The hook output is covered by tests; Droid appending it to the
model's context has now been observed.

## OpenClaw

The experimental adapter observes **all tools** that OpenClaw reports through
`after_tool_call` for the agents you select. This covers direct tools and tools invoked
through Tool Search, including tools added later. Observation requires no catalog, transcript
access, prompt changes or model calls. Calls rejected before OpenClaw emits a hook are
invisible. Active interventions are opt-in.

**Install.** From the repository root, build a self-contained directory with Python 3.10+
and link it into OpenClaw. Review the local plugin when prompted. Keep the linked directory
in place and rebuild it after updating the checkout.

```sh
python3 scripts/build_plugin.py --openclaw
openclaw plugins install --link "$PWD/dist/openclaw/tokeneconomizer"
```

**Start in observation mode.** Merge this example into `plugins.entries`, replacing
`reader` with the agent ID. An empty agent list observes nothing.

```json
{
  "tokeneconomizer": {
    "enabled": true,
    "hooks": {
      "allowPromptModification": false,
      "allowConversationAccess": false,
      "allowModelRequest": false
    },
    "config": { "mode": "observe", "agents": ["reader"] }
  }
}
```

Reload the plugin and check the hooks with
`openclaw plugins inspect tokeneconomizer --runtime --json`. In the minimal setup above
only `after_tool_call` runs. If Python cannot be found, set `TE_PYTHON` to an absolute
interpreter path in the gateway environment.

**Read the measurements.** Open `~/.tokeneconomizer/openclaw/observations.json` (or
`openclaw/observations.json` under `TOKENECONOMIZER_HOME`). Each agent scope has counters
for direct and dispatched attempts, outcomes and per-tool usage. OpenClaw 2026.12.8 emits
an extra inner event for a dispatched tool. The observer counts the outer attempt once.
A missing result is incomplete. Repeated failures count by category within a run.

A recovery means the same tool succeeded later in that run. After an unknown identifier
or invalid arguments, the observer tracks the failed and successful input shapes. Four
distinct confirmations teach a pattern using the micro-skill lifecycle. `matches` counts
later failures that fit learned patterns. These are candidates for investigation. The
agent may also have changed values on its retry, so matches cannot establish avoided
calls or cost savings. The observer records only hashes, outcome categories, routing
and counters, with bounded histories. It discards values and error text. A full queue
drops new observations with a warning and lets the agent continue.

**Inspect one agent.** The standalone package includes `scripts/te`. Use the same
state directory and profile as the gateway. If it sets neither variable, omit
both options. The command also accepts `OPENCLAW_STATE_DIR`, `OPENCLAW_PROFILE`
and `TOKENECONOMIZER_HOME` from the environment.

```sh
scripts/te openclaw --agent reader --state-dir "$HOME/.openclaw" --json
printf '%s\n' '["weather","calendar__list_events"]' |
  scripts/te openclaw --agent reader --state-dir "$HOME/.openclaw" --catalog -
```

The report separates recoveries from hook decisions. In active mode it counts
hints, corrections, blocked calls and deferral proposals returned by the
adapter. A proposal does not prove that the host changed its listing. For usage
it counts the input, output, cache read and cache write tokens that OpenClaw
reports via `llm_output`, even when the agent has no tools. Each field shows
how many reports contained it. On hosts without attempt IDs, identical token
reports in the same run and session count once within the replay window. These
are usage measurements. They cannot establish savings or billing.

For a read-only preview, give `--catalog` a file or stdin (`-`) containing a
JSON array of current eligible tool names. Supply only direct tools that the
host can place automatically. The preview evaluates a fresh session, even on
hosts without the placement hook. It neither changes permissions nor stores the
supplied names. The hook always uses the host's own eligible list.

**Optional corrections for read tools.** The separate `tools` list controls which tools
can learn actionable rules. Only list tools you have verified are read-only and aliases
you know have the same meaning. The adapter cannot determine side effects. For example,
add this to the plugin's `config` alongside `agents` and `mode`:

```json
{
  "tools": [
    {
      "name": "calendar__list_events",
      "aliases": { "start": "start_date", "end": "end_date" }
    }
  ]
}
```

A rejected `dispatch_action` and a successful retry must occur in the same run with the
same configured tool and resulting fields. The dispatcher's schema must omit each alias
and require its replacement. A hybrid identifier such as `mcp:calendar__list_events`
requires independent confirmation of the exact registered MCP target. The evidence lives
in `corrections.json` next to the observations. General observations cannot authorize
a rewrite.

Set `mode` to `"correct"` to register `before_tool_call`. After four distinct confirmed
runs the hook can adjust those names while preserving values. Colliding fields and
unavailable hooks leave calls unchanged. A rejected canonical call retires the rule.
Switch back to `"observe"` to stop applying corrections, or disable the plugin to stop
observing too.

### Active mode

To enable the three mechanisms together, use the following plugin entry and set
`TE_MICROSKILLS=envfacts` in the gateway environment. The shared micro-skills
setting defaults to off. This adapter makes no secondary model calls.

```json
{
  "tokeneconomizer": {
    "enabled": true,
    "hooks": {
      "allowPromptModification": true,
      "allowConversationAccess": true,
      "allowModelRequest": false
    },
    "config": { "mode": "active", "agents": ["reader"] }
  }
}
```

The two grants allow OpenClaw to send prompt and completion events to this plugin.
It ignores the prompt, messages and tool output text. The local Python process
receives tool names and validated field labels when needed. The stored history
contains only digests, ordinals, flags and counts. The usage hook reads numeric
usage fields and identifiers only. Use a separate state root per
gateway. Agents are scoped by OpenClaw state directory, profile and agent ID.
Active mode applies learned dispatch corrections only to entries in `tools`.
You can also configure [per-agent checks](#different-policies-in-one-gateway).

- **Micro-skills.** After four distinct runs with the same rejection and recovery,
  a new session can receive a short hint for a tool in its authorized catalog.
  Field names must match both a complete validation schema and a successful
  shape. Schema labels stay in memory. After a process restart the hint can
  still identify a confirmed MCP spelling or suggest checking the schema.
  Conflicting recoveries suppress a hint. The shared fact and token limits apply.
- **Loop guard.** Three failed attempts with identical tool and arguments cause
  a fourth matching attempt in that run to return guidance without executing.
  Different arguments are eligible immediately. A success clears the run's
  failures. Blocked attempts do not count as new failures. The guard keeps
  argument fingerprints in memory only. It also checks `tool_describe` on
  the first attempt for IDs shaped like `mcp:server:server__name`. It checks
  the first 256 characters for internal whitespace, another colon or a long
  run of repeated text in the MCP name. Long names alone pass through.
  Hosts that provide `toolDescriptionLookup` can confirm that a name is
  valid or ambiguous, overriding the format check. With both `loopGuard`
  and `corrections` enabled, the adapter can repair an unknown ID when the
  host supplies one visible, permitted candidate for that exact request.
  It accepts extra text after whitespace, one repeated server suffix or
  a repeated server and tool fragment followed by text or a runaway
  repetition of the same tool name. For example, both
  `mcp:demo-archive:demo-archive__find more details` and
  `mcp:demo-archive:demo-archive__find-archive` can resolve to
  `mcp:demo-archive:demo-archive__find`. If a request contains two comma-separated
  IDs, the host must confirm both references in order for the same permitted
  target. At least one ID must match exactly. The other may repeat the server
  suffix. The adapter skips repair for different targets, a third reference
  or input longer than 65,536 UTF-16 code units.
  A repair changes only the ID in `tool_describe` and counts one correction.
  It never redirects `dispatch_action` or authorizes a future correction.
  If a malformed ID cannot be repaired, the guard directs the agent back
  to `tool_search` and counts one block. This also applies on older hosts
  without lookup support. The check runs after the model has generated the
  call. Set `TE_LOOPGUARD=off` to disable it.
- **Tool pruning.** Successful turns with a reported catalog contribute one
  exposure per offered tool. A tool used even once, including a failed call,
  stays visible while its history is retained. The default threshold is ten
  completed turns across at least two sessions or five distinct sessions.
  The current session is excluded. `toolprune_protect` accepts name patterns.
  A supporting embedded host can move eligible automatic schemas to Tool Search
  at the next fresh listing. Tools remain searchable, describable and callable.
  Explicit placement and existing pinned listings are preserved. No deny list
  or host settings are written. Only `toolprune=auto` returns placement hints.

OpenClaw 2026.12.8 lacks `before_tool_search`. It can log an unknown-hook warning
and skip deferral. Hints and the guard work independently. For placement, use
an OpenClaw build that includes the hook, with structured Tool Search and automatic
placement. Check the first request of a fresh session and then search for and
invoke a deferred tool. A successful registration alone cannot establish savings.

Set `TE_SHADOW=1` to keep collecting evidence without applying any intervention.
Return to `observe` and revoke the two grants for the minimal observation path.
Start a new session to get a new listing after changing placement settings.

### Different policies in one gateway

Keep every participating ID in `agents`. Use `agentPolicies` to narrow what
each agent does. For example, inside the active plugin entry above, replace
`config` with this object.

```json
{
  "mode": "active",
  "agents": ["assistant", "planner", "reader", "observer"],
  "agentPolicies": {
    "observer": { "mode": "observe" },
    "assistant": { "mode": "describe-only", "corrections": true },
    "planner": {
      "mode": "active",
      "protectedTools": ["calendar__list_events"],
      "argumentChecks": [
        {
          "id": "mcp:catalog:catalog__search",
          "aliases": { "keywords": "terms" },
          "wrapStrings": ["terms"],
          "appendTo": { "extra_term": "terms" },
          "integers": ["limit"]
        }
      ]
    },
    "reader": { "hints": false, "loopGuard": true, "placement": false, "corrections": false }
  }
}
```

A policy never selects a new agent. A selected agent inherits the global mode
unless its policy requests a lower one (`observe`, `correct`, `active`, in that
order). A switch can disable part of a mode. No policy grants tool access.
`protectedTools` takes exact names. Protection vetoes deferral of eligible
direct tools and never promotes tools from search. On hosts that support the
`protect` result, the veto also covers competing placement plugins.

**Description repair only.** With global `active` mode, set the agent's mode to
`describe-only` and explicitly set `corrections` to `true`. The agent keeps
observing and can repair only the ID in `tool_describe`. For example,
`catalog__search_placeholder` can become `mcp:catalog:catalog__search` when
the host's `toolDescriptionLookup` confirms the original reference is unknown
and supplies that unique, available target. Only recognized suffixes qualify.
Exact and ambiguous references pass through. This mode skips dispatch changes,
retry blocking, training, prompt hints and placement. Without the opt-in or
host lookup it only observes.

**Argument checks before dispatch.** An active agent with corrections enabled
can use `argumentChecks` independently of learned rules in `tools`. Configure
only verified read tools and field mappings with equivalent meanings. Each
check requires one matching rule and a current `toolInputContract` from the
host for the exact `dispatch_action` MCP ID. Older hosts that omit this
metadata skip the check. Direct calls are unaffected.

For an individual read tool, set `"repairId": true` on its rule to accept
`mcp:catalog:search` and `mcp:catalog__search` for `mcp:catalog:catalog__search`.
This requires a fresh host contract with the original `requestedId` and one
available full `id`. Both names must match the same server and local name.
The adapter checks arguments before proposing the full ID. This setting is
off by default and independent of description repair.

A missing required field or a top-level type mismatch triggers the check.
In the example, if the tool requires a string array called `terms` and an
integer `limit`, the adapter can turn `{"keywords":"maps","limit":"5"}`
into `{"terms":["maps"],"limit":5}` on the first attempt. `aliases` renames
fields, `wrapStrings` wraps a single nonblank string, and `appendTo` adds
one extra string to an existing string array. `integers` accepts unsigned
decimal strings without leading zeros in JavaScript's safe integer range.
For date tools, use `"isoDates": ["start", "end"]` to require both timestamps
with a UTC offset or `Z` before applying a repair. Input already using those
field names is also checked for invalid timestamps. Optional fields can
remain absent on otherwise valid calls.

If fields collide or required information is still missing, the check blocks
that attempt and tells the agent which fields to verify. It never guesses
missing values or switches to another tool. OpenClaw still validates the final
arguments, including ranges and allowed values. `TE_SHADOW=1` or
`TE_LOOPGUARD=off` disables both per-agent interventions above.

With `agentPolicies` configured, agents in `observe` mode collect aggregate
tool outcomes, retries, recoveries, usage and duration. They skip training,
prompt hints, corrections, retry blocking and placement. Historical learning
remains stored and inactive. Without a policy map, the original observation
path still learns patterns from reduced tool events. The optional usage and
duration hooks need conversation access on the host. The adapter reads the
numeric measurements and identifiers, discarding conversation content.

Compare `tools.repeats` (same tool and failure category within a run) and
`tools.recoveries` with completed work. `durationMs.success` and
`durationMs.failed` each report a sample count, total and mean for whole
agent runs. A missing mean is `null`. These durations include tool execution.
The CLI preview reads local usage history and global settings only. Pass
only eligible names after removing the agent's protected tools and skip
previews for observers. The live hook applies the agent's actual policy.

## DeepSeek Harness (dsh)

Experimental, tested on dsh 0.2.2-rc.5 (macOS and Windows) and 0.3.0-rc.2 (Windows).

**1. Install.** dsh loads plugins from each profile's bundles. From the clone, add the plugin
folder by link, once per profile you run (`headless`, `web`, ...):

```sh
dsh plugin --profile headless add "link:$PWD/plugin/dsh"
```

dsh installs plugins with pnpm, so pnpm must be on your `PATH`. Restart dsh afterwards. To check
that the profile mounts it, `dsh --profile headless --dump-config` lists a `tokeneconomizer` row.

**2. Check it.** From a terminal in the repository:
`~/.tokeneconomizer/bin/te --host dsh status`. dsh has no slash command for it.

**3. Turn on micro-skills.** Facts are only injected once micro-skills is on (it is off by
default): `te --host dsh config set microskills=on`, or `TE_MICROSKILLS=envfacts` for the facts
that need no model call.

**What works.** Micro-skills, the loop guard and session cost. The plugin is a plain ES module
(`plugin/dsh/index.js`) that imports no dsh package; it runs the same hook dispatcher as the other
agents. Learned facts become a `tokeneconomizer` section of the system prompt, after dsh's own;
prompt-time context enters that step as a user message; a redirect is appended to the tool result.
Subagents get no hooks; their usage counts toward the session that started them. As dsh commits
each event, the plugin appends what it needs of it to
`~/.tokeneconomizer/dsh-sessions/<session id>.jsonl`, and folds and prices the session from that
file when dsh disposes of it or the process exits. DeepSeek's own models (`deepseek-flash`,
`deepseek-v4-pro`) are priced from DeepSeek's price list; a model the table does not name, such
as one a router serves under its own id, is priced on the fallback curve and labelled `fallback`.

**What does not.** Tool pruning, and history import (dsh keeps no session log the plugin can
read, so only sessions run with the plugin are learned from). **Model calls** run
`dsh --profile headless --json` with a patch that turns off every tool row, and stay off unless
`TE_DSH_SIDECALL=1` is set; `dsh_paid_model` (`provider/model`) picks their model.

**Verified on 0.2.2-rc.5,** in headless runs with no model key: the profile mounts the plugin;
one run fires `SessionStart`, `UserPromptSubmit`, `Stop` and `SessionEnd`, and the session is
folded with one prompt; a learned fact appears in the system message dsh builds, after its own
sections. **Verified live on 2026-11-24** in the web UI with a live model: a learned fact
reached the model, which ran the command it names; sessions were folded and priced; a session
reopened after a restart kept its turn count. **Verified live on 2026-12-01** on Windows, headless
and in the web UI: the loop guard judged a turn stuck through the side call and the redirect
reached the tool result the model read next; the side call answered with every tool off.
**Verified live on 0.3.0-rc.2 (2026-12-17)**, headless on Windows: a run whose subagent read a
file was folded once at `agent/disposed`, with the subagent's usage in the session's cost and the
turn's `completed` end reason. The third-party `dsh-tui` 0.2.19 cannot connect to dsh 0.2.x (it
speaks the older `/api` protocol).

## What to expect

The plugin works session by session: what it learns from a repository's earlier sessions is
applied to the ones that follow. Facts and the deny list take effect when a session starts; the
loop guard acts during a turn. Each agent learns on its own (what Claude Code learned in a
repository is not used by Codex there), while settings are shared by every agent.

- **Facts** (once you turn micro-skills on; it is off by default). Two sources propose them, in
  any language or toolchain. The first needs no model call: the same environment failure in a few
  sessions (a tool, interpreter, build or test command that fails as typed and works spelled
  another way). The second runs every `microskills_propose_every` sessions (3 by default): a model
  reads digests of the recent sessions (the commands run, including build, test and lint commands,
  the files edited, and each failing command with its error line, with paths relative to the
  repository) and writes facts about the repository, each with patterns that test it against later
  sessions. A fact becomes active once three sessions confirm it (for a proposed fact about the
  code, sessions that edited different files), and is injected at every session start while the
  failure it prevents keeps showing up, or keeps being avoided, in at least 40% of the sessions
  where it applies (over at least four). It is retired when a session contradicts it (for a
  command-spelling fact, two in a row). How much this helps depends on the repository's state and
  the tasks you run in it. A session start that adds facts says so once, in one line. A resumed
  session keeps the facts it started with, word for word, so its cached prompt still matches.
  `microskills` shows the facts injected and those still forming.
- **Deny list.** A tool, package or server that is loaded but never used here is left out without
  asking you, once it has gone unused over `toolprune_evidence` prompts (10 by default) across at
  least `toolprune_min_sessions` sessions (2), or over `toolprune_sessions` sessions of any length
  (5); Claude Code's `NotebookEdit` and Codex's `image_media` package need three times as long. A
  session that ran no prompt does not count. The list is written once the repository's sessions
  have been idle for `toolprune_quiet_minutes` (60 by default), so that no conversation you resume
  loses its prompt cache (a list that has waited a day is written anyway), and it applies from the
  next session, whose start says so once. `toolprune` shows a list still waiting.
  `toolprune restore` gives back what the plugin removed, and only that; what you give back is
  never removed again (`toolprune apply NAME` removes one again). With `toolprune=propose`, the
  list is only proposed, the session start says so, and nothing changes until you run
  `toolprune apply`. `toolprune=off` stops new lists but leaves an applied one in place;
  `toolprune restore` gives the tools back. A settings file the plugin creates is added to
  `.git/info/exclude`. Each checkout keeps its own settings file: a repository's clones share what
  was learned, and each gets the list when one of its own sessions ends.
- **Loop guard.** Quiet on normal turns, and idle until `loopguard.envelope_min_samples` turns in
  a repository (5 by default) have ended well: on their own, with no failing check after the last
  edit. After that, a turn that keeps hitting the same failures, or piles up errors, after
  `loopguard.min_turns` tool calls is put to a judge model. Only a "stuck" verdict with confidence
  `loopguard.judge_confidence` (0.7) or more attaches a redirect (written by that model) to a tool
  result (at the `aggressive` preset, an ambiguous verdict past the envelope also does), at most
  `loopguard_nudges` (1) per turn; if the turn is still stuck after that, a one-line notice tells
  you how to stop it. A long turn with no sign of looping is never judged. A turn past
  `loopguard.backstop_mult` (2.5) times the repository's usual length that also keeps churning
  edits through the same failures is redirected even if the judge disagrees. The plugin never
  stops a turn itself. Where the notice appears, and how to stop the turn, on each agent and in
  each mode: [When a turn gets stuck](../README.md#when-a-turn-gets-stuck).
- **Cost.** `status` shows each session's tokens, priced after it ends, and the plugin's own
  overhead: the loop guard's judge, and micro-skills' proposer when it is on. A session whose
  model is in no price table (xAI's on Grok; on Antigravity, whose log names no model, every
  session) is priced on a labelled fallback curve; `status` counts those sessions on a `pricing`
  line.

## Commands

| Command | What it does |
|---|---|
| `status` | what it has learned in this repository, what it did, and what your sessions cost |
| `microskills` | the facts it injects at session start, and those still forming |
| `microskills forget ID …` | stop injecting the facts with these ids (as `microskills` lists them), and never learn them again under that id or from the same evidence; an unknown id changes nothing |
| `microskills unforget ID …` | bring forgotten facts back, with the evidence they had |
| `toolprune` | the deny list: what it left out, what it would leave out next, and the evidence |
| `toolprune apply [ITEM …]` | apply a waiting proposal (with `toolprune=propose`), or the named items; from the next session |
| `toolprune restore [ITEM …]` | give back the plugin's entries (all, or the named ones); they are not removed again |
| `toolprune refresh-catalog` | record the tools a session loads (Claude Code, Copilot) |
| `toolprune measure` | the request with and without the proposal |
| `config` | the settings: what is on, and every value in effect |
| `config set KEY=VALUE … [--global]` | change settings for this repository (or every one); see [Settings](#settings) |
| `config unset KEY … [--global]` | remove the setting at this level, so the global value (or the default) applies |
| `repomap` / `repomap refresh` | the cached repository map / make it now (see [Repository map](#repository-map)) |
| `history` / `history import [--dry-run]` | Claude Code, Droid, Pi: what the import of this repository's earlier sessions did / run it now, or say what it would read (see [Earlier sessions](#earlier-sessions)) |
| `repos` | every repository it keeps state for: how it was identified, its sessions per agent, the checkouts seen |
| `repos migrate` | file state an earlier version recorded under the repository it belongs to (runs by itself, once, after an upgrade) |
| `repos merge KEY [INTO]` | merge one repository's state into another's (default: this one), for state whose checkouts are gone |
| `doctor` | check Python, the state directory, the agents found, how this directory was identified, and the error log |
| `feedback` | three questions for the authors (share a counts-only summary of what the plugin did in this repository? is it useful? a comment); sent only if you choose Share. `--send --useful ANSWER [--comment-stdin]` sends without asking (ANSWER: `yes`, `somewhat`, `no`, `cant-tell`); without `--send`, a link to the form with everything filled in, opened in your browser ([Feedback](../README.md#feedback)) |

How to run them:

| Agent | Inside the agent | From a terminal, in the repository |
|---|---|---|
| Claude Code | `/tokeneconomizer:<command>` | `~/.tokeneconomizer/bin/te --host claude <command>` |
| Codex | `$tokeneconomizer:<command>` (`status`, `microskills`, `toolprune`, `config`, `repos`, `feedback`) | `~/.tokeneconomizer/bin/te --host codex <command>` |
| Copilot CLI | `/tokeneconomizer:<command>` (interactive mode) | `~/.tokeneconomizer/bin/te --host copilot <command>` |
| Pi | `/te <command>` | `~/.tokeneconomizer/bin/te --host pi <command>` |
| opencode | 2.x: `/tokeneconomizer/<command>` (`status`, `microskills`, `config`, `repos`); 1.x: none | `~/.tokeneconomizer/bin/te --host opencode <command>` |
| Grok Build | none (run from a terminal) | `~/.tokeneconomizer/bin/te --host grok <command>` |
| Hermes Agent | none (run from a terminal) | `~/.tokeneconomizer/bin/te --host hermes <command>` |
| Antigravity CLI | none (run from a terminal) | `~/.tokeneconomizer/bin/te --host antigravity <command>` (on Windows: `<plugin>\scripts\te.cmd --host antigravity <command>`, in the repository) |
| Factory Droid | `/tokeneconomizer-<command>` | `~/.tokeneconomizer/bin/te --host droid <command>` |
| DeepSeek Harness | none (run from a terminal) | `~/.tokeneconomizer/bin/te --host dsh <command>` |

`doctor`, `history`, `repomap` and `microskills forget`/`unforget` run from a terminal (or as `/te …` on
Pi); there is no slash command or Codex skill for them. Quote a fact id that holds spaces or shell
characters: `te microskills forget 'form_repair:run_tests:pytest -q'`.

Inside an agent, each command is one model turn; from a terminal it costs nothing. Codex asks
before a command that changes something (`config set`, `toolprune restore`, `feedback`, ...),
since it writes outside Codex's sandbox (`feedback` also uses the network): choose **Yes, proceed**. The Copilot CLI runs these commands in
its interactive mode only and asks before each: choose **Yes**.

The launcher in `~/.tokeneconomizer/bin` is written by the first session; before that, use
`/path/to/TokenEconomizer/plugin/scripts/te`. From a plain terminal, `--host` defaults to the
agent that last worked in the repository.

## Settings

Each of the three mechanisms can be turned on or off on its own, and each has numbers you can
set by hand. Settings apply to the current repository, or to every repository with `--global`,
and are shared by every agent working in it. The examples use Claude Code's form; the same
`config` command on each agent is:

| Agent | Set one value in this repository |
|---|---|
| Claude Code | `/tokeneconomizer:config set loopguard=off` |
| Codex | `$tokeneconomizer:config set loopguard=off` |
| Copilot CLI | `/tokeneconomizer:config set loopguard=off` (interactive mode) |
| Pi | `/te config set loopguard=off` |
| any agent, from a terminal | `~/.tokeneconomizer/bin/te config set loopguard=off` |

**Turn a mechanism on or off:**

```text
/tokeneconomizer:config set microskills=on               # micro-skills, in this repository
/tokeneconomizer:config set toolprune=off loopguard=off
/tokeneconomizer:config set microskills=on --global       # in every repository
/tokeneconomizer:config                                # what is on, and every value in effect
```

| Mechanism | Key | `on` means | Other values |
|---|---|---|---|
| Micro-skills (off by default) | `microskills` | `envfacts+distiller`: facts found without model calls, plus a model proposing facts every `microskills_propose_every` sessions | `off`; `envfacts`: only the facts found without model calls; `distiller`: only the proposer |
| Tool pruning | `toolprune` | `auto`: applied without asking once your sessions have been idle for `toolprune_quiet_minutes` (or a day after it formed), from the next session, which announces it | `off`; `propose`: only proposed, applied when you run `toolprune apply` |
| Loop guard | `loopguard` | `nudge`: a judge model decides whether a looping turn is stuck; if so, up to `loopguard_nudges` mid-turn redirects, then a notice to you if the turn is still stuck | `off` (no judge either); `stop` is read as `nudge`, with a warning |

**Tune a mechanism:**

```text
/tokeneconomizer:config set microskills_max_facts=2            # inject at most two facts
/tokeneconomizer:config set toolprune_evidence=20              # wait for twenty unused prompts
/tokeneconomizer:config set loopguard_nudges=2 loopguard.min_turns=30
/tokeneconomizer:config unset loopguard.min_turns              # back to the default
```

| Key | Default | What it sets |
|---|---|---|
| `microskills_max_facts` | `4` | the most facts from repeated failures injected at session start (the proposer's facts are not capped) |
| `microskills_max_tokens` | `150` | the size of those facts' block, in tokens (about 4 characters each) |
| `microskills_propose_every` | `3` | sessions between runs of the fact proposer (the first run comes one session early: after the second, by default) |
| `microskills_repo_scope` | `off` | on Claude Code, learn the facts a command shows in the repository the call ran in, not the one the session started in; those facts are injected only in sessions started in that repository |
| `toolprune_evidence` | `10` | prompts a never-used tool must go unused, over at least `toolprune_min_sessions` sessions, before it is left out (three times as many for `NotebookEdit` and Codex's `image_media`; the web is never proposed) |
| `toolprune_min_sessions` | `2` | sessions those prompts must span; `1` lets a single session's prompts decide |
| `toolprune_sessions` | `5` | or this many sessions, however few prompts they ran |
| `toolprune_quiet_minutes` | `60` | how long the repository's sessions must have been idle before `auto` writes a deny list, so that no conversation resumed while its prompt cache is warm loses it (a list is written at the latest a day after it formed); `0` writes at once |
| `toolprune_protect` | none | tools never left out however long they go unused, by name or pattern (`mcp__headroom__*`), separated by commas (on Codex, capability packages: `collaboration`, `goals`, `image_media`); a deny rule the plugin added for one is removed at the next fold, and rules you wrote are never touched |
| `loopguard_aggr` | `default` | the guard's threshold preset: `conservative`, `default` or `aggressive` |
| `loopguard_nudges` | `1` | redirects per turn before the guard only tells you |
| `loopguard_single_pass` | `off` | when on, ask the stuck judge for the redirect in the same model call instead of running a separate redirect-writer call (when judge and redirect use the same non-local route); falls back to the separate writer if no redirect is returned |
| `loopguard.<name>` | from the preset | one guard threshold, set by hand (below) |

The guard looks for a turn that keeps editing the same files and hitting the same failures. It
also learns how long this repository's turns usually run when they end well (on their own, with
no failing check after the last edit): the *envelope*. Until `envelope_min_samples` such turns
exist the guard does nothing; after that, some thresholds are learned from those turns, on top
of the preset. A value you set with `loopguard.<name>` wins over both. Defaults at each preset:

| `loopguard.<name>` | `conservative` | `default` | `aggressive` | What it sets |
|---|---|---|---|---|
| `min_turns` | 28 | 20 | 14 | tool calls in a turn before it can count as stuck |
| `edit_churn` | 5 | 4 | 3 | edits to one file that count as churn |
| `distinct_edit_files` | 3 | 3 | 3 | files edited that count as scattered |
| `error_outputs` | 8 | 6 | 4 | failing tool results that count as sustained errors |
| `stagnation` | 0.30 | 0.20 | 0.12 | share of failures that repeat an earlier one |
| `envelope_pct` | 90 | 90 | 90 | percentile of the repository's well-ended turns the envelope starts from |
| `envelope_margin` | 1.5 | 1.25 | 1.0 | multiplier on that percentile |
| `envelope_min_samples` | 7 | 5 | 3 | well-ended turns needed before the guard acts |
| `backstop_mult` | 3.5 | 2.5 | 1.8 | past this multiple of the envelope, a turn the rule calls stuck is redirected even if the judge disagrees, then flagged to you |
| `judge_confidence` | 0.85 | 0.7 | 0.55 | how sure the judge must be that a turn is stuck |
| `gate_min_turns` | 24 | 18 | 12 | tool calls before the judge is asked (never fewer than `min_turns`) |
| `gate_error_outputs` | 8 | 8 | 8 | failing results that ask the judge without a repeated failure |

**Repository map** (off by default; see [Repository map](#repository-map)):

| Key | Default | What it sets |
|---|---|---|
| `repomap` | `off` | `on`: a map ranked toward the session's first prompt; `start`: the cached map at session start |
| `repomap_tokens` | `2048` | the map's size, in tokens |
| `repomap_python` | auto | the Python that has aider installed |
| `repomap_timeout` | `8` | seconds the first prompt may wait for a ranked map before the cached one is used |

<a id="earlier-sessions"></a>**Earlier sessions** (Claude Code, Droid, Pi). Claude Code keeps every
session's log (`~/.claude/projects/`, or under `CLAUDE_CONFIG_DIR`); so do Droid
(`~/.factory/sessions/`), Pi (`~/.pi/agent/sessions/`, or under `PI_CODING_AGENT_DIR`) and omp
(`~/.omp/agent/sessions/`), whose sessions are read as Pi's. With `history_import` on
(it is off by default), the first session start in a repository where nothing has been folded
yet reads that repository's earlier sessions from there, in a background `te history import`,
oldest first and each once, without any model call; `history import` does the same by hand. A log
belongs to the repository its recorded directory is in; when that directory no longer exists,
to the repository whose root Claude Code would file under the same folder name (an exact match;
a Pi or omp log is then left out).
Left out: a log written in the last ten minutes, one the plugin already saw, one with no prompt,
one over 256 MB, one older than `history_days`, and a one-prompt `claude -p` or SDK run (Pi's
logs do not tell a `pi -p` run apart, so those are read). A
repository that already has folded sessions is not imported into (`history import` says why), so
that earlier sessions are never learned after later ones; a session that ends during the import is
folded after it. A deny list that rests on those earlier sessions is only proposed, even with
`toolprune=auto`: the next session start says so, and nothing changes until you run `toolprune
apply`. `status` counts the earlier sessions on their own. Since a repository's history is read
only before its first session is folded, turn the import on right after installing
(`config set history_import=on --global`), or run `history import` in a repository before its
first session there ends.

| Key | Default | What it sets |
|---|---|---|
| `history_import` | `false` | `true`: a repository's first session start reads its earlier sessions |
| `history_max_sessions` | `200` | the most recent earlier sessions read |
| `history_days` | `365` | how far back, in days |
| `history_dirs` | none | further folders of logs to read, separated by commas: Claude Code `projects` folders, Pi and omp `sessions` folders |

**Other settings:**

| Key | Default | Values |
|---|---|---|
| `enabled` | `true` | `false`: the whole plugin is off; its hooks return at once and record nothing |
| `paid_model` | `""` | model for the plugin's own calls on every agent; empty: `haiku` on Claude Code, the agent's own default model on Codex and Pi, on Copilot `COPILOT_PROVIDER_MODEL_ID` or `COPILOT_MODEL` (unless it is `auto`), else a BYOK provider's Haiku, else Copilot's own default |
| `<agent>_paid_model` | `""` | the same for one agent (`claude`, `codex`, `copilot`, `pi`, `opencode`, `cursor`, `grok`, `hermes`), over `paid_model` |
| `claude_paid_effort`, `codex_paid_effort` | `""` | the reasoning effort of those calls: Claude Code `low` to `max`, Codex `none` to `max`; which values a model takes is the CLI's to say; empty: the CLI's default |
| `local_model` | `off` | `fm`: run the side calls `local_roles` names on Apple's on-device Foundation Models CLI (`/usr/bin/fm`, macOS 27 with Apple Intelligence) instead of the agent's CLI; see [On-device side calls](#on-device-side-calls-macos) |
| `local_roles` | `judge` | which side calls `local_model` takes: `judge`, `nudge` (the redirect writer), `proposer`, separated by commas |
| `local_judge_confidence` | `0.9` | how sure a stuck verdict from the on-device judge must be to count; below it the turn is spared |
| `pi_extensions` | `""` | Pi only: extension files (comma-separated paths) the plugin's own calls load, for a model whose provider an extension registers |
| `pi_cli` | `""` | Pi only: the `pi` the plugin's own calls run; empty: the first `pi` on PATH, else oh-my-pi's `omp` (inside an omp session, `omp` first) |
| `tool_roles` | none | tools the mechanisms do not know by name, each given the role of a built-in one: `tool=role` entries separated by commas, a tool by name or pattern, a role `shell`, `edit` or `read` (`mcp__serena__replace_content=edit,mcp__serena__execute_shell_command=shell`). Micro-skills read a shell tool's commands, and an edit tool's file counts as edited; tool pruning still knows each tool by its own name |
| `feedback` | `ask` | `off`: the plugin never asks for feedback, and `status` leaves the command out; the command still works ([Feedback](../README.md#feedback)) |
| `shadow` | `false` | decide and log everything, act on nothing |
| `mode` | `auto` | `interactive` or `headless` to override what the plugin detects |

**Where settings live, and when they apply.** For one session, an environment variable wins:
`TE_` plus the setting's name in capitals (`TE_MICROSKILLS`, `TE_TOOLPRUNE_EVIDENCE`,
`TE_LOOPGUARD_NUDGES`, ...), and `TE_LOOPGUARD_THRESHOLDS='{"min_turns": 30}'` for the guard's
thresholds; `TE_DISABLE=1` turns the whole plugin off. Otherwise the repository's
settings win over the global ones, and those over the defaults; `unset` goes back one level. A
change applies from the agent's next hook call: the guard at the next tool call, facts and the
deny list at the next session start. A new fact-size cap shows once the next session has ended.

**Only in some repositories.** Turn the plugin off everywhere, then back on in each repository
you choose; in a repository left off, the plugin records nothing:

```text
~/.tokeneconomizer/bin/te config set enabled=false --global
~/.tokeneconomizer/bin/te config set enabled=true          # in each chosen repository
```

**Earlier names.** Before the mechanisms were renamed they were `inject`, `untool` and `spiral`,
with settings such as `inject_max_facts`, `untool_evidence`, `spiral_nudges`, `spiral.<name>` and
variables `TE_INJECT`, `TE_UNTOOL`, `TE_SPIRAL`, ...; all of them are still read (`spiral=guard`
as `loopguard=stop`, which works as `nudge`), and a new name set alongside its old one wins.
`config set` writes the new name. The earlier commands `te facts` and `te untool`, and
`/tokeneconomizer:facts` and `/tokeneconomizer:untool`, still work.

## Repository map

An opt-in fourth mechanism: aider's map of the repository's key files and symbols (signatures
only, ranked by how much of the code refers to them), added to the session's context so the
agent knows where things are before it starts reading files. Turn it on per repository:

```bash
pip install aider-chat                      # or: pipx install aider-chat / uv tool install aider-chat
~/.tokeneconomizer/bin/te config set repomap=on      # settings are shared by every agent
```

- **What goes in.** At most `repomap_tokens` tokens (default 2048), once per session. On Claude
  Code, the Copilot CLI and Pi it is ranked toward the identifiers in your first prompt; if that
  takes longer than `repomap_timeout` seconds (about 5 s on a repository of Django's size, well
  under a second on a small one), the cached map is used instead. Codex gets the cached map at
  session start. `repomap=start` does that on every agent and never delays a prompt.
- **What it reads.** The files `git ls-files` lists, in every language aider understands,
  without vendored code, minified files or files over 256 KB.
- **Where it runs.** In whichever Python has aider: `repomap_python` if you set it, else the one
  behind an installed `aider` command, else the plugin's own. `te doctor` says which it found.
  The plugin never imports aider itself.
- **What it writes.** Nothing in the repository. The map and aider's tag cache live in the
  plugin's state directory. The map is cached per commit and remade in the background when
  `HEAD` moves.
- **What it costs.** No model calls. The map is part of every request of the session, so it
  costs on sessions that already knew where to look and saves on those that would have searched.
  `te status` shows its size.

## Using with rtk

[rtk](https://github.com/rtk-ai/rtk) compresses shell output. Install it on its own (`rtk init
-g`); it does not need to be part of this plugin, and the two do not get in each other's way:
rtk rewrites shell commands before they run, and this plugin reads sessions, injects context and
watches tool results. The plugin reads `rtk`-prefixed commands as the commands they wrap, and
rtk adds no tools for the deny list to see. `te doctor` reports an installed rtk.

One interaction to know: with rtk 0.45.0, `rtk pytest` prints nothing when pytest is missing (it
exits with code 1). The agent sees no error and the plugin cannot learn the "`pytest` fails here;
`X` works" fact from it. Commands that name their interpreter (`.venv/bin/python -m pytest`) are
not rewritten, so the commands that fact recommends keep working.

## Model calls and API keys

**With the defaults, the plugin's only model calls are the loop guard's**: the judge, asked about
a turn that shows signs of looping, and, when the judge finds the turn stuck, the redirect it
writes. Tool pruning never calls a model. Turning micro-skills on adds its fact proposer, once
every `microskills_propose_every` sessions (`microskills=envfacts` keeps only the facts found
without a model call); `loopguard=off` turns the judge off along with the guard.

What each call is sent, when it runs, and roughly how long its prompt is (about four characters to
a token). No call is sent file contents or your prompts:

| Call | When | What it reads | Prompt |
|---|---|---|---|
| Judge | in a turn that shows signs of looping, one call at a time, at most every 5 tool calls; after each "not stuck" answer the gap grows by 5 calls, up to 20 | the turn's last 24 actions (tool names, commands cut to 90 characters, edited file names, error signatures), its counts of edits, failing outputs and test runs, and how long this repository's turns usually are | at most about 1,500 tokens; the reply is a one-line verdict (plus the redirect when `loopguard_single_pass` is `on` on the same non-local route) |
| Redirect writer | right after the judge finds the turn stuck, at least `loopguard.judge_confidence` (0.7) sure (skipped when `loopguard_single_pass` is `on` on the same non-local route and the judge already wrote it) | the judge's digest | at most about 1,500 tokens; the reply is 2 to 4 sentences |
| Fact proposer | with `microskills=on` (or `distiller`), once every `microskills_propose_every` (3) sessions | digests of the last 8 sessions (for each: up to 12 command shapes, 6 checks and 6 failing commands with their error lines, all cut to 80 or 120 characters, and the edited files' names), and the facts already learned | a few thousand tokens, more when those sessions edited many files; the reply is a few facts and the patterns that test them |

Each call is one request through the agent's CLI, which adds its own fixed instructions to the
prompt; the plugin cannot leave those out, and the cost it records is the whole request's. The
calls use the model `paid_model` names; when it is empty, `haiku` on Claude Code, and on the other
agents the default listed under [Settings](#settings). `status` prints the repository's total as
`plugin overhead`, with its share of all tokens. Per session, the repository's `ledger.jsonl`
(under `~/.tokeneconomizer/repos/`) has the proposer's tokens in the session's record, under
`overhead`, and a record of its own for each judge call (`"kind": "overhead"`, with the session's
id).

These calls run through **your own agent's CLI**: `claude -p`, in safe mode where your Claude
Code has `--safe-mode` (none of your CLAUDE.md, plugins or hooks); `codex exec`; `copilot -p`,
with every tool removed; and `pi -p`, with nothing loaded but the model. So they use whatever your
sessions already use (a Claude subscription or Anthropic API key, your Codex login or OpenAI key,
Copilot's subscription, or the provider and login Pi is set up with), are billed there, and are
shown in `status`. Copilot with BYOK is the exception; see [Copilot CLI](#copilot-cli).

A call that gets no reply leaves a line in `~/.tokeneconomizer/errors.log`. If the CLI answers
that it is not signed in, that agent's calls are also paused (the loop guard then redirects only
at its backstop), the next session start says so once, and `config set microskills=on` (or
`loopguard=on`) tries again. `toolprune measure` on Claude Code makes its two calls the same way,
and only when you run it.

## On-device side calls (macOS)

With `local_model=fm`, the side calls `local_roles` names (by default the loop guard's judge) run
on the Foundation Models CLI that macOS 27 ships at `/usr/bin/fm` when Apple Intelligence is on:
a model on the Mac itself, with no login, key or network. The plugin sends it the same prompt it
would send the agent's CLI, on stdin, with greedy decoding; the judge's call also passes a JSON
schema for its verdict (`fm respond --schema`), which constrains what the model can return. Its
window is 4,096 tokens, enough for the judge's and the redirect writer's prompts.

The ledger charges an on-device call 0 tokens. Without `/usr/bin/fm`, or with its model not ready
(`fm models` does not list `system` with a `✓`; Private Cloud Compute's line does not matter), the
call goes to the agent's CLI as before, and a line in `errors.log` says why; a call `fm` cannot
answer (a prompt over its window, no reply) leaves a line there and goes to the agent's CLI too, so
turning this on never leaves the guard without its judge. While that CLI is paused (signed out),
the on-device judge still answers. On any system but macOS the setting does nothing. A stuck
verdict from the on-device judge counts only at `local_judge_confidence` (0.9) or above: its
confidences come in a few coarse steps, most of them above the guard's own `judge_confidence` (0.7).

```text
~/.tokeneconomizer/bin/te config set local_model=fm
~/.tokeneconomizer/bin/te config set local_roles=judge,nudge     # also the redirect writer
```

## Troubleshooting

| Symptom | Fix |
|---|---|
| a command prints an import error, or the hooks seem to do nothing | run `~/.tokeneconomizer/bin/te doctor` (or `plugin/scripts/te doctor` in the clone) and read its errors.log lines |
| errors.log says the package "was not found for the plugin" | the clone the plugin was installed from moved or is gone: add it again, or use the [self-contained install](#codex) |
| `TokenEconomizer needs Python >= 3.10 (this is 3.x)` | install Python 3.10+ or set `TE_PYTHON` to one |
| the deny list leaves nothing out after many sessions | run `toolprune refresh-catalog` (Claude Code, Copilot) |
| a Codex deny list was applied but nothing changed | trust the project in Codex; `~/.tokeneconomizer/bin/te --host codex doctor` says whether it is trusted |
| errors.log has `sidecall copilot: no reply`, and a session start says the plugin's model calls are paused | they cannot use a Copilot BYOK provider ([Copilot CLI](#copilot-cli)): micro-skills keeps its facts that need no model call (`microskills=envfacts` stops trying the proposer), and the loop guard redirects only at its backstop. Once Copilot is signed in, `config set microskills=on` (or `loopguard=on`) tries again |
| a session start on Pi says the plugin's model calls are paused, and Pi is signed in | the model's provider comes from an extension, which the calls do not load ([Pi](#pi)): list its file in `pi_extensions`, and if the first `pi` on your PATH is a wrapper, set `pi_cli` to the real one. Then `config set microskills=on` (or `loopguard=on`) tries again |
| `te` shows another agent's state | add `--host claude`, `codex`, `copilot` or `pi` |
