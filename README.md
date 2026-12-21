# TokenEconomizer: Experience-Driven Black-Box Cost Control for Coding Agents

<p align="center">
  Aaron J. Li<sup>1</sup>,
  Weijia Xu<sup>2</sup>,
  Chandan Singh<sup>2</sup>,
  Zixiao Chen<sup>3</sup>,
  Jeevana Priya Inala<sup>2</sup>,
  Charlotte Siska<sup>3</sup>,
  <br>
  Acar Tamersoy<sup>3</sup>,
  Bin Yu<sup>1</sup>,
  Ion Stoica<sup>1</sup>,
  Michel Galley<sup>2</sup>,
  Jianfeng Gao<sup>2</sup>
</p>
<p align="center">
  <sup>1</sup>UC Berkeley &nbsp; <sup>2</sup>Microsoft Research &nbsp; <sup>3</sup>Microsoft Security
</p>

<p align="center">
  <a href="https://arxiv.org/abs/2610.22732"><img src="https://img.shields.io/badge/arXiv-2610.22732-b31b1b.svg" alt="arXiv"></a>
  <a href="https://tokeneconomizer.github.io"><img src="https://img.shields.io/badge/project-page-2f6fb0.svg" alt="Project page"></a>
  <a href="https://x.com/aaron_jli/status/2114797313613053952"><img src="https://img.shields.io/badge/X-post-000000.svg?logo=x&logoColor=white" alt="X post"></a>
  <img src="https://img.shields.io/badge/python-3.10%2B-3776ab.svg" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="MIT license">
</p>

<p align="center">
  <a href="https://trendshift.io/repositories/315380"><img src="https://trendshift.io/api/badge/trendshift/repositories/315380/daily?language=Python" alt="#1 Python repository of the day on Trendshift" width="250" height="55"></a>
  <a href="https://trendshift.io/repositories/315380"><img src="https://trendshift.io/api/badge/trendshift/repositories/315380/weekly?language=Python" alt="#10 Python repository of the week on Trendshift" width="250" height="55"></a>
</p>

<p align="center">
  Our measurement on SWE-Bench tasks: <b>18.4–30.9% lower mean cost</b> across five agent–model
  combinations, cheaper in <b>all 30</b> repository × combination cells, and Pass@1 up in
  <b>4 of 5</b>. <a href="#results">Results</a>
</p>

<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/assets/teaser.png">
    <img src="docs/assets/teaser.gif" width="100%" alt="An animation that opens on a title card: TokenEconomizer, experience-driven black-box cost control for coding agents, with its three mechanisms (micro-skills, tool pruning, failure-loop intervention), the agents it works with (Claude Code, Codex, GitHub Copilot CLI, Pi) and the UC Berkeley and Microsoft logos. Then a schematic of six sessions in one repository, each a bar of what it cost: the work itself plus three kinds of waste, namely re-learning the repo, tools never used, and getting stuck in loops. Each of the first three sessions teaches TokenEconomizer one thing, in order: 1 micro-skills remember how the repo works (run tests with python -m pytest), 2 tool pruning skips tools never used here (Read and Edit kept, Notebook and Browser left out), and 3 failure-loop intervention spots loops and steps in (the same error three times meets a nudge to try another way). In the session after each lesson that waste shrinks, so the bars step down below a dashed line marking the cost without TokenEconomizer. It ends on results measured on SWE-Bench tasks: 18.4–30.9% lower mean cost across five agent–model combinations, cheaper than default in 30 of 30 repository × combination cells, and Pass@1 up in 4 of 5; per combination, cost 23.6% lower and Pass@1 +1.3 for Claude Code with Sonnet 5, 30.9% and −1.0 with Opus 4.8, 24.7% and +0.9 for Codex with GPT-5.6 Terra, 26.1% and +1.6 with GPT-5.6 Sol, and 18.4% and +2.6 for Copilot CLI with Sonnet 5.">
  </picture>
</p>

TokenEconomizer makes coding agents cheaper to run in the repositories you work in often,
without changing the agent itself. It learns from the sessions an agent has already run in a
repository, and uses that experience to cut waste in the sessions that follow. It has three
mechanisms:

- **Micro-skills: remember how the repository works.** Sessions keep rediscovering the same
  facts: a build step that must run first, the spelling of a command that works here
  (`python -m pytest` where `pytest` is missing, `npx tsc` where `tsc` is), an environment
  variable a command needs, where generated files live. Micro-skills learns such facts, in any
  language, from two sources: failures that repeat across sessions, and a model that reviews the
  recent sessions every *k* sessions (*k* = 3) and proposes facts. A fact is stated at the start
  of each session once three sessions have confirmed it, and dropped when later sessions
  contradict it.
- **Tool pruning: stop loading tools that go unused.** Every loaded tool's definition is sent with
  every request. A tool that goes unused over *p* prompts spread across at least *m* sessions, or
  over *s* sessions of any length (*p* = 10, *m* = 2, *s* = 5), is left out of the next sessions
  through the agent's own settings. One command brings it back.
- **Failure-loop intervention (the loop guard): step in when a turn is stuck.** When a turn (the
  agent's work on one prompt) keeps hitting the same failures, a judge model checks whether it is
  stuck. If the judge is at least *c* sure (*c* = 0.7), the agent gets a redirect (a short note,
  added to its context, to try another approach), at most *r* times per turn (*r* = 1). If the
  turn is still stuck after that, TokenEconomizer tells you how to stop it; it never stops a turn
  itself.

TokenEconomizer is a plugin for **Claude Code**, **Codex**, the **GitHub Copilot CLI** and **Pi**,
with experimental support for **opencode**, **Cursor Agent**, **Grok Build**, **Hermes Agent**,
the **Antigravity CLI**, **Factory Droid** and **DeepSeek Harness (dsh)**. Each italic
letter above is a setting, shown with its default ([Settings](#settings)), and each mechanism can be turned on or
off. The plugin announces each action in one line, and if any part of it fails, your session
carries on as if it were not installed. Its model calls (the fact proposer, and the judge with the
redirect it writes) run through your own agent, on the same plan or login, and their cost is
included in its reports. What it learns stays on your machine, in `~/.tokeneconomizer`.

**Feedback.** Tell us how it went in [this short form](https://docs.google.com/forms/d/e/1FAIpQLSfeAvjSm4W-rXuTJmCHlrSqeS4Y82dfwkhrAwKZLaa3s-75CQ/viewform), any time,
with or without the plugin. The plugin also asks now and then, and sends nothing unless you
choose Share ([Feedback](#feedback)).

## Results

The paper ran five agent–model combinations on the same 277 SWE-Bench tasks from six repositories.
Each task ran as its own session, and each repository's tasks ran in order, starting with nothing
learned. Costs include every model call TokenEconomizer made. Within each repository and
combination, cost fell by 5–40%. The savings held on Web-Bench (16–21% lower) and on two
security-auditing benchmarks where every task is in a new repository (6–20% lower). The
[project page](https://tokeneconomizer.github.io) has interactive charts, per-repository numbers
and nine annotated runs, and [`experiments/`](experiments/README.md) reruns the SWE-Bench and
Web-Bench experiments.

## How it works

<p align="center"><img src="docs/assets/framework_overview.png" width="100%" alt="TokenEconomizer: the plugin keeps what it knows about a repository and applies micro-skills, tool pruning and failure-loop intervention to your unchanged coding agent; each finished session's log updates all three"></p>

Coding agents are built to finish tasks, not to keep them cheap. Every turn pays again for the
agent's instructions, every loaded tool, and the conversation so far. Developers use the same
agent on the same repository again and again, so much of that cost repeats: the same facts
rediscovered, the same unused tools sent, the same kinds of failing loops. TokenEconomizer leaves
the agent's model, weights and code alone and learns across a repository's sessions instead of
treating each one on its own, so whatever the plugin spends is paid back over the sessions that
follow. Four principles guide the mechanisms:

- **Work through what the agent already reads.** Facts enter the context at session start, and
  tools are removed through the agent's own settings, so nothing depends on the agent learning a
  new tool.
- **Count cost as it is billed.** Most tokens in a session are cached re-reads, so cost is
  computed with cache pricing, and it includes the plugin's own model calls.
- **Protect task success.** Facts form only from repeated evidence, tools are removed only after
  going unused, and the loop guard leaves alone a turn that is still making progress.
- **Keep every action reversible.** A fact that later sessions contradict is dropped, removed
  tools can be given back, and the loop guard only redirects and tells you: stopping a turn is
  your call.

## Quick start

You need one of these agents, signed in any way it supports, and Python 3.10 or newer on
`PATH`. The plugin needs no API key of its own and never handles credentials, so any plan or
login works.

### Install

Run these commands in the folder where you want to keep the clone. Claude Code, Codex, the
Copilot CLI and opencode run the plugin from the clone, so leave it in place. Then start the agent
in one of your repositories.

**Claude Code**

```sh
git clone https://github.com/microsoft/TokenEconomizer.git
claude plugin marketplace add "$PWD/TokenEconomizer"
claude plugin install tokeneconomizer@tokeneconomizer
```

Start `claude`, trust the folder (**Yes, I trust this folder**), and run
`/tokeneconomizer:status`, allowing its script if asked. Once per machine, and again after Claude
Code updates, run `/tokeneconomizer:toolprune refresh-catalog`.

**Codex**

```sh
git clone https://github.com/microsoft/TokenEconomizer.git
codex plugin marketplace add "$PWD/TokenEconomizer"
codex plugin add tokeneconomizer@tokeneconomizer
```

Start `codex`, choose **Trust and continue** for the folder, then at **Hooks need review**
choose **Trust all and continue**. The hooks take effect from your next Codex session, so quit
(`/exit`), start `codex` again, and check with `$tokeneconomizer:status`.

**GitHub Copilot in VS Code**

See [VS Code setup](plugin/README.md#github-copilot-in-vs-code) to install from the editor
with the **Copilot** session target, without GitHub CLI or standalone Copilot CLI.

**Copilot CLI**

```sh
git clone https://github.com/microsoft/TokenEconomizer.git
copilot plugin marketplace add "$PWD/TokenEconomizer"
copilot plugin install tokeneconomizer@tokeneconomizer
```

Start `copilot`, choose **Yes, and remember this folder for future sessions**, and run
`/tokeneconomizer:status`, choosing **Yes** to run its script. Once per machine, and again after
Copilot updates, run `/tokeneconomizer:toolprune refresh-catalog`.

**Pi**

```sh
pi install git:github.com/microsoft/TokenEconomizer
```

Start `pi` and run `/te status`. oh-my-pi (`omp`), a Pi fork, loads the same extension, and its
sessions are kept with Pi's (as reported in #166; not yet run here).

**Factory Droid** (experimental; micro-skills, the loop guard and session cost, not tool pruning)

```sh
git clone https://github.com/microsoft/TokenEconomizer.git
cd TokenEconomizer
python scripts/build_plugin.py --droid
droid plugin marketplace add "$PWD/dist/tokeneconomizer-droid"
droid plugin install tokeneconomizer@tokeneconomizer-droid --scope user
```

Start a new Droid session (its hooks are snapshotted at startup) and run
`/tokeneconomizer-status`. Droid keeps each session's token usage in a settings file beside its
log, so folded sessions are priced like any other host's. Its TUI has no persistent per-tool
setting, so tool pruning stays off; and because `droid exec` writes a session log of its own,
micro-skills' paid proposer and the loop guard's judge stay off until `droid_sidecall` is on
(when on, they may use only Droid's read-only `Read` tool).
See **[`docs/DROID.md`](docs/DROID.md)** for what works and how to import earlier sessions.

**DeepSeek Harness (dsh)** (experimental; micro-skills, the loop guard and session cost, not tool pruning)

```sh
git clone https://github.com/microsoft/TokenEconomizer.git
cd TokenEconomizer
dsh plugin --profile headless add "link:$PWD/plugin/dsh"
```

Run the last line once for each dsh profile you use (it installs with pnpm), then restart dsh.
Facts are added as a section of dsh's system prompt, and a redirect is appended to the tool
result the model reads next. dsh keeps no session log the plugin can read, so the plugin writes
its own record of each session to `~/.tokeneconomizer/dsh-sessions/`; earlier dsh sessions cannot
be imported. Micro-skills' paid proposer and the loop guard's judge run `dsh --profile headless`
with every tool off, and stay off unless `TE_DSH_SIDECALL=1` is set.
See [its section](plugin/README.md#deepseek-harness-dsh) for what was verified.

**Cursor Agent** (experimental)

```sh
python scripts/build_plugin.py --out ~/.cursor/plugins/local/
```

Reload Cursor, confirm `tokeneconomizer` appears in Customize, then send a prompt in a repository.
Check its state from a terminal with `~/.tokeneconomizer/bin/te --host cursor status`. Cursor's
published hooks provide session, prompt, tool-result and completion events. Its transcript format
and per-session token usage are not a supported public interface, so the adapter records needed
hook events locally and reports session cost as unavailable. Cursor support is macOS and Linux
only: on Windows, Cursor runs hook commands through PowerShell, and this plugin's launcher is a
POSIX shell script.

**Grok Build** (experimental)

```sh
git clone https://github.com/microsoft/TokenEconomizer.git
grok plugin marketplace add "$PWD/TokenEconomizer"
grok plugin install tokeneconomizer --trust
```

Grok runs Claude Code plugins, so this is the Claude Code plugin: grok loads `plugin/hooks/hooks.json`
and TokenEconomizer recognises the grok session in the hook payload. (If you already installed it
for Claude Code, grok reads `~/.claude/plugins` and runs it in your sessions; this version reads
those as grok sessions.) Micro-skills and the loop guard only; tool pruning is not available.
Confirm `tokeneconomizer` is enabled in `grok plugin list`, start `grok`, and check with
`~/.tokeneconomizer/bin/te --host grok status`.
The learned facts arrive with the session's first tool call, not at its start
([its limits](plugin/README.md#grok-build)).

**Antigravity CLI** (`agy`; experimental; micro-skills' LLM-free facts only)

```sh
python scripts/build_plugin.py --out dist/marketplace
agy plugin install dist/marketplace/tokeneconomizer
```

Start `agy` and send a prompt in a repository, then check with
`~/.tokeneconomizer/bin/te --host antigravity status` (on Windows, `<plugin>\scripts\te.cmd --host antigravity status`, run in the repository; `<plugin>` is the folder above `scripts\te_bootstrap.py` in `%USERPROFILE%\.tokeneconomizer\bin\te.json`, which the first session writes). `agy` has no plugin commands, so the
plugin's commands run from a terminal. The plugin makes no model call through `agy`, which has no
option that runs a prompt with every tool off, so the paid proposer and the loop guard are off
and tool pruning is not available. Works across Windows, macOS, and Linux with native Windows batch launchers (`scripts\te-hook.cmd`, `scripts\te.cmd`). Tested on `agy` 1.5.1 and 1.5.2 on Windows 11, macOS, and Linux.
See [its limits](plugin/README.md#antigravity-cli).

**opencode** (experimental)

```sh
git clone https://github.com/microsoft/TokenEconomizer.git
mkdir -p ~/.config/opencode/plugins
ln -s "$PWD/TokenEconomizer/plugin/opencode/tokeneconomizer.ts" ~/.config/opencode/plugins/
```

The one file serves both generations: opencode 1.x reads its `server` entry, 2.x its `setup`.
Start `opencode` and send a prompt, then check in the repository with
`~/.tokeneconomizer/bin/te --host opencode status`, or in an opencode 2.x session with
`/tokeneconomizer/status` (the plugin also registers `/tokeneconomizer/microskills`,
`/tokeneconomizer/config` and `/tokeneconomizer/repos`). On 1.x the plugin's commands run from a
terminal.

**Hermes Agent** (experimental; micro-skills and the loop guard, on the classic CLI, the terminal
UI, the Desktop app, one-shot runs, gateway sessions and `cron`)

```sh
git clone https://github.com/microsoft/TokenEconomizer.git
ln -s "$PWD/TokenEconomizer/plugin/hermes" ~/.hermes/plugins/tokeneconomizer
hermes plugins enable tokeneconomizer
hermes gateway restart
```

Link it rather than running `hermes plugins install`, which leaves the launchers behind when given
this directory and refuses the whole repository at its security scan. Send a prompt, then check in the repository with `~/.tokeneconomizer/bin/te --host hermes status`.

For an experimental native backend (Hermes only), build `te-hook`, `te` and `te-repomap-gen`
from a trusted checkout of [the external Rust port](https://github.com/bric3/TokenEconomizer-native)
(tested at `3cdd184` with `cargo build --locked --release --bin te-hook --bin te --bin te-repomap-gen`).
Set `TE_HERMES_NATIVE_DIR` in the gateway environment to the absolute path of `target/release`,
not a project-controlled directory, then restart the gateway and check `/te status`. Both hooks
and `/te` use the port. It tracks an older core: settings and history start separately under
`hermes-native/` in the state home, and newer features may be missing. A broken installation
leaves hooks inactive rather than replaying events. Unset the variable and restart to return
to Python and its original state.

If the install worked, the status command prints a short status block. `refresh-catalog`
records every tool a session loads (without a model call), so that tool pruning can consider all
of them. Keep the marketplace path absolute, as above: the Copilot CLI reads a relative path such
as `./TokenEconomizer` as the name of a GitHub repository.

To update:

| Agent | Update |
|---|---|
| Claude Code, Copilot CLI, opencode | `git pull` in the clone |
| Factory Droid | `git pull` in the clone, then the `build_plugin.py --droid` and install lines again |
| DeepSeek Harness (dsh) | `git pull` in the clone, then restart dsh (the plugin is linked) |
| Hermes Agent | `git pull` in the clone, then `hermes gateway restart` |
| Antigravity CLI | build the bundle again and `agy plugin install` it |
| Codex | `git pull` in the clone, then the `codex plugin add` line again |
| Pi | `pi update --extensions` |

**[`plugin/README.md`](plugin/README.md)** walks through each agent in more detail, including
uninstalling, using Copilot with your own model key, and troubleshooting.

### Supported versions

| Agent | Supported | Older versions |
|---|---|---|
| Claude Code | 2.1.300 to 2.1.329 | not supported |
| Codex | 0.153.1 to 0.171.0 | not supported |
| Copilot CLI | 1.0.83 to 1.0.114 | not supported |
| Pi | 1.2.0 to 1.5.2 | 0.99.x: load the extension by path (below) |
| Cursor Agent (experimental) | 3.24.9 and cursor-agent 2026.11.05, macOS and Linux (below) | not tested |
| Grok Build (experimental) | 1.0.70 | not tested |
| opencode (experimental) | 1.19.5 and 2.2.0 | not tested |
| Hermes Agent (experimental) | 0.22.5; the terminal UI on 1.0.2 | not tested |
| Antigravity CLI (experimental) | agy 1.5.1 and 1.5.2, Windows 11, macOS and Linux | not tested |
| Factory Droid (experimental) | 0.233.0, macOS (below) | not tested |
| DeepSeek Harness (experimental) | dsh 0.2.2-rc.5 and 0.3.0-rc.2, Windows and macOS (below) | not tested |

The commands above were tested on the oldest and newest version in each range; newer versions
have not been tested yet.

- **Codex before 0.141.0** does not run plugin hooks at all.
- **Pi 0.99.x**: instead of `pi install`, clone the repository and start each session with
  `pi --extension /path/to/TokenEconomizer/plugin/pi/tokeneconomizer.ts`, using your clone's
  full path; `git pull` in the clone updates it.
- **opencode** support is experimental: it was tested on 1.19.5 and 2.2.0 only, and not in the
  2.x terminal UI.
- **Cursor Agent** support is experimental. Cursor 3.24.9 loaded the local plugin. On
  `cursor-agent` 2026.11.05, `cursor-agent --trust -p` delivered `sessionStart`, `postToolUse`,
  `afterShellExecution` and `sessionEnd`, but not `beforeSubmitPrompt` or `stop`; context returned
  from `sessionStart` and `postToolUse` reached the model. Prompts are then counted from Cursor's
  own transcript and a run that ends as completed closes its turn. Session usage stays unavailable,
  and the interactive TUI has not been tested.
- **Grok Build** support is experimental: it was verified on 1.0.70 only, against its documented
  hook contract and live hook payloads. Learned facts reach the model with the session's first tool
  call, and tool pruning is not available. See [its limits](plugin/README.md#grok-build).
- **Antigravity CLI** support is experimental: it was tested against agy 1.5.1 and 1.5.2 on Windows 11,
  macOS, and Linux. It was written against agy's hook contract and transcript format, which are not a
  public interface, and only micro-skills' LLM-free facts are supported: the plugin makes no model call
  through `agy`. See [its limits](plugin/README.md#antigravity-cli).
- **Hermes Agent** support is experimental: it was tested on 0.22.5 only, with a scripted local
  model and one free real model, on the classic CLI and one-shot runs only; the terminal UI on
  1.0.2, with a scripted model. Micro-skills and a redirect reaching a real model are verified
  there; the still-stuck notice reaching a person is not. Desktop on 1.0.3 was run against the real
  gateway with a scripted model, not in the app itself; gateway and `cron` sessions have offline
  coverage only. ACP and subagents are ignored, and tool pruning is not available. See
  [its limits](plugin/README.md#hermes-agent).
- **Factory Droid** support is experimental: it was tested on 0.233.0 only, on macOS. Droid
  documents the hook contract this adapter uses, and the plugin's own hook output is covered by
  tests; a learned fact reaching a live Droid model was verified on 2026-11-05 (a new session
  received the 793-character block as `hookSpecificOutput.additionalContext` and the model
  repeated it). Droid's TUI has no persistent per-tool setting (Factory issue #65), so tool
  pruning is not available; its session logs are read for micro-skills and the loop guard, and
  priced from the usage Droid writes beside each log. See [its notes](docs/DROID.md).
- **DeepSeek Harness (dsh)** support is experimental: it was tested on 0.2.2-rc.5 (macOS and
  Windows, in headless runs and in the web UI) and 0.3.0-rc.2 (Windows, headless), with a live model. A
  learned fact reaching the model (which then ran the command it names), folding, session cost
  with subagents, resumed sessions, the loop guard redirecting a live turn and the side call were
  observed there. Tool pruning is not available. See [its notes](plugin/README.md#deepseek-harness-dsh).

### Everyday commands

Work as usual; the plugin needs nothing from you. To see or change what it does, use its
commands. They have the same names on every agent; only the way you type them differs:

| Agent | Type a command as |
|---|---|
| Claude Code, Copilot CLI | `/tokeneconomizer:<command>` |
| Codex | `$tokeneconomizer:<command>` |
| Pi | `/te <command>` |
| opencode | 2.x: `/tokeneconomizer/<command>` (`status`, `microskills`, `config`, `repos`); 1.x: from a terminal, `~/.tokeneconomizer/bin/te --host opencode <command>` |
| Cursor Agent | from a terminal: `~/.tokeneconomizer/bin/te --host cursor <command>` |
| Grok Build | from a terminal: `~/.tokeneconomizer/bin/te --host grok <command>` |
| Hermes Agent | from a terminal: `~/.tokeneconomizer/bin/te --host hermes <command>` |
| Antigravity CLI | from a terminal: `~/.tokeneconomizer/bin/te --host antigravity <command>` (on Windows: `<plugin>\scripts\te.cmd --host antigravity <command>`, in the repository) |
| Factory Droid | `/tokeneconomizer-<command>` (e.g. `/tokeneconomizer-status`) |
| DeepSeek Harness | from a terminal: `~/.tokeneconomizer/bin/te --host dsh <command>` |
| a terminal, in the repository | `~/.tokeneconomizer/bin/te <command>` |

| Command | What it does |
|---|---|
| `status` | what it learned and did here, and what your sessions cost |
| `microskills` | the facts it injects, and those still forming |
| `toolprune` | the tools it left out, and the evidence (not on Pi, opencode, Hermes Agent, the Antigravity CLI, Factory Droid or DeepSeek Harness) |
| `toolprune restore` | give them back; they will not be removed again |
| `config` | every setting in effect |
| `config set microskills=on` | turn a mechanism on (or `=off`) in this repository; add `--global` for every repository |
| `feedback` | three quick questions for the authors; sent, with a counts-only summary of what the plugin did here, only if you choose Share ([Feedback](#feedback)) |

Inside an agent, a command costs one model turn; from a terminal it is free. The other commands
(`repos`, `doctor`, `config unset`, ...) and each agent's permission prompts are listed under
[Commands](plugin/README.md#commands).

### Feedback

Now and then the plugin asks you three questions for its authors: whether to share a summary of
what it did in this repository, whether it is genuinely useful, and anything you would like to
tell them. **Nothing is sent unless you choose Share**; then the summary and your answers go to
a Google Form the project keeps. The summary is counts only (sessions, prompts, tokens per
session, the plugin's own overhead, facts injected and forgotten, tools left out and given back,
turns redirected) with the agent, model, operating system and settings in effect, and the build
files at the repository's top level by ecosystem (`stack=python,node`). It holds no repository
name, path, command, fact text, tool name or session id, and the question shows it in full
before you answer.

It asks once you have had time to form a view: 10 sessions in all, in any repositories and
agents, 3 of them with something you could have seen (facts injected, tools left out, a turn
redirected), the first a week ago or more; and only in a repository with 3 sessions or more.
After that, at most once a month, three times at most, never again once you have answered, never
in a headless run, and not after a turn that ended on a question to you or with work still
running in the background. How it asks depends on the agent:

| Agent | How |
|---|---|
| Claude Code, Copilot CLI, Grok Build | At the end of a turn, the turn goes on so that the model asks with its own question tool (`AskUserQuestion`, `ask_user`, `ask_user_question`); the agent shows you the request to the model too. Choosing Share has the model run `te feedback --send`, which the agent asks you to approve. Not in Copilot's Autopilot, nor on Windows for the Copilot CLI and Grok Build |
| Codex | The same, with the questions in a message you answer in your next prompt; Codex asks you to approve the command, which needs the network. Not on Windows |
| Pi | At the end of a turn, in Pi's own dialogs; the model is not involved |
| opencode 1.x, and where the above do not apply | A line at a session start points to the `feedback` command |
| opencode 2.x, Cursor, Hermes Agent, Antigravity CLI, Factory Droid | It does not ask: nothing a hook shows reaches you there without the model |

You can also fill in [the form](https://docs.google.com/forms/d/e/1FAIpQLSfeAvjSm4W-rXuTJmCHlrSqeS4Y82dfwkhrAwKZLaa3s-75CQ/viewform) yourself, any time, with or without
the plugin. `feedback` asks the same three questions whenever you like (in a terminal,
`te feedback` asks them there). `te feedback --useful yes` without `--send` prints a link to the form with
everything filled in, to read and submit yourself. `config set feedback=off --global` stops the
asks; `status` also mentions the command, unless `feedback` is off.

## Settings

Tool pruning and the loop guard are on by default; with these defaults, the plugin calls a model
only when a turn shows signs of looping: the judge, and the redirect it writes if it finds the
turn stuck. Micro-skills is off by default, because its proposer adds model calls and how much it
saves depends on the repository and the work you do there. What each of these calls reads, how
often it runs and which model it uses are listed under
[Model calls](plugin/README.md#model-calls-and-api-keys). On macOS 27, `local_model=fm` runs the
judge on Apple's on-device model instead ([On-device side calls](plugin/README.md#on-device-side-calls-macos));
it is off by default. Each mechanism has its own switch
(`microskills`, `toolprune`, `loopguard`) that takes `on` or `off`, and the italic letters above
are these settings:

| | Setting | Default | What it sets |
|---|---|---|---|
| *k* | `microskills_propose_every` | 3 | sessions between runs of micro-skills' fact proposer |
| | `microskills_repo_scope` | off | on Claude Code, learn command-derived facts in the repository where the tool ran |
| *p* | `toolprune_evidence` | 10 | prompts a tool must go unused before it is left out |
| *m* | `toolprune_min_sessions` | 2 | sessions those prompts must span |
| *s* | `toolprune_sessions` | 5 | or this many sessions, of any length |
| *q* | `toolprune_quiet_minutes` | 60 | minutes your sessions here must be idle before a deny list is written |
| *e* | `loopguard.envelope_min_samples` | 5 | turns here that ended well (no failing check after the last edit) before the loop guard acts |
| *c* | `loopguard.judge_confidence` | 0.7 | how sure the judge must be that a turn is stuck |
| *r* | `loopguard_nudges` | 1 | redirects per turn before the guard only tells you |
| *b* | `loopguard.backstop_mult` | 2.5 | how many times its usual length a churning turn may run before it is redirected without the judge |
| | `droid_sidecall` | off | on Droid, allow the plugin's own model calls, which run `droid exec` |

Change them with `config set`, shown here in Claude Code's form (other agents type it as in
[Everyday commands](#everyday-commands)):

```text
/tokeneconomizer:config set microskills=on                 # turn micro-skills on
/tokeneconomizer:config set microskills_propose_every=5    # k = 5: propose facts less often
/tokeneconomizer:config set toolprune_evidence=20          # p = 20: wait for twenty unused prompts
/tokeneconomizer:config set loopguard_nudges=2             # r = 2: redirect twice before telling you
```

With `microskills_repo_scope=on`, Claude Code learns from the working directory recorded for
each tool call. When it is missing, the launch directory is the starting point. A leading literal
`cd … &&` can also identify another checkout. During session folding and history import, other
repositories receive command-derived facts if `envfacts` is enabled there and their checkouts
are still on disk. Those facts are injected only in sessions started in that repository, and a
call in a folder outside the launch checkout that is not itself a checkout teaches nothing. The
session's cost and its tool-pruning evidence stay with the repository it started in.

On Droid, the plugin's own calls run `droid exec`, which writes a session log of its own, so
they stay off until `config set droid_sidecall=on` (`TE_DROID_SIDECALL=1` does the same from a
terminal). When on, they run with `--only-tools Read`, so `Read` is the only tool they may use.
With them off, `microskills=envfacts` still learns and the loop guard keeps its rule-based
backstop; only the paid fact proposer and the judge wait.

On DeepSeek Harness the same calls run `dsh --profile headless` with every tool off, and stay
off unless `TE_DSH_SIDECALL=1` is set; `dsh_paid_model` (`provider/model`) picks their model.

Tool pruning counts prompts so that long sessions weigh more, and requires *m* sessions so that a
single session never decides alone. It writes the deny list only once your sessions in the
repository have been idle for *q* minutes (or, at the latest, a day after the list formed): a
conversation resumed after its tools change must write its whole history to the prompt cache again
instead of reading it, and after an idle hour that cache has expired anyway.

On Claude Code, Droid and Pi (omp too), the plugin can also learn from a repository's earlier
sessions, read from the agent's own logs oldest first and without any model call. This is off by
default, and a repository's history is read only before the plugin has learned from any session
there, so turn it on right after installing: with `config set history_import=on --global`, the
first session in each repository reads that repository's earlier sessions in the background (see
[Earlier sessions](plugin/README.md#earlier-sessions)). A deny list that rests on those earlier
sessions waits for `toolprune apply`, even under `auto`.

Besides `on` and `off`, two modes are useful: `toolprune=propose` only proposes the deny list, and
nothing changes until you run `toolprune apply`; `microskills=envfacts` learns facts only from
repeated failures, with no model calls.

To change a single session, set an environment variable when you start the agent:
`TE_DISABLE=1 claude` turns the whole plugin off, and `TE_LOOPGUARD=off codex` turns off one
mechanism (likewise `TE_MICROSKILLS` and `TE_TOOLPRUNE`). Every setting and its default are
listed under [Settings](plugin/README.md#settings); each one's environment variable is `TE_` plus
its name in capitals.

## What it does on each agent

Micro-skills and the loop guard work the same way on every agent. Each agent learns on its own:
facts, tool evidence and the loop guard's sense of a usual turn are kept per agent and
repository, while settings are shared. Tool pruning acts through each agent's own settings, so
what it can leave out differs:

| Agent | Tool pruning leaves out | Written to |
|---|---|---|
| Claude Code | single tools | `.claude/settings.local.json` |
| Codex | capability packages | `.codex/config.toml` |
| Copilot CLI | whole MCP servers | `.github/copilot/settings.local.json` |
| Pi | nothing (Pi loads only four tools) | — |
| Cursor Agent | nothing yet | — |
| Grok Build | nothing yet | — |
| opencode | nothing yet | — |
| Hermes Agent | nothing yet | — |
| Antigravity CLI | nothing yet | — |
| Factory Droid | nothing (no persistent per-tool setting in the TUI) | — |
| DeepSeek Harness | nothing yet | — |

Tool pruning adds only its own entries and never touches deny rules you wrote; a settings file it
creates is kept out of git (`.git/info/exclude`). On Claude Code 2.1.306, the session-start line
that says what it left out showed only in the detailed transcript (**Ctrl+O**); 2.1.337 shows it
in the conversation. Either way, `/tokeneconomizer:toolprune` lists it. `toolprune restore` removes the plugin's entries and nothing else,
and tools you give back are not removed again. If the plugin cannot edit a file safely (a
`.codex/config.toml` your repository commits, a settings file that is not valid JSON, a symlink
that leads out of the repository), the list stays a proposal and the session start says why;
`toolprune apply` tries again. **[`docs/PLUGIN.md`](docs/PLUGIN.md)** records how each agent's
hooks and settings were verified to behave, and **[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)**
how the package fits together.

### When a turn gets stuck

The loop guard first learns how long a turn in this repository usually runs: it waits until *e*
turns here have ended well, on their own and with no failing check after the last edit. After
that, a turn that shows signs of looping (the same failures repeating, or errors piling up) goes
to the judge. One case is redirected without the judge: a turn that runs past *b* times the usual
length while churning the same edits through the same failures. If a turn is still stuck after its
redirects, you see one line that ends with how to stop it:

> TokenEconomizer: this turn still looks stuck after a redirect (judge-stuck@0.82, 46 tool
> calls). Press Esc to interrupt it.

Where that line appears, and how to stop the turn, in the terminal UI (dsh: its web UI) and in a
headless run (`claude -p`, `codex exec`, `copilot -p`, `pi -p`, `opencode run`, `hermes -z`,
`dsh --profile headless`):

| Agent | Interactive: where it shows | How to stop | Headless: where it shows | How to stop |
|---|---|---|---|---|
| Claude Code | in Claude's reply | Esc | in the final reply | Ctrl+C |
| Codex | in the conversation | Esc, then `/stop` | not shown | Ctrl+C |
| Copilot CLI | in the conversation | Esc twice | on stdout | Ctrl+C |
| Pi | as a notification | Esc | on stderr | Ctrl+C |
| opencode | as a notification | Esc | on stderr | Ctrl+C |
| Hermes Agent | in the model's reply | Ctrl+C | in the final reply | Ctrl+C |
| Factory Droid | in the model's reply | Interrupt the agent | in the final reply | Ctrl+C |
| DeepSeek Harness | in the model's reply | the stop button | on stderr | Ctrl+C |

- **Claude Code** 2.1.306 showed a plugin's own lines only in its detailed transcript (Ctrl+O),
  so the plugin asks Claude to repeat this one in its reply; the model may word it differently or
  leave it out. (2.1.337 shows a session start's lines in the conversation; a tool call's, as
  here, were not re-checked.)
- **Codex**: Esc interrupts the turn, but a command it started keeps running until `/stop`.
  `codex exec` prints no hook messages.
- **Pi**: Ctrl+C ends a headless run, but a command it started runs on until it finishes.
- **opencode** 2.x prints the line to the opencode server's error output, not in its terminal UI.
- **Hermes Agent**: the plugin asks the model to repeat the line, since no hook was found to reach
  the person's view; a model may word it differently or leave it out.
- **DeepSeek Harness** shows a plugin's messages nowhere in its web UI, so the plugin asks the model
  to repeat the line; in live runs DeepSeek V4.1 Flash read the request as text injected into a
  tool result and left it out. The stop button (in place of Send while a turn runs) ends the turn
  and aborts the command it is running. `dsh --profile headless` prints the line on stderr, and
  Ctrl+C ends the run with exit code 130.

In a headless run nobody may be watching, so a flagged turn runs until it ends or reaches the
agent's own limits; afterwards, `te status` counts the redirects and "still stuck" notices.

## Repository

| | |
|---|---|
| [`tokeneconomizer/microskills`](tokeneconomizer/microskills/) | Micro-skill synthesis and injection: facts learned from finished sessions |
| [`tokeneconomizer/toolprune`](tokeneconomizer/toolprune/) | Tool pruning: unused tools and Codex capability packages |
| [`tokeneconomizer/loopguard`](tokeneconomizer/loopguard/) | Failure-loop intervention: the per-call guard and its per-repository envelope |
| [`tokeneconomizer/trace`](tokeneconomizer/trace/) | Each agent's session log, read into one shape |
| [`tokeneconomizer/plugin`](tokeneconomizer/plugin/) | The runtime the hooks and the `te` command run |
| [`plugin`](plugin/) | The installable plugin: manifests, hook files, launchers, slash commands, the Pi extension, the opencode, Hermes and dsh plugins, the Droid bundle (`.factory-plugin/`) |
| [`experiments`](experiments/) | The harness, launchers and task sets behind the paper's results |
| [`docs`](docs/) | `PLUGIN.md` (design, verified agent behavior), `ARCHITECTURE.md` (how the package fits together) and `DROID.md` (the Factory Droid adapter) |
| [`tests`](tests/) | Offline tests for the package and the plugin |

The package is standard-library only and needs Python 3.10 or later. Run the tests with `python -m pytest tests` (add
`experiments/tests` for the benchmark side), and build a self-contained plugin bundle with
`python3 scripts/build_plugin.py --out dist/marketplace`.

## Reproducing the experiments

The code behind the paper's results -- a harness that runs Claude Code, Codex and the Copilot CLI
on SWE-Bench and Web-Bench, the launchers, and the evaluated task sets -- is in
**[`experiments/`](experiments/README.md)**, whose README gives the setup and one command per
result. It is not part of the installed plugin; the two share only `tokeneconomizer/`.

## Citation

```bibtex
@misc{li2026tokeneconomizer,
  title         = {{TokenEconomizer}: Experience-Driven Black-Box Cost Control for Coding Agents},
  author        = {Li, Aaron J. and Xu, Weijia and Singh, Chandan and Chen, Zixiao and
                   Inala, Jeevana Priya and Siska, Charlotte and Tamersoy, Acar and Yu, Bin and
                   Stoica, Ion and Galley, Michel and Gao, Jianfeng},
  year          = {2026},
  eprint        = {2610.22732},
  archivePrefix = {arXiv},
  primaryClass  = {cs.CL},
  url           = {https://arxiv.org/abs/2610.22732}
}
```

## License

[`MIT LICENSE`](LICENSE).
