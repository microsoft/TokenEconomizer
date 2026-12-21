# The plugin: design and verified agent behaviour

How the plugin runs the three mechanisms inside your own Claude Code, Codex, Copilot CLI, Pi,
opencode, Cursor, Grok Build, Hermes Agent, Antigravity CLI, Factory Droid and DeepSeek Harness (dsh) sessions, through the hooks (on Pi, the extension events; on dsh, its event bus) each agent
exposes: what it does at each hook, what differs from the experiments and why, the agent
behaviour each choice rests on, where its state lives, and its known limitations. The code is `tokeneconomizer/plugin/` (what
the hooks run) and `plugin/` (the packaging for each agent). To install and use it, see
[`plugin/README.md`](../plugin/README.md).

---

## 1. What it does, hook by hook

| Hook | What the plugin does | Mechanism it drives |
|---|---|---|
| `SessionStart` | Injects the repository's micro-skills (a cached render) as `additionalContext`, at a new start, and on a Copilot resume the text that session started with (§3); announces changed facts, tools the deny list newly left out, or, under `toolprune=propose` (or when `auto` could not write the file), a proposal still waiting, each in one `systemMessage` line, and now and then a line pointing to `te feedback` (§4); folds any earlier session whose end was never seen; on Claude Code with `history_import` on, the first time in a repository with nothing folded, starts a detached `te history import` of its sessions from before the plugin, and says once when that is done | microskills |
| `UserPromptSubmit` | Opens a prompt-turn for the loop guard | loopguard |
| `PostToolUse` | Folds the call into the turn's guard; delivers a redirect as `additionalContext`, then, if the turn is still stuck, a one-line notice to the person (on Claude Code, also as context asking the model to repeat it); never stops the turn | loopguard |
| `PostToolUseFailure` | The same, for a call that failed (Claude Code and Copilot report a failed call only here); the answer names this event, as Claude Code requires | loopguard |
| `Stop` | Closes the turn; a turn that *ended green* feeds the per-repository envelope; when a feedback ask is due (§4), continues a turn that ended normally once, for the model to ask (Claude Code, Codex, Copilot CLI, Grok Build), or hands Pi's extension the questions for its own dialogs | loopguard |
| `SessionEnd` | Hands the session to a detached `te fold` and returns at once | microskills, toolprune, ledger |

`te fold` runs the **same classes the experiments ran** over the finished session's log:
`PrefixStage` (with micro-skills on, the free envfacts layer under the proposer) and
`ToolingStage` (evidence pruning). The loop guard (`loopguard.TurnGuard`) is the benchmark
harness's `NudgeGuard` control flow — `SpiralState.update`, `assess_abort`, `is_stuck`,
`nudge_text`, the cumulative backstop — one tool call at a time. None of the thresholds were
re-tuned. Three things it adds:

* It counts **edits made through the shell**: `sed -i`, `perl -pi`, a redirect or `tee` into a
  source file, an inline Python script that writes a file back, `patch`/`git apply`, Codex's
  `apply_patch <<'PATCH'`. The loop
  state counts only edit tools, and agents that edit through Bash then looked as if they had
  edited nothing.
* **The redirect always comes before the still-stuck notice.** The benchmark ladder checks a
  hard backstop (a multiple of the learned envelope: 2.5 × at the default level, 1.8 × at
  `aggressive`) before anything else. With the large envelopes of the benchmark streams, the
  backstop lay well past the stuck rule's own floor (20 calls at the default level, 14 at
  `aggressive`), and the redirect came first. An interactive repository learns a small envelope.
  Its backstop then falls inside that floor, so the first call that counts as stuck has also
  tripped the backstop, and the turn would get the notice without ever being redirected. Now an
  unspent redirect goes first, and the notice needs a second stuck segment after it.
* The **stuck judge and nudge writer run in a detached `te judge` job**, not in
  the hook. The hook starts the job and returns; a later PostToolUse picks up the verdict, with
  the redirect already written. Each job's spend is charged to the ledger when it is spent.

**Missing Copilot logs.** A recently ended Copilot session whose `events.jsonl` is missing
stays pending. The next session start in the same repository or
`te --host copilot fold --session <id>` can retry it. If the log is still missing on an attempt
at least ten minutes after the session ended, the fold records it as unreadable.

**Earlier sessions** (`plugin/history.py`). Claude Code keeps every session's log, and so do
Droid, Pi and its fork omp (whose sessions are Pi's: it loads the same extension, per #166), so the
sessions a repository ran before the plugin was installed can be folded too: `te history
import`, which the first session start in a repository runs by itself when `history_import` is
on (it is off by default). Which
logs are the repository's is decided as for a live session, by `repo_identity` of the directory
each log records; where that directory is gone, by an exact match of the log's folder with the
one Claude Code derives from the repository's root (Pi does not move a log with its directory,
so there it is left out). A log written in the last ten minutes, one
already folded or recorded by the plugin's hooks, one with no prompt, one over 256 MB, one older
than `history_days`, and a one-prompt SDK run (`claude -p`; Pi's log does not tell one) are left
out, and the newest
`history_max_sessions` are folded, oldest first. Folding treats each session as the newest so
far, so the import keeps time order: it runs only into a store with nothing folded yet (otherwise
`history.json` records the skip, and `te history import` refuses with the reason); it holds the
repository's fold lock for its whole run, and while it runs or waits to resume, a session that
ends stays unfolded and is folded after it; a run stopped by its 30-minute budget resumes the
plan it saved, in order, and one whose heartbeat went stale is restarted by the next session
start. A session whose fold fails, or that the import's process died on twice, is left out. An
imported session is folded only to learn from: against the tools its own log shows
(never today's catalog), with no model call, no deny rule held, written or given back, and a
ledger record marked `imported` that `te status` and `te repos` count apart. Its turns are
replayed through the loop guard with no envelope and no judge, and those that ended green seed
the envelope. Under `toolprune=auto`, a later fold holds a deny list by itself only where the
plugin's own sessions alone are enough evidence (`untool.json` counts them apart); the rest waits
for `toolprune apply`, and the next session start says so.

Every hook fails open: any error becomes an empty output (no change) and a traceback in
`~/.tokeneconomizer/errors.log`. The hooks are stdlib only, and none waits on a model call.

One session's hooks run one at a time (`plugin/hookqueue.py`): an agent that calls tools in
parallel starts their hooks together, and each one rewrites the session document. A hook that gets
no lock within a few seconds saves its event to the session's queue and answers nothing, and
whoever holds the lock applies the queue. `SessionStart`, and `UserPromptSubmit` under
`repomap=on`, answer with context, so they are not queued: they wait, and then run without the
lock. A decision the guard reaches on a queued call has no answer to go in, so it waits on the turn
and the turn's next call acts on it, a call late. A turn that ends first drops it (an `undelivered`
event): no nudge is counted, and there is no one left to redirect.

## 2. What changes relative to the experimental setting

| | Experiments | Plugin | Why |
|---|---|---|---|
| Unit of work | one benchmark task | a **session** for micro-skills and tool pruning; a **prompt-turn** for the loop guard | In interactive use a person already splits work into short turns. A whole session folded as one trajectory would look stuck merely by being long |
| Learning signal | the official grader's `resolved` | the envelope learns from turns that **ended green**: the agent stopped on its own, was not stopped by the guard, and no verification after its last edit failed | There is no grader. Micro-skills and evidence pruning never needed one |
| Injection channel | a prefix on the task prompt | `SessionStart` `additionalContext` | Verified to reach the model (§3) |
| Tool removal | `--disallowed-tools` / Codex config at launch | a **deny list**, applied by default once the evidence forms it and the repository's sessions have been idle longer than a prompt cache lives (§3), and announced at the next session start (`toolprune=propose` waits for approval instead), written to the repository's own settings file — tools in `.claude/settings.local.json`, Codex capability packages in `.codex/config.toml`, Copilot MCP servers in `.github/copilot/settings.local.json` — effective from the **next** session | The plugin launches nothing. A session keeps the tools it started with, but a conversation resumed after a change sends the new ones, re-writing its cached prefix, hence the idle wait. Each agent's file can express a different unit (§3) |
| Pruning candidates | `toolprune.tools.INAPPLICABLE_TOOLS` — orchestration, Q&A, plan mode, web — "inapplicable by construction" for a sealed headless task | nothing is inapplicable by construction; only **evidence** (never used, and unused over `toolprune_evidence` prompts (10) across at least `toolprune_min_sessions` sessions (2), or over `toolprune_sessions` sessions (5)) proposes a tool, and a person's tools — AskUserQuestion, plan mode, sub-agents, the web — are protected | A person asks questions, plans and browses in a real session. A deny rule the plugin wrote for a tool that has since become protected is given back at the next fold |
| Network | every arm, baseline included, carries an answer-key guard — a `PreToolUse` hook and an `/etc/hosts` block refuse the benchmarks' upstream sources — and drops the web tools | **no guard**: no `PreToolUse` hook (on Pi, no `tool_call` handler), no blocked command or host; the web tools stay | A benchmark's answer is a fetch away. A real session has no answer key, and the web is part of the work |
| Who decides a turn is stuck | in the guard's arms, the trace judge, woken by the rule gate or by a turn past the envelope (the agents ran under a turn cap); without a judge, the strict rule | **always the judge** when the guard is on, woken only by a sign of trouble (a repeated failure, or dense errors) after `min_turns` calls, and never before the repository has an envelope; a `productive` or ambiguous verdict spares the turn (at the `aggressive` preset an ambiguous one past the envelope gets the redirect). The hard backstop (far past the envelope AND the strict stall rule) still acts without it. While the agent's model calls are paused, the judge gives no verdict and only the backstop acts | The rule alone redirected turns that had found their cause and were working around it (§5); interactive turns outrun a small envelope all the time, so the envelope alone wakes nothing |
| Redirect | kill the agent, resume it with a continuation prompt | a mid-turn reminder attached to the tool result | Different intervention, so its effect is not inherited from the experiments |
| Still stuck after the redirect | terminal abort, in autonomous runs | a one-line **notice** to the person, ending with how to stop the turn on that agent and in that mode (§3); the plugin never stops a turn, and `loopguard: stop` is read as `nudge` | Not every agent's hooks can stop a turn (Codex and Copilot ignore `continue: false`), and the person decides: the benchmark guard's own design note says "interactive callers should map it to a hand-off" |
| Micro-skills' reading | a domain vocabulary per benchmark (Python/git, Node/web); the proposer's digest counts edited Python files, lists test invocations and flags Python import errors, and its prompt leads with the test command | **generic**, whatever the repository: every ecosystem's interpreters, package tools and test runners at once, builds and checks (`make`, `tsc`, `npm run build`, `cargo check`, ...) as their own intent, every edited file, and a language-neutral digest (failing commands with a normalized error line, paths relative to the repository) and prompt, with tests one topic among several. `vocabulary=python-git` or `node-web` selects an experiment's | A person's repository may be in any language, or several; the experiments keep the paper's reading (its prompt is pinned by a test) |
| Micro-skills | on in the arms that measured it: the proposer every 5 tasks (on Codex, every 10, over the free layer) | **off by default**; `on` runs the free layer under the proposer, every `microskills_propose_every` sessions (3 by default: after the 2nd, 5th, 8th, ...), since a real session usually carries more work than one benchmark task | The proposer calls a model on the person's plan, and what it injects is derived from command output a repository controls: turning it on is the person's call. In the experiments the free layer alone formed almost nothing once the harness set each environment up properly, so `on` keeps the proposer |
| Optimizer model | the agent's own model, so overhead could not look cheaper than its arm | the cheapest capable model on the user's own agent CLI (`paid_model`; when empty, `haiku` on Claude Code, the agent's default model on Codex and Pi, and on Copilot a concrete `COPILOT_MODEL` or a BYOK provider's Haiku): the proposer when micro-skills is on, the loop guard's judge and redirect writer whenever the guard is on | Every call is still charged to the session ledger |

## 3. Verified agent behaviour

What the code relies on about each agent, and how it was checked. Each block names the version
and date it was verified on; §5 says what has not been exercised.

**Claude Code 2.1.286 — verified with a local plugin (`--plugin-dir`) on Haiku, 2026-09-30:**

* `SessionStart` `additionalContext` reaches the model. End to end through this plugin: four
  synthetic sessions taught it that bare `pytest` is missing; a real `claude -p` session in that
  checkout then answered "Tests should be run with `python -m pytest` since `pytest` command is
  not found in this environment", and the detached fold priced that session from its transcript.
* `PostToolUse` `additionalContext` is followed **in the same turn** — no restart needed.
* `PostToolUse` `{"continue": false}` halts the loop after the current tool (one of three
  requested commands ran) and the session ends cleanly. (The plugin no longer uses it: it stops
  no turn on any agent.)
* A bare-name `permissions.deny` rule **removes the tool from the session's tool list**, the same
  list `--disallowed-tools` produces, whether the rule comes from `--settings` or from a
  project's `.claude/settings.local.json`. A plugin's own `settings.json` cannot carry deny rules
  (only `agent` and `subagentStatusLine` take effect), which is why the deny-list writer edits the
  project-local file (by itself under `toolprune=auto`, on `toolprune apply` under `propose`).
* An interactive transcript does not record the tool list a session loaded. Without a recorded
  catalog, evidence pruning sees only the tools Claude Code defers (one listing line each) and
  those a session used; `te toolprune refresh-catalog` records the always-loaded set, with no model
  call.
* **A call that fails fires `PostToolUseFailure`, not `PostToolUse`** (verified on 2.1.299,
  2026-10-14): `{tool_name, tool_input, tool_use_id, error, is_interrupt, duration_ms}`, where
  `error` is the text the model saw (`"Exit code 2\nls: cannot access ..."`). Until the hook
  file registered it, the guard never saw a failing call: live sessions counted 39 of 47
  calls, and a failing test run after the last edit could not make a turn end red.
* Bash `tool_response` is `{stdout, stderr, interrupted, isImage, noOutputExpected}` — **no exit
  code**, so on Claude Code failure is read from the output text, as the loop state's detectors do.
* Interactive transcripts parse with the existing `trace.load_trajectory`, but write **one entry
  per content block, each repeating its message's usage**, so an assistant message id can repeat
  many times; the ledger de-duplicates by message id. Subagents log to
  `<session>/subagents/`, and their calls and tokens are counted with their session.
* A `claude -p` session's hooks see `CLAUDE_CODE_SESSION_ATTENDED=0` and
  `CLAUDE_CODE_ENTRYPOINT=sdk-cli`; `mode: auto` uses them to tell headless from interactive.
* **Side calls run with `--safe-mode`** where `claude --help` lists it (verified on 2.1.329,
  2026-11-19, against a local listener standing in for the API): a `SessionStart` and a
  `UserPromptSubmit` hook in the person's settings ran in a plain `claude -p` and in neither under
  `--safe-mode`, whose request also left out the person's `CLAUDE.md` (8.8 kB, 6.5 kB without).
  The settings file's `env` (`ANTHROPIC_BASE_URL` and a key) still applied, so a provider set
  there is still the one called. `toolprune measure` and `refresh-catalog` keep the person's
  setup: they measure the real session.

**Codex 0.153.1 — verified live with `codex exec`** (`gpt-5.6-sol`, direct OpenAI API key, an
isolated `CODEX_HOME`, `--dangerously-bypass-hook-trust`; 2026-09-30):

* All five hooks fire — `SessionStart`, `UserPromptSubmit`, `PostToolUse`, `Stop`, `SessionEnd` —
  and both `SessionStart` and `PostToolUse` `additionalContext` reach the model (a probe's
  codeword and its mid-turn instruction both came back in the answer).
* `PostToolUse` fires for shell commands as `tool_name: "Bash"`, `tool_input: {"command": "..."}`,
  with `tool_response` a plain string and no exit code. Issue #38850 (PostToolUse not firing in
  Code Mode) did not reproduce on this build and model.
* The plugin installs through Codex's own commands: `codex plugin marketplace add <dir>` reads
  `.claude-plugin/marketplace.json`, and `codex plugin add tokeneconomizer@tokeneconomizer`
  **copies** the plugin into `$CODEX_HOME/plugins/cache/…` and enables it, dropping the `lib`
  symlink to the package; the bootstrap then finds the package in the checkout `config.toml`
  records as the marketplace's `source` (verified 2026-10-14). `"${PLUGIN_ROOT:-…}"` in the hook
  command resolves to that copy.
* End to end: four synthetic rollouts taught it that bare `pytest` is missing; a real Codex
  session then answered "Run tests with `python -m pytest …` because the `pytest` command is
  unavailable here", the guard folded the turn's tool call, and SessionEnd's detached fold priced
  the session from its rollout: fresh, cached, written and output tokens matched the stream's own
  usage block, converted as `te_harness.codex.row_usage` converts it.
* Hooks inherit the agent's environment, including a parent Claude Code session's `CLAUDE_*`
  variables, which is why the host is detected from the payload (`turn_id`), never the env.
* `CODEX_HOME` under `/tmp` makes Codex refuse to install its helper binaries, and its sandbox then
  fails every command (`codex-linux-sandbox: No such file`); keep it out of temporary dirs.
* Codex on Windows runs commands in PowerShell, which hands the extensionless `bin/te` (a shell
  script) to its file association, an editor, instead of running it (reported in #324; Codex on
  Windows is otherwise untested, §5). Each skill therefore has a PowerShell block beside its `sh`
  one, as the Copilot slash commands do: it runs the Python and bootstrap the hooks record in
  `bin/te.json`, with `cli --host codex`.
* Codex also turns a plugin's `commands/` folder into skills of its own (`source-command-status`,
  …), which listed every command twice in its skill picker beside `codex-skills/`. The slash
  commands therefore live in `slash-commands/`, which the Claude Code and Copilot manifests name
  and Codex does not read (verified 2026-10-17).
* Codex lists a plugin's skills under the plugin's name, `tokeneconomizer:<skill>` (every release
  from 0.131.0, the first with `codex plugin add`, to 0.163.0), and in `codex exec` a `$` mention
  matches only that full name: `$tokeneconomizer-status`, the name these guides once gave, reached
  no skill. The skills are therefore named after the commands, so `$tokeneconomizer:status` reads
  as `/tokeneconomizer:status` does on the other agents (verified 2026-10-21, with arguments:
  `$tokeneconomizer:config set loopguard=off --global`). Releases before 0.141.0 install the
  plugin but never run its hooks (tried: 0.131.0, 0.135.0, 0.140.0).
  A question in plain words is a weaker route: on `gpt-5.4-mini`, *"what has TokenEconomizer
  learned here?"* ran the skill's command in none of six `codex exec` runs, under either naming
  (the model read the plugin's state files instead), so the guides name the skill.

Hooks are **trust-gated**: skipped until approved in `/hooks` (stored as
`[hooks.state.<key>].trusted_hash`), unless the run passes `--dangerously-bypass-hook-trust`.
That gate, kebab-case event names and an argv-list handler are why `te_harness` once recorded
that Codex "honours no PreToolUse hook"; with PascalCase events, a command string and trust,
every hook fires. Not exercised, from the binary's schemas and the docs: `PostToolUse`
`continue: false` does **not** stop a Codex turn mid-flight, one reason the guard's last rung is
a notice on every agent, matching the Codex-native finalize policies, which never abort. Code
Mode presents one `exec` tool with nested descriptions and defers MCP tools, so Codex pruning
works on capability packages (below), not on single tool schemas.

**Codex pruning — verified on 0.153.1, 2026-10-07** (`codex debug prompt-input` renders a
session's prompt input locally, with no model call; `codex features list` prints the effective
feature flags):

* A project's `.codex/config.toml` is read **only in a trusted project**. The same toggles
  changed the rendered prompt input under a `CODEX_HOME` that trusted the checkout, and changed
  nothing in an untrusted one, including a subdirectory of a trusted path. `te --host codex
  toolprune apply` checks trust and runs `codex features list` to confirm.
* The project-local toggles for `collaboration` (`[agents] enabled`, `[features] multi_agent`,
  `include_collaboration_mode_instructions`), `goals` and `image_media` take effect. `goals` and
  `view_image` remove declarations inside the code-mode tool description, which the render does
  not show, so `toolprune measure` understates them, and its output says so.
* `[[skills.config]] enabled = false` hides the bundled skills listing from the user-level
  config only. A per-repository decision does not belong there, so `skills` is not offered.
* The plugin writes each toggle as a line marked `# tokeneconomizer:<capability>` into the
  file. It never overrides a key you already set, and `restore` removes exactly its own lines.
* Code mode routes every call through one `exec` tool (`tools.view_image(…)`,
  `tools.web__run(…)`), recorded as `response_item` `custom_tool_call` records, not as rollout
  items. The fold therefore reads a capability trace that includes them.
* In a live session (gpt-5.6-sol on a Codex login), after `te --host codex toolprune apply
  collaboration goals image_media` the model reported no sub-agents, image viewer or goals, and
  could no longer view an image in the repository; `toolprune restore` returned the folder to its
  earlier state. Codex loaded those runs' hooks from the repository's `.codex/hooks.json`. A run
  trusts a project with `-c 'projects={"<path>"={trust_level="trusted"}}'`; the dotted `-c` form
  does not take.

**Copilot with a real model — 2026-10-07, over BYOK.** These checks ran on Copilot's BYOK mode
(`COPILOT_PROVIDER_TYPE=anthropic`, `_BASE_URL`, `_API_KEY`) with `claude-haiku-4-5`, through
`te --host copilot probe` (`plugin/probe.py`, which any user can run on their own setup):

* **Settings apply only in a trusted folder.** Copilot ignores a repository's `.github/copilot`
  settings outside its `trustedFolders`: a deny list applied in an untrusted directory under
  `/tmp` changed nothing, and a local capture showed the same file taking effect under a trusted
  folder. `toolprune apply` therefore warns about an untrusted folder and confirms the effect with a
  local capture, `doctor` reports trust, and the probe builds its repository inside a trusted
  folder.
* Copilot's `session.shutdown` records the request's tool-definition size as
  `toolDefinitionsTokens`; the probe reports it before and after the deny list.
* **Usage under BYOK** keeps the grand-total form: with an Anthropic provider, `inputTokens`
  includes the `cacheWriteTokens`, which the ledger splits out.
* **The plugin's own model calls under BYOK.** With `COPILOT_MODEL=auto` (the subscription's router) in the
  environment, `copilot -p` without a model answered nothing. The side call now names a model:
  `paid_model`, else a concrete `COPILOT_MODEL`, else `claude-haiku-4-5` on an Anthropic
  provider. It answered, and was priced from its own session log. The local capture behind
  `refresh-catalog` and `measure` mimics the person's model family, so it records the same
  built-in tools (`edit`/`create` for Claude models, not `apply_patch`). Copilot 1.0.83 does not
  pass its `COPILOT_PROVIDER_*` variables to the hooks, so with BYOK set through them the side
  calls run signed out; they answer nothing and say so in `errors.log`.

**GitHub Copilot CLI 1.0.83 — verified live, 2026-10-07**, against a scripted OpenAI-compatible
endpoint on localhost (Copilot's BYOK mode, `COPILOT_PROVIDER_BASE_URL`). Every request the CLI
built was recorded, so whether a hook's output reached the model was read off the request
itself, with no model and no quota:

* Copilot loads a Claude-format plugin, and prefers `.github/plugin/plugin.json` to
  `.claude-plugin/plugin.json`: with both present, only the hook file the first one names
  ran. That is how the plugin gives Copilot its own `hooks/copilot-hooks.json` (`--host
  copilot`) while Claude Code keeps `hooks/hooks.json`.
  `copilot plugin marketplace add <checkout>` and `copilot plugin install` load the plugin
  live from the checkout ("nothing was copied"), and the installed copy's hooks all fired.
* PascalCase events receive Claude-shaped snake_case payloads: `session_id`, `cwd`,
  `hook_event_name`. `SessionStart` has `source: "new"`, and there is no turn id. Only `Stop`
  carries `transcript_path` (`~/.copilot/session-state/<id>/events.jsonl`). Tool names are
  Claude's (`Bash`, `Read`). A shell result is `tool_result.text_result_for_llm`, ending in
  `<shellId: N completed with exit code X>`. A failed tool fires `PostToolUseFailure` with an
  `error` string.
* Context reaches the model only as a **top-level `additionalContext`**, on `SessionStart`,
  `UserPromptSubmit` and `PostToolUse` (the last as "Additional guidance from postToolUse
  hooks"). `hookSpecificOutput.additionalContext` is ignored.
* `continue: false` from `PostToolUse` did **not** stop a turn: all three scripted calls ran.
  As on Codex, the guard's last rung is a notice.
* The session log is the `tool.execution_*` stream the trace seam already reads. Usage arrives
  in `session.shutdown` (`modelMetrics[].usage`), written just after the `SessionEnd` hook
  returns, so the detached fold waits for it. `inputTokens` is the grand input total: a scripted
  4 × (1,000 prompt, 600 cached) became `inputTokens` 4,000 and `cacheReadTokens` 2,400.
* End to end, through the installed plugin: four sessions that hit "bare `pytest` is missing"
  taught it the fact, and in the sessions after them the fact was in the request the model
  received. Every session was folded and priced from its own `session.shutdown`.
* **The interactive TUI** (driven in a pseudo-terminal, same local endpoint). `SessionStart`
  fires lazily, at the first prompt; `SessionEnd` fires **once per session**, at `/exit`, not per
  prompt. `systemMessage` is **never shown**, so a notice was invisible until the plugin printed
  it as a `{"type": "progress", "message": …}` line ahead of its JSON. Copilot displays that as a
  status line (verified on SessionStart, UserPromptSubmit and PostToolUse), and the final object
  still applies. Plugin slash commands **do** run in the TUI, as skills. `-p` does not expand
  them. Copilot substitutes only `$ARGUMENTS` in a command's text: `${CLAUDE_PLUGIN_ROOT}`,
  `${PLUGIN_ROOT}`, `${COPILOT_PLUGIN_ROOT}` and `{{plugin_root}}` arrive literally, and its shell
  exports none of them. So every session start now keeps a launcher at
  `~/.tokeneconomizer/bin/te`, and the commands fall back to it when the substituted path is not
  there. Through it, `/tokeneconomizer:status` printed Copilot's status in Copilot, and Claude
  Code's still printed Claude's.
* A side effect to know when scripting Copilot's TUI: under an editor's terminal (`TERM_PROGRAM`
  set), its first run offers to add a shift+enter binding and writes that editor's
  `keybindings.json` if accepted.
* Tool pruning. Copilot has no persistent per-tool filter: `--excluded-tools` is a launch flag,
  and `permissions.deny` refuses a call but leaves the schema in the request. What does work,
  from the repository's `.github/copilot/settings.local.json`, is `disabledMcpServers`: listing
  the built-in `github-mcp-server` removes all of that server's tools from the request.
  `githubMcpTools`, `disabledSkills` and `builtInAgents` changed nothing. The plugin therefore
  proposes a server only when none of its tools was used. With the catalog recorded
  (`refresh-catalog`, captured the same way, with no model call), five sessions that never used
  the GitHub tools produced that proposal, and the next session's request no longer carried the
  server's tools.

**Pi 0.99.2 — verified live with `pi --print`** (`@earendil-works/pi-coding-agent`, the
extension loaded with `--extension`, gpt-5.6-sol through an `openai-responses` provider in an
isolated `PI_CODING_AGENT_DIR`):

* Pi has no hook protocol; `plugin/pi/tokeneconomizer.ts` speaks the dispatcher's on Pi's
  behalf — `session_start`, `before_agent_start`, `tool_result`, `agent_end` and
  `session_shutdown` each become one `te-hook --host pi` call — and applies the answers with
  Pi's own levers: a system-prompt section, a steering message, a UI notice.
* End to end: four synthetic Pi session files taught it that bare `pytest` is missing; in a real
  session the `<tokeneconomizer>` section appeared in the session's recorded system prompt, the
  model answered "Tests should be run with `python -m pytest …` because the `pytest` command is
  unavailable here", the guard folded its `bash` call, and the detached fold priced the session
  from Pi's own session file.
* The section is re-applied on every prompt: Pi diffs prompt sections between runs and records
  the change, so one left out would be recorded as removed. Unchanged, it adds nothing after
  the first prompt.
* Pi's bash result carries a real exit code (`structuredContent.exit_code`), which the
  ended-green proxy uses (unless another command's status replaced it: 2026-10-26, below); its
  session file is a tree, and only the active branch is read.
* Not exercised live here: a nudge (`sendMessage` with `deliverAs: "steer"`, since exercised:
  2026-10-21 and 2026-10-26, below) and a stop (`ctx.abort()`, since removed: the plugin no
  longer stops a turn). Tool pruning does not apply: Pi declares four tools by default.

**Pi 1.2.0 — verified live, 2026-10-14** (Haiku 4.5 through Pi's built-in OpenRouter provider,
set as the default provider and model in an isolated `PI_CODING_AGENT_DIR`, as a Pi user's own
settings would be):

* `pi install` of the repository root — the manifest a `git:` source reads after cloning —
  listed the package and loaded the extension. In a `--print` session its events reached the
  dispatcher, the turn closed green, the session folded and was priced from Pi's own session
  file, and `errors.log` stayed empty.
* `/te status` answered as a `notify` over RPC (the terminal UI's notice), and on stderr in
  print mode, leaving stdout to the reply.
* One of the plugin's own model calls — `pi --print --mode json` with no tools, extensions, skills, prompt
  templates, context files, MCP servers or saved session, and no `--model` — ran on the default
  model and returned its text and usage; the plugin's own extension did not load inside it. Pi
  0.99.2 rejects `--no-mcp`, so the call retries without it.
* Not yet exercised: `pi install git:github.com/…` against GitHub itself, which needs the
  root manifest pushed.

**oh-my-pi (`omp`) — side calls verified live, 2026-12-01** (the person's own omp 19.4.0 and a
temp install of the npm package `@oh-my-pi/pi-coding-agent` 19.1.1, both against an isolated
copy of the person's agent dir in `PI_CODING_AGENT_DIR`, whose `mcp.json` holds their MCP
servers: firecrawl, grep, ctx7, graphify, rea, cloudflare, github, …):

* omp 19.1.1 rejects `--no-mcp` and `--no-prompt-templates` in one line, `Error: unknown flags:
  --no-prompt-templates, --no-mcp`, so `pi_call`'s retry runs without both. That run still
  started the person's MCP servers (stderr: `Warning: MCP server "gitlab" failed to connect:
  HTTP 403 …`, `Warning: MCP server "coderabbit" failed to connect: HTTP 401 …`) and offered
  the model 96 of their tools (`mcp__cloudflare_docs`, `mcp__github_search_repositories`,
  `mcp__firecrawl_search`, `mcp__playwright_browser_navigate`, `mcp__rea_open_binary`, …;
  171,429 input tokens). omp's own internal model calls turn MCP off with an SDK option
  (`enableMCP: false`, `src/commit/agentic/agent.ts` in the package), which the CLI cannot
  pass -- so omp before 19.2.0 cannot host a side call, and `pi_cli` does not choose it.
* From 19.2.0 `--no-tools` is omp's own MCP off ("allow only the built-in tools named in
  `--tools`; load no MCP, LSP, extensions, custom tools or memory"; in source it sets
  `restrictToolNames`, which makes `enableMCP` false), and `PI_FLAGS` already passes it.
* On 19.4.0, `pi_call`'s exact command after the retry — `omp --print --mode json
  --no-session --no-tools --no-extensions --no-skills --no-context-files --offline --
  <prompt>` in a throwaway directory — started none of the person's MCP servers (stderr
  empty, where 19.1.1 had warned) and offered the model no tool (it could name none; 516
  input tokens, where 19.1.1's 96 tools had made 171,429). The plugin's own `pi_call` through
  `omp` returned its text and usage (`trace.pi_json_reply`), 528 effective tokens.
* Not yet exercised here: installing the plugin into omp and a session in it. #166 reports
  omp loading the Pi extension and its sessions folding under `pi`.

**opencode 1.19.5 and 2.2.0 — verified live, 2026-10-29** (scripted local model endpoint; on
1.19.5 also the free `opencode/big-pickle`; the 2.x entry also runs against 2.2.5 in CI):

* Like Pi, opencode has no hook protocol: `plugin/opencode/tokeneconomizer.ts` speaks the
  dispatcher's on opencode's behalf. One file serves both generations — 1.x reads its `server`
  entry, 2.x its `setup` — mapping opencode's events onto the same `te-hook --host opencode`
  calls: on 1.x `session.created`, `chat.message`, `experimental.chat.system.transform`,
  `tool.execute.after`, `session.idle` and `session.deleted`; on 2.x `ctx.session.hook("prompt",
  …)` for prompt admission, `ctx.session.hook("context", …)` for the manual's system-prompt
  injection, `ctx.tool.hook("execute.after", …)`, and the public event stream
  (`ctx.event.subscribe()`). A 2.x release missing one hook still loads the rest.
* End to end on both: the plugin loaded, sessions folded with real usage and model, facts
  learned over five sessions reached the next session through the system prompt, the loop
  guard's judge nudged a failing edit-and-test loop and the redirect arrived in the model's
  next tool results; on 1.19.5 the still-stuck notice printed on `opencode run` and the first
  notice showed as a TUI toast, and a session quit with Ctrl+D was folded by the next start.
* Session logs: on 1.x the plugin exports the session with `opencode export` at every turn's
  end. On 2.x (no `opencode export`) it records the session from the event stream itself; on
  2.2.5 that copy came out empty for every session (#118), so an empty copy is never kept over
  a fuller one and the fold retries with 2.x's own `opencode session export`, run in the
  session's project directory (2026-11-02).
* A turn's end on 2.x arrives as `session.execution.{succeeded,failed,interrupted}` or the
  documented `session.idle`; either alone closes the turn once.
* opencode 2.x runs plugins in its background service, which on Windows has no console: every
  child the hooks start carries `windowsHide` (the per-hook console windows flickered while the
  agent worked, fixed 2026-10-31), and a `TE_*` variable set in the terminal reaches the plugin
  only after `opencode service restart`.
* Model side calls run `opencode run` with `--pure` (1.x) or `--standalone` (2.x, so the shared
  service's other plugins — this one included — cannot fire inside them) and `bash`, `edit`,
  `webfetch`, `websearch` denied; a `read`, `task` or `*` denial stalls 1.19.5 at start-up. On
  2.x a reply that used no tool carries no usage, so its cost is estimated.
* Slash commands (2.x only; reported live on 2.5.1 in #411, 2026-12-15): `ctx.command.transform`
  registers `/tokeneconomizer/status`, `microskills`, `config` and `repos` (the same
  `CommandInvocation` type is in `@opencode/plugin` 2.2.5). A command's `execute` returns
  nothing to show, so the plugin runs `te --host opencode --cwd <directory> --argline …` and
  submits its output with `ctx.session.prompt`, asking the model to show it verbatim: one model
  turn, as on Claude Code. 1.x has no command transform.

**End to end, as a new user, 2026-10-14** — on each agent a fresh home followed `README.md` and
this plugin's guide step by step (Claude Code 2.1.300, Codex 0.153.1, Copilot CLI 1.0.83, Pi
1.2.0; every model through OpenRouter; a small Python repository where `pytest` is missing and
`python -m pytest` works):

* Every agent: native install, hooks firing in new sessions, every session folded and priced,
  facts injected and changing the first test command, every command and its earlier name,
  settings under old and new names, uninstall leaving no hook running.
* The deny list end to end on Claude Code (20 → 10 tools), Codex (`codex debug prompt-input`
  7,021 vs 10,397 characters) and Copilot (a user MCP server gone from the next session);
  `restore` gave each back and kept the person's own entries.
* The loop guard's redirect reached the model mid-turn on all four; on Pi a `steer` message, and
  with `loopguard=stop` a headless turn ended at the next stuck verdict (nudged at call 17,
  stopped at 35) — the first live check of both on Pi. On Codex and Copilot the second fire is
  a notice. (Since 2026-10-21 the second fire is a notice on every agent; see below.)
* The plugin's own model calls ran through each agent's own CLI (Copilot's only off BYOK, above) and were
  charged to the ledger, without recursing into the plugin.
* Pi's real git install (a local git daemon standing in for GitHub): cloned, `npm install`ed,
  listed, loaded; `pi update --extensions` fast-forwarded it; `pi remove` removed it.

**Again as a new user, interactively, 2026-10-21** -- one fresh home for all four agents (Claude
Code 2.1.306, Codex 0.163.0, Copilot CLI 1.0.101, Pi 1.3.0; every model through OpenRouter),
the main README's Quick start typed as written. `git clone https://github.com/microsoft/…` and
`pi install git:github.com/microsoft/…` ran unchanged, a `url.insteadOf` in the new user's
`~/.gitconfig` pointing them at a local repository of the tree. Each agent then ran in its own
terminal UI: the first-run prompts, every Everyday command, the Update row, and a session that
ended and was folded and priced. What the run showed:

* Claude Code asks a new user to trust the folder (**Yes, I trust this folder**); its default
  auto mode then ran the plugin's script with no prompt.
* Codex asks for the folder (**Trust and continue**), then **Hooks need review**: **Review
  hooks**, **Trust all and continue**, or continue without them. Its default sandbox keeps
  `~/.tokeneconomizer` read-only, and `$tokeneconomizer:config set …` failed with a traceback
  until the skills that change state asked to leave the sandbox (`sandbox_permissions:
  require_escalated`); Codex now asks the user, and `te` refuses a change it could only half
  make. `/exit` keeps a session open to `codex resume` and sends no `SessionEnd`, so such a
  session is folded at a later session start once quiet; `codex debug prompt-input` sends a
  `SessionEnd` for a thread that never started, which the plugin now ignores.
* Copilot offers **Yes, and remember this folder for future sessions**, which a deny list in
  `.github/copilot` needs. It substituted a slash command's arguments into `$ARGUMENTS`, yet the
  model ran `config show` for `config set loopguard=off` three times: the command's text said
  "use `show` when no arguments were given" and "do not run `set` … unless those words appear in
  the arguments above". Rewritten to name the typed arguments plainly, it ran what was typed.
* Pi announced `pi update --extensions` itself when the repository moved on, and `/te` answered
  in its terminal UI with no model call.

**Claude Code 2.1.337 — hook messages, 2026-12-06** (a throwaway config directory, a local stub
Messages endpoint through `ANTHROPIC_BASE_URL`, the terminal UI read through `tmux
capture-pane`; no model spend):

* A `systemMessage` from `SessionStart`, `UserPromptSubmit` and `Stop` shows in the conversation
  itself, as `⎿ SessionStart:startup says: …`, no longer only under Ctrl+O as on 2.1.306 (below).
  It still does with `hookSpecificOutput.additionalContext` in the same answer.
* None of it reaches the model: the marker in each `systemMessage` was in none of the 19 requests
  the stub received, while the `additionalContext` marker was in each.
* A `Stop` hook that answers with `additionalContext` makes Claude Code continue the turn, up to
  its cap of 9 blocks in a row.
* Not re-checked: a `PostToolUse` hook's `systemMessage`, so the still-stuck notice is still
  relayed through the model (`hosts.relay`).
* Again on 2.1.348 (2026-12-15), with this plugin loaded by `--plugin-dir` and a state directory
  holding ten sessions it had acted in: the feedback ask showed at the session start, in the
  conversation; no request to the model held it; the next session start did not ask again; and
  the link `te feedback` printed opened signed out with the summary and the answer filled in.

**The feedback ask at a turn's end, 2026-12-15** (each agent installed in a scratch directory,
a local stub model, the terminal UI read through `tmux capture-pane`; no model spend, and the
model's part scripted, so whether a real model follows the request is not shown here):

* Claude Code 2.1.329 and 2.1.348: a `Stop` answer's `additionalContext` continues the turn,
  shown as `Stop hook says: …` (a `decision: block` reason shows under "Stop hook reported a
  problem"); 2.1.348 hands it to the model as a `system` message. On 2.1.348 with this plugin
  loaded, the turn went on, `AskUserQuestion` showed the three questions with the summary, the
  command the request names ran after the person approved it, and a stand-in form received the
  summary, the answer and the comment as typed (its `$(…)` and backticks unrun). The next
  `Stop` carried `stop_hook_active` and ended the turn; later turns did not ask.
* Codex 0.178.0: `decision: block` continues the turn (its reason shown under "Blocked by
  hook"); `request_user_input` answers "unavailable in Default mode" outside Plan mode unless
  `features.default_mode_request_user_input` is on, and takes 2–3 options, so the model asks
  in a message.
* Copilot CLI 1.0.127 (BYOK, no GitHub login): `decision: block` continues the turn; its reason
  shows as the person's prompt and reaches `UserPromptSubmit` as one (the plugin ignores it
  there). `ask_user` shows a form; in Autopilot it is answered with a guess, and under `-p` it
  is not offered. Top-level `additionalContext` on `Stop` does not continue the turn.
* Grok Build 1.0.112: `decision: block` continues a turn whose `Stop` has reason `end_turn`
  (shown as "Stop blocked by …, continuing: …"); `ask_user_question` shows a picker; under
  `grok -p` it answers that no one is there.
* Pi 1.10.0: an extension's `ctx.ui.select` and `ctx.ui.input` show dialogs from `agent_end`
  (cancel or a timeout gives `undefined`); `ctx.hasUI` is true under `--mode rpc` too, so the
  extension asks only when `ctx.mode` is `tui`. Pi offers the model no question tool.
* opencode 2.5.1 (not built on yet): a `question` tool, on by default, and
  `session.synthetic` to continue; a form the plugin creates itself shows only once the
  terminal UI reloads the session. Hermes Agent: its turn-end hook cannot continue the turn.
  Cursor, the Antigravity CLI and Factory Droid need an account to run, and were not checked.

The same day, the whole ask with the plugin installed as `plugin/README.md` says, on Codex,
Copilot CLI, Grok Build and Pi as well (stub model; a stand-in form through
`TE_FEEDBACK_FORM`; the agent in a network namespace of its own): on each, Share sent the
summary -- equal to one computed apart from the hooks -- with the answer and the comment as
typed; Not now and Don't ask again sent nothing; a headless run (`codex exec`, `copilot -p`,
`grok -p`, `pi -p`, `--mode json`, `--mode rpc`) asked nothing. Found on the way:

* Codex's terminal UI runs hooks, and the model's commands, in a long-lived
  `codex app-server --managed-daemon`, with the environment the daemon started with: a changed
  `TOKENECONOMIZER_HOME` or `TE_FEEDBACK_FORM` applies once the daemon restarts.
* Copilot's `Stop` carries no last reply (the log's last `assistant.message` has it), and its
  log records the ask that continued a turn as a `user.message` (not counted as a prompt).
  Declining its `ask_user` form tells the model that the person "is not available" and to
  "make good decisions"; the request says to run nothing then.
* Grok's `Stop` carries `last_assistant_message`, and `backgroundTasks` in camelCase. Its
  `shutdown` `Stop` asks nothing (only a turn that ended with `end_turn` is continued).
* opencode 2.5.1's terminal UI does not show what the 2.x entry writes to stderr, so the start
  line would be an ask spent unseen: on 2.x the plugin does not ask.

**The feedback ask with real models, 2026-12-16** (through OpenRouter: Claude Code 2.1.348 with
Claude Sonnet 5.5 and Haiku 5.5, Codex 0.178.0 with GPT-5.5 and GPT-5.6 Luna, Copilot CLI 1.0.127
with Claude Sonnet 5.5 and Haiku 5.5, Grok Build 1.0.112 with Grok 4.7; a stand-in form; about
$0.57 in all). Each ran Share after a small task, a turn ending on a question followed by Not
now, and Don't ask again; Codex also an unrelated answer, Copilot a declined form.

* Claude Code, Copilot and Grok: one call of the question tool, each question, option and the
  whole summary word for word; then the one command the answers named, the comment through the
  here-document as typed and unrun; nothing for Not now, or after Copilot's decline (which tells
  the model the person "is not available" and to "make good decisions").
* Changed after the first round, each then checked again with the same model:
  * Codex's models shortened the questions to a line and left out the summary ("one short
    message"), and GPT-5.5 answered only "OK" when the person had asked for just that: the
    request now says to write the questions word for word and to ask regardless. GPT-5.5 also
    opened the `feedback` skill mid-ask and followed it (output in a code block); the skill no
    longer claims the ask.
  * GPT-5.5 sometimes asks in a `commentary` message, which Codex folds away, and ends on a
    final answer that is no question: the plugin reads the turn's messages in the rollout.
  * Copilot: after a turn ending on a question, the plugin had recorded its check and did not
    ask again in that session; the question is now looked at first.
  * Claude Code's approval prompt warned that the command's `${...}` could not be checked: the
    launcher is named by its path. Haiku preselected answers in Copilot's form: the request asks
    for none. Choosing "I'll type one" with nothing typed now has the model ask for the comment.
  * Grok's `ask_user_question` returns a typed answer as `user notes: <text>. You can now
    continue ...`, and the comment reached the form with that period: the model is told to
    leave it out.
* Grok's auto-review blocks both commands ("not requested by the user"); the person approves
  them by hand. Every agent shows the person the whole request, commands included.

**The loop guard on every agent and mode, 2026-10-21** (Claude Code 2.1.306, Codex 0.163.0,
Copilot CLI 1.0.101, Pi 1.3.0; every model through OpenRouter): each agent ran a provoked loop
(an exercise of twelve failing edit-and-test cycles, with a small seeded envelope and pinned
thresholds), in its terminal UI and headless.

* All four got the redirect and then, once, the still-stuck notice; none was stopped.
* Where the notice appears: Claude Code, only in the detailed transcript (Ctrl+O), as
  "PostToolUse:Bash says: …", and in `claude -p` only as a `hook_response` event of
  `--output-format stream-json --verbose`; Codex, in the conversation ("↳ Hook · …"), and nowhere
  under `codex exec`; Copilot, in the conversation and on stdout under `-p`; Pi, as a notification
  and on stderr under `-p`. The redirect's own announcement showed only in Claude Code's detailed
  transcript, on `copilot -p`'s stdout and on `pi -p`'s stderr.
* How a person stops a turn, each checked on a running `sleep`: Claude Code, **Esc** (the command
  is killed too); Codex, **Esc** interrupts the turn but its command runs on as a background
  terminal until `/stop`; Copilot, **Esc** twice; Pi, **Esc**. Headless, Ctrl+C ends `claude -p`,
  `codex exec` and `copilot -p` with their commands, and `pi -p` while its command, started
  detached, runs on until it finishes. The notice ends with the agent's way (`hosts.stop_hint`).
* Then, since Claude Code hid its own line, the plugin there also asks the model to repeat the
  notice word for word (`hosts.relay`). Claude Haiku 5.5 opened its next message and its final
  reply with it, in the terminal UI and under `claude -p`, whose text output then began with it.
  Claude Code drops an answer to a failed call that names `PostToolUse` ("Hook returned
  incorrect event name: expected 'PostToolUseFailure' but got 'PostToolUse'"), so an answer
  names the event it answers. Answering a failed call, the hook's own line also showed under the
  call without Ctrl+O.
* Telling headless from interactive: Claude Code's environment says so, and Pi's extension; Codex
  only in its rollout's first record (`source: "exec"`); Copilot only in its own command line
  (`copilot -p`), its payloads, environment and session log being the same in both modes.
* Codex 0.163.0 edits with `apply_patch <<'PATCH'` and runs the tests in the same command; the
  guard counts those edits (`loopguard.shell_edits`).

**Prompt caching, 2026-10-21.** A prompt cache matches a request's prefix: the tools, the
system prompt, then the conversation in order. What the plugin changes must leave a cached
prefix alone. Checked on Claude Code 2.1.307 against a local fake Messages API (no model calls),
and on Codex 0.163.0, Copilot CLI 1.0.102 and Pi 1.3.0 through a logging proxy in front of
OpenRouter (cache breakpoints, which move every turn, left out of the comparison).

* A deny list present at session start takes its tools out of the request: Claude Code 12 tools
  to 11, Codex 9 to 4 (goals, multi-agent, view_image), Copilot 21 to 19 (an MCP server's two).
* A running session keeps its tools, on all three. A deny list written mid-turn (while the
  model's `sleep` ran) or between interactive turns by another process, as another session's
  fold would, left every later request's tools byte-identical and its history extending the
  last. Claude Code even reloaded the rule (`/permissions` listed it) and kept the tool; nor
  does a rule a `SessionStart` hook writes reach that session's first request.
* A resumed conversation does not keep them, on all three: `claude --continue`, `codex exec
  resume --last` and `copilot --continue` sent the old history with exactly the new tool list,
  so a conversation resumed while its cache is warm writes its whole history to the cache again
  instead of reading it. The fold runs just after a session ends, when its cache is warmest and
  resuming it likeliest, so `auto` holds a new list as pending, and a detached
  `te toolprune apply-pending` writes it once every session of the repository has been idle for
  `toolprune_quiet_minutes` (60; a hook call or a write to the session's own log counts as
  activity), or once it has waited a day. End to end on Claude Code, the window set to one
  minute: the list waited through a second session, was written one idle minute after it, and
  the next session sent 8 tools instead of 12.
* Within a session the facts and the guard keep the prefix on every agent: the facts block is
  rendered at fold time and given once (on Pi, the same system-prompt section on every prompt),
  and a redirect or notice comes after a tool result. Facts changed on disk mid-session leave a
  running session alone.
* A resumed conversation must carry the facts it started with, byte for byte. Claude Code and
  Codex replay them from their own logs (Claude Code changes the message from a block list to a
  string of the same text). Copilot and Pi rebuild it, and the plugin gives them the same text:
  * Copilot rebuilds a resumed conversation's first message without what `SessionStart` added.
    The plugin records the text a session started with and gives it again on a Copilot resume,
    which rebuilds the message exactly; a session that started without facts gets none.
  * Pi rebuilds its system message from the conversation's own entries, and records a section
    left out as removed. It reports `pi -c` and `--session` as `startup`, not `resume`, and
    stores a section wrapped in `<name>` tags. The extension decides by whether the branch
    already holds messages, and gives such a conversation back the section it carries, unwrapped
    (`carriedSection`): two resumes after a fact was retired on disk kept the original system
    message, and a new session took the current facts.

**Counting prompts, 2026-10-24** (on the `experimental` branch, since merged into `main`). Can the mechanisms learn from the
prompts of a session rather than from whole sessions, so a long first session counts for more?

* Tool pruning: yes, with a floor. Replaying this machine's recorded Claude Code sessions
  (12 projects, 61 sessions, 893 prompts) through the plugin's hooks and fold, against one tool
  catalog, and counting a tool a later session used as a wrong prune:

  | Rule | Projects with a list | Wrong prunes | Tools left out of the next session, summed |
  |---|---|---|---|
  | 5 sessions (the earlier rule) | 7 | 1 | 340 |
  | 10 prompts over 2+ sessions, or 5 sessions (the current default) | 8 | 1 | 512 |
  | 10 prompts (`toolprune_min_sessions=1`) | 8 | 7 | 628 |

  Ten prompts in one session pruned tools the next session needed (`ListAgents`,
  `SendMessage`, a connector's tools): a session's prompts are one piece of work. Ten prompts
  alone also never prunes for one-prompt sessions, hence the five-session fallback. Prompts
  are counted from each agent's own log (`trace.*_prompt_count`); a session that ran none is
  no evidence.
* Micro-skills: no. Folded per prompt, a fact went active sooner, but a session meets its trap
  once and its later prompts use the working form the conversation already shows, so the fact
  fired in a quarter of the prompts that exercised it and never cleared the firing gate (40%
  over at least 4): in a stream of four-prompt sessions it was never injected, where per
  session it is injected at the fifth start. The facts count sessions.
* The loop guard already counts prompt-turns: each turn that ends green feeds the envelope at
  its `Stop`, and the guard acts within the same session once it has five.

**Copilot and Pi across repositories, 2026-10-25** (Copilot CLI 1.0.102 over BYOK, Pi 1.3.0;
every model through OpenRouter; `microskills=on`, everything else default but a zero idle
wait). Each agent ran eight one-prompt sessions: in a repository, in its `pkg/` subdirectory, in
a second clone of it, in another repository, and in a plain folder.

* The repository, its subdirectory and its clone shared one state; the other repository and the
  folder had their own. `repos` and `status` named the right one from the clone and the
  subdirectory.
* On Pi the missing-`pytest` fact formed over four sessions and was injected at the fifth and
  sixth, which ran `python -m pytest` first. On Copilot the model ran `python -m pytest` unprompted
  in three sessions of six, and the fact stayed under its firing gate.
* Copilot's unused MCP server was turned off after five sessions and announced at the next start;
  the clone got the list at the end of its own next session.
* Pi's proposer ran after the second and fifth sessions, through `pi --print`, and was charged.
* A session started in a subdirectory that runs `cd <repository> && pytest` runs the plain
  form, learned relative to the repository. Under BYOK, a CLI that answers it is not signed in
  pauses the plugin's model calls on that agent, and the next session start says so once.

**The judge decides, 2026-10-25** (Claude Code 2.1.310, Claude Haiku 5.5 through OpenRouter, for
the agent and for the judge; thresholds lowered so a loop forms quickly, the backstop raised to
six envelopes so that it could not act first). A turn told to make 12 edit-and-test cycles
against a test no edit can pass: the judge's first verdict spared it; the second, asked at call
16, found it stuck (0.90), and its model's redirect -- naming the eight edits to one file and
the repeated failure, and asking for the traceback to be read before another edit -- reached the
agent at call 24, which stopped two calls later and said the test could not pass. The two
verdicts and the redirect cost about 25k effective tokens, charged to the session.

**Micro-skills read generically, 2026-10-25** (Pi 1.3.0, Claude Haiku 5.5 through OpenRouter;
`microskills=on`). Seven sessions in a Node repository whose tests load a build output that each
test run deletes. The model read `package.json` and `build.js` first every time and never met
the trap; the proposer, run after the second and fifth sessions by `microskills=on` alone,
admitted four facts -- where the build script, the tests and the manifest are, and how
`src/ops.js` exports -- injected from the fifth session on. None was about tests. The two
sessions given them still read the same files first, so in a repository this small they saved
nothing.

The experiments keep one proposer in memory over a stream; the plugin reloads it for every
session, so its window of recent sessions is saved with its state.

**Pi, every mechanism, 2026-10-26** (Pi 1.3.0, Claude Haiku 5.5 through OpenRouter, for the
agent and the judge; `microskills=on`). Eight sessions in the same Node repository, then turns
told to re-run a test that cannot pass, with the judge's gate lowered to three calls. `/te
status` ran inside Pi and named tool pruning as not available there; each session was folded
within seconds of its exit; three proposer runs gave three distinct facts, in Pi's recorded
system prompt from the fifth session on; a resumed conversation (`pi -c`) carried the same
section, and its requests read the cache. The judge ran in the background as a bare `pi
--print`, found a turn of identical failures stuck, and its redirect reached the agent as a
steering message (a `custom_message` of type `tokeneconomizer`), after which it stopped
re-running the test and found the missing fixture. With every run piped (`npm test 2>&1 | tail
-n 8`), each counted as failing and the judge found the turn stuck (0.90).

**How the guard reads a test run, 2026-10-26.** A command line's exit status is its last
command's, so it may not be the test run's: `npm test 2>&1 | tail -n 8` exits with `tail`'s,
`npm test || true` and `python -m unittest; echo "exit=$?"` with 0, and `pytest -q; git diff`
with `git`'s. For such a run the runner's own summary line decides (pytest's `1 failed, 4
passed in 0.5s`, unittest's `FAILED (failures=1)` or `OK`, TAP's `# fail 1`, jest's, mocha's,
Go's, cargo's, rspec's, JUnit's; `loopguard.turn.runner_verdict`). Without one, a run whose
status a pipe, `||` or a report of it replaced is read by its output, as on an agent that
reports no status (Claude Code); a run followed by other commands keeps the status the agent
reported. Replayed through the guard, the recorded SWE-bench sessions end well in 85.6% of
turns on Claude Code (13,312 sessions), 84.5% on Copilot (6,710) and 87.8% on Codex (2,653), and
the judge's gate opens in 18.1%, 15.8% and 5.8% of them.

**What a successful Claude Code call exited with, 2026-11-04 (#128).** Claude Code gives a
successful call no exit status and reports a non-zero exit only as a failure (`PostToolUseFailure`
live, `is_error` in its log: of about 8,100 Bash results in one machine's logs, no success named
an exit code). So every successful call was read by its output: a passing Playwright run that
prints libuv's `Assertion failed` as it exits, or source read with `cat` that mentions an
`Error`, counted as failing. A successful shell call now counts as exit 0 where that status
covers the command: one command, an `&&` chain, or one whose earlier commands only read, move
about, set up or report (`loopguard.turn.exit_status_covers`); `python repro.py | tail` is still
read by its output. Two more: a file put back with `git checkout --` or `git restore` counts as
an edit only when the turn edited it, and every test run the turn's tracker knows (Playwright,
`npx vitest`, behind `dotenv … --`) counts among the redirect's verifications. Replayed through
the guard, 3,806 recorded SWE-bench sessions on Claude Code had 7,730 failing outputs before and
4,660 after; the judge's gate opened in 9.7% of them instead of 11.9%, 82 read as stuck instead
of 113, and 91.6% ended well either way. Over 682 interactive turns the failing outputs went
from 1,586 to 594 and the turns that opened the gate from 68 to 25.

The plugin's proposer prompt lists each fact it holds with its claim, so a fact it has is not
authored again under a new id; the experiments' prompt names the ids alone, as the paper ran it.

**Hermes Agent 0.22.5 -- verified 2026-10-31**, from the installed source and from a copy of it
run with an isolated `HERMES_HOME` against a scripted OpenAI-compatible endpoint, every request
recorded. (`plugin/README.md` says what this covers, what was then run on a real model, and what
was not.)

* Every session runs in one gateway process, `hermes -z` and the classic CLI alike, started on
  demand: plugins run there, never in the client. Its directory and environment are its own, so a
  hook reads the session's `cwd` from its row in `state.db`: a user session's is where it started.
* Hook order differs from the docs: `transform_tool_result` fires BEFORE `post_tool_call`, and it
  is the one that can answer. The prompt section's callback runs before `on_session_start`. A
  resumed session fires neither, and its section and earlier context reach the model unchanged.
  `on_session_end` fires after every turn. `on_session_finalize` fired for `chat --oneshot`
  (`reason: cli_close`), and, against the docs, not for `hermes -z`.
* A subagent fires the whole set, on a session of its own (`created_source: subagent`).
* A user's interactive row reads `source: local`, `created_source: cli`; a side call's reads
  `tool`, with no `cwd`. The plugin follows `created_source` `cli`, `oneshot`, `cron` and the gateway
  platforms it lists with a directory, and a row it cannot read not at all, so the filter fails
  closed. The gateway's `os.getcwd()` and `TERMINAL_CWD` are the daemon's, shared by every chat, so
  neither names a session's repository. A session's directory is its row's `cwd`; a gateway or
  `cron` row that records none (Hermes writes `cwd` at a cron run's end) takes the `terminal_cwd`
  of its `gateway_routing` entry, then the directory scoped to the running turn
  (`agent.runtime_cwd.scoped_session_cwd`, `ctx.session_cwd()`), and with none it is looked at again
  at its next hook. `/te` handlers are passed the `session_id` and `session_key` they declare, and
  run in that session's directory. `on_session_reset` is handled as a finalize of the session it
  leaves. Subagents stay out: the fold
  prices a session with its subagents.
* **Side calls.** `--source tokeneconomizer` is refused (`invalid_params`), though the docs say any
  value is stored; `tool` is accepted. `TE_SIDECALL` does not reach the gateway, and worse: with no
  gateway running a side call starts one, which kept `TE_SIDECALL=1` in its environment, and would
  have run every later session with the plugin off. So the variable is removed from the call. A side
  call completed while the turn it judged ran on, and also, as a test of deadlock, while a hook of
  that turn waited for it. One that had to start the gateway took 33 s. `hermes -z` would auto-approve
  dangerous commands, so it is not used.
* **Usage.** `session_model_usage` holds a row per model and task. Six calls of 1,000 prompt tokens,
  600 cached, are stored as `input_tokens` 2,400 and `cache_read_tokens` 3,600, and `--usage-file`
  reports 6,000: it is not read. The title row was there when the client exited, and a delete takes
  the usage rows with it, so a side call is charged first; a delete in flight left no orphan row.
* **Timeouts.** One overrun of `plugins.hook_callback_timeout` (30 s) silences that callback for 60 s
  for every session, so a dispatcher call has 20 s and the session lock 5 s. "Still running" is keyed
  on `tool_call_id`: a stand-in that reused ids across sessions lost hooks; provider ids do not repeat.
* **Redirects.** Text appended to a result makes it invalid JSON, and Hermes then reads a failed call
  as `ok`. As a first key the status stays `error`, and a 50,690-character result kept the redirect at
  its head. Results of `web_*`, `browser_*` and `mcp_*` are wrapped as untrusted after the hook runs.
* **Sessions with no end.** A gateway that dies in a turn fires no hook, and a client killed from
  outside (SIGTERM) left its turn running in the gateway for 20 minutes, so neither can be relied on
  to end a session. The fold therefore reads `state.db` itself, from the Hermes home the session
  ran under (a session's state keeps it, since `te fold` in a shell may be in another profile), and
  a session's quiet time is taken from its own hooks. With no row and no copy to read, a fold leaves
  the session pending for a week rather than marking it folded. A side call killed at its timeout
  got no `ended_at` a day later.
* **Compression** ran inside a turn (an auxiliary `compression` usage row) and kept the session's id;
  the code also has a path that continues in a child, tested offline only.
* **Install.** `hermes plugins install` scans what it fetched, and a source outside its catalog is
  refused on a single critical finding, with no override but `plugins.scan_on_install: false`. This
  repository gets 3 of 241, all in `experiments/`, the same from GitHub as from a local path; a
  high finding (the `rm -rf ~/.tokeneconomizer` in `plugin/README.md`) is refused too, unless forced.
  A tree of `tokeneconomizer/`, `plugin/hermes/` and `plugin/scripts/` with a `plugin.yaml` and a
  loader at its root scanned clean, installed, and ran a session through a real gateway; Hermes lists
  it once, so the manifest under `plugin/hermes/` is not a second plugin. `hermes plugins doctor`
  runs no such scan: it passes on the repository.
* **Tool pruning** is not offered. Config is per profile, project plugins are not loaded, and a
  portable Agent Plugin carries no hooks. `llm_request` middleware did remove a tool from the wire
  (20 to 19), and `sessions.tool_names` records each session's list, so it is a possible route.

**Hermes Agent 1.0.2 -- verified 2026-12-11**, the terminal UI only, from the source at its tag and
from a `hermes --tui` run with an isolated `HERMES_HOME` against the scripted endpoint the tests
use.

* A TUI session's row is `source` `local`, `created_source` `tui`, with the directory it was
  started in as `cwd`. `HERMES_TUI=1` and `display.interface: tui` start the same TUI
  (`hermes_cli/main.py`). The plugin follows `created_source` `tui` as it does `cli`.
* Hooks run as for the classic CLI: in a two-turn session the guard saw the first turn's three
  tool calls, and `/exit` folded it once, as one two-turn session.
* Closing a TUI session through the gateway fires `on_session_finalize`, then for `/new`
  `on_session_reset` with `old_session_id` (`gateway/session_viewer_close.py`). The TUI's sidecar
  (`tui_gateway/`) also fires `on_session_reset` with only the id of the session it opens or
  rebuilds (`tui_gateway/session_registry.py`), and finalizes that session when it closes.
* A TUI chat can be moved to another folder by the `desktop_project` tool at the end of a turn
  (`gateway/local_desktop_ui.py`), which a CLI chat cannot.

**Hermes Agent 1.0.3 -- Desktop, reported in #402, 2026-12-14**, against the real gateway over
WebSocket with a scripted local model on macOS (the Electron UI itself was not run):

* Desktop sessions' rows in `state.db` have `source` `gui` or `local`; both have
  `created_source` `desktop`. The plugin follows `created_source` `desktop` as it does `cli`.
* The same sidecar as the terminal UI's (`tui_gateway/session_registry.py`) fires
  `on_session_reset` with only the id of the session it opens or rebuilds; closing the session
  with `session.detach` finalizes it, then fires a reset naming it as `old_session_id`. Two
  two-turn conversations each folded once, with two prompts and two requests.
* A fact seeded in `injection.json` between the two conversations was in both system prompts
  of the second and in neither of the first.

**Grok Build 1.0.70 -- verified 2026-11-05**, from its docs (`user-guide/10-hooks.md`, `09-plugins.md`,
`14-headless-mode.md`) and from hook payloads and session files of live `grok -p` runs:

* **It runs Claude Code plugins**, `~/.claude/plugins` included, and their hooks (`security-guidance`
  and `explanatory-output-style` appeared in a session's hook log). So this plugin, installed for
  Claude Code, already ran inside grok sessions with no `--host` and was read as Claude Code. Every
  payload carries both spellings of each field (`hookEventName` = `post_tool_use` and
  `hook_event_name` = `PostToolUse`, `sessionId` / `session_id`, `toolResult` / `tool_response`,
  `transcriptPath` / `transcript_path`); `hookEventName`, which Claude Code never sends, and a
  `transcript_path` under `/.grok/sessions/` identify it. The hook environment adds
  `GROK_HOOK_EVENT` and `GROK_SESSION_ID`, which count only when the payload names no transcript
  (they are inherited by a Claude Code started from a grok shell).
* **Output channels, checked by injecting codewords and asking the model.** `SessionStart` reads
  only a top-level `systemMessage`, shown to the person; its `additionalContext` never reached the
  model. An allowing `UserPromptSubmit` hook's output is discarded. A `PostToolUse` (and
  `PostToolUseFailure`) `hookSpecificOutput.additionalContext` reaches the model, in a system
  reminder naming the hook, capped at 10,000 characters; it is stored in the session as a synthetic
  user message, so a resumed session has it. `systemMessage` is documented as shown only from
  `SessionStart`, so a notice on a tool event goes through the model too (`relays_notices`). The
  plugin therefore sets the start context aside at `SessionStart` and delivers it with the first
  tool result (`Grok.render`).
* **Turns.** One `grok -p` run fires `SessionStart` (source `new`), `UserPromptSubmit`, `PostToolUse`
  per call, `Stop` (reason `end_turn`), `SessionEnd`, then a second observe-only `Stop` (reason
  `shutdown`, no `promptId`) that the plugin ignores. `promptId` is on `UserPromptSubmit` and `Stop`
  only, so a turn stays open from the prompt to its `Stop`. `StopCancelled` (interrupt, declined
  permission, `--max-turns`) and `StopFailure` (API error) are not in the Claude hook file, since
  Claude Code's loader may reject event names it does not know (not checked); an interrupted turn
  is closed by the next prompt. A non-zero shell exit is a normal `PostToolUse`.
* **Tool results are tagged objects**: a shell result is `{type: "Bash", output: [byte values],
  output_for_prompt: "exit: N\n...", exit_code, timed_out, ...}`, `ReadFile`, `GrepSearch`
  (`exit_code` 1 for no match), `ListDir`, `SearchReplace` and `WebFetch` carry their text one level
  down. Past 128 KiB the value is a plain string. Tool names are grok's own (`run_terminal_command`,
  `read_file`, `search_replace`, `grep`, `list_dir`); `trace.grok_tool` maps them to the names the
  mechanisms read.
* **Session files.** `~/.grok/sessions/<url-encoded cwd>/<id>/updates.jsonl` is an ACP log
  (`user_message_chunk`, `tool_call`, `tool_call_update`, `turn_completed`); `usage.json` beside it
  holds the session's tokens. `inputTokens` includes the cached reads (40,650 = 10,442 fresh +
  30,208 cached) and `outputTokens` the reasoning tokens; `grok -p --output-format json` reports
  `input_tokens` without the cache.
* **Hook commands.** The Claude hook file's `"${CLAUDE_PLUGIN_ROOT}/scripts/te-hook"` runs through
  a shell (a double-quoted path holding `$`), with `CLAUDE_PLUGIN_ROOT` set as an alias of grok's
  own; grok's default timeout for an observe hook is 5 s, so `SessionStart`'s explicit 15 s matters.
* **Not exercised.** Plugin slash commands under grok, `grok plugin install` from this repository
  (the docs show `grok plugin install <name> --trust` for a marketplace plugin, and plugins off until
  enabled), and `--resume` delivery of the start context.
* **Side call, verified on 1.0.70.** With the side call's flags, the run's recorded tool list held
  only `read_file`, and a prompt asking it to create a file left none.

**Factory Droid 0.233.0 -- adapter built 2026-11-05, partially verified:**

* The hook contract is Claude-shaped (`session_id`, `transcript_path`, `cwd`,
  `hook_event_name`) with Droid's own tool names (`Execute`, `Script`, `Create`, `Edit`,
  `ApplyPatch`, ...). Factory's documentation names the same events this plugin registers --
  `SessionStart`, `UserPromptSubmit`, `PostToolUse`, `Stop`, `SessionEnd` -- and says a
  `SessionStart` hook's `hookSpecificOutput.additionalContext` is appended to the new session's
  context. Droid documents no `systemMessage` and no `PostToolUseFailure`.
* **Offline, tested here:** the session reader and the tool-name mapping; prompt counting
  (Droid's own `user_only` and `llm_only` messages and injected reminders are not prompts);
  folding a session and the history import; the `SessionStart` hook's own JSON, including an
  injected fact; usage and pricing; and the loop guard's redirect and notice paths on Droid
  payloads. `tests/test_droid.py` and `tests/test_live_hooks.py` cover each.
* **Session cost.** Droid's transcript carries no usage, but `<session id>.settings.json`
  beside it carries `tokenUsage` (`inputTokens`, `outputTokens`, `cacheCreationTokens`,
  `cacheReadTokens`, `thinkingTokens`, `factoryCredits`). Only `tokenUsage` is read;
  `inclusiveTokenUsage` also counts child sessions, which are folded on their own.
* **Tool results** are `tool_result` blocks with `is_error`, the same shape as Claude Code's
  log; the live `PostToolUse` `tool_response` shape varies by tool, so shell status is read from
  the text as on Claude Code (Droid reports no exit code field that the adapter relies on).
* **Tool pruning** is not available: the TUI has no persistent per-tool setting, and Factory
  issue #65 asks for one (`droid exec --only-tools` is exec-only).
* **Verified live on 2026-11-05:** a fact written by the hook reached a live Droid model. A new
  session (`bb18c4fc`) received the 793-character block as
  `hookSpecificOutput.additionalContext`, and the model repeated it verbatim. The hook output
  and the last hop are both observed.
* **Side call.** `droid exec` cannot run with no tool at all (`--only-tools ""` reads as no
  filter), so the call passes `--only-tools Read`. On 0.233.0, with the call's own flags,
  `--list-tools` reports `Read` as the only tool allowed (without it, the default read-only
  autonomy also allows `Execute`, the web tools and every MCP tool), and a live call asked to
  run shell commands, write a file and search the web called no tool and wrote nothing. The
  call also writes a session log of its own, so side calls stay off until `droid_sidecall` is
  on (or `TE_DROID_SIDECALL=1`).

**DeepSeek Harness (dsh) 0.2.2-rc.5 and 0.3.0-rc.2 -- adapter built 2026-11-24, verified live:**

* dsh's plugins are Cordis modules on its event bus, loaded from a profile's bundles. dsh also
  publishes a Claude Code hook bridge, `@deepseek-ai/dsh-hooks-claude-code` (0.0.1-rc.5, not
  installed with dsh), which cannot carry this plugin: by its README it sends no `SessionEnd`
  and no `prompt_id`, its `transcript_path` is dsh's Zstandard-compressed log or empty, and a
  hook's `systemMessage` is logged but not shown. `plugin/dsh/index.js` is a plain ES module
  that imports no dsh package (their peer
  ranges pin one exact version), mounted by one `insert` row in its bundle patch. It turns
  `agent/created` into `SessionStart`, the first `agent/pre-step` of a person's prompt into
  `UserPromptSubmit`, `tools/post-execute` into `PostToolUse`, `agent/status` idle into `Stop`,
  and `agent/disposed` (or the process's `exit`) into `SessionEnd`, each one call of
  `scripts/te-hook --host dsh`, one at a time per session. A headless run also ends there, not at
  its first idle: a settled subagent wakes the parent for more turns (dsh-headless waits on
  `whenIdle()` and then the subagent tree). `Stop` carries the `reason.kind` of the turn's
  `turn/end` event, and only `completed` is a normal end: a turn stopped with the stop button
  (`aborted`) is not recorded into the envelope. dsh does not await `agent/status` listeners, so
  a prompt can open the next turn while `Stop` runs; the plugin clears the turn key only if it is
  unchanged. Subagents (`header.origin` `subagent`, or a delegation depth) get no hooks.
* **Context.** The session-start manual is registered as a system-prompt section (`order`
  10150, after dsh's last own section, `WEB_SURFACE` at 10100, and before the persona suffix
  at 10200), which dsh evaluates on every assemble. The system prompt is assembled
  before `agent/pre-step`, so prompt-time context is added to that step as a user message with
  `source.kind` `tokeneconomizer`. A redirect is appended to the accepted tool result as a text
  block; a result another plugin blocked is left as it is.
* **Transcript.** dsh's session log is Zstandard-compressed, which the standard library cannot
  read, so the plugin records each event as dsh commits it (`session/event`, as dsh's own
  headless `--json` stream does) and appends what the fold reads of it to
  `<state>/dsh-sessions/<session id>.jsonl`: a person's prompts, the replies' text and tool calls
  with each step's usage and model (no timed stream, no reasoning), the usage of attempts that
  committed no message (`assistant/attempt`, from the stream's last `usage` chunk, as dsh's own
  headless accounting adds them), the tool results, and the model. A subagent's steps and
  attempts go to the export of the top-level session it belongs to, as `usage` records, and so
  does a compaction's summarizing request (`compaction/summary`, the one event that carries its
  usage).
  Compaction's replacement copies are skipped. A resumed session continues its file, and its
  prompts are counted from it, since dsh does not publish the restored events again.
  `tokeneconomizer/trace/dsh.py` reads the file, mapping tool names to Claude Code's (`bash`
  to `Bash`, `pwsh`, the shell tool on Windows, to `PowerShell`, `subagent` to `Task`,
  ...); an `apply_patch` call keeps its name, with the files its patch touches as `path` and
  `paths`, as the Codex reader writes it. A prompt is a user message whose source is `user`. A shell command
  that exits non-zero comes back as a result that is not an error, its text ending
  `[exit code: N]`; the reader counts a `bash` or `pwsh` call as failed when the result's first
  text block (the command's own output; a redirect is appended after it) ends with it on a line
  of its own, before any spill notice, where dsh's own parser (`parseExitStatus`) anchors it. Usage is the
  sum of every request's `TokenUsage`, whose counts are disjoint, also split by model (`by_model`);
  `reasoningTokens` is not added to output. DeepSeek's own model ids are priced from its price
  list (`pricing.MODEL_WEIGHTS`); any other is the labelled fallback. Nothing imports sessions from before the plugin.
* **Offline, tested here:** the reader, tool names, usage, the headless reply, the host, the side
  call's switch and patch, and, driving the plugin under node with a fake dsh, a fact folded from
  five sessions reaching the sixth session's section, a redirect reaching the tool result, and
  the plugin doing nothing for a subagent or under `TE_SIDECALL`; and the reader, the host and
  the plugin over an export recorded from a live 0.2.2-rc.5 session on Windows, trimmed
  (`tests/fixtures/dsh-0.2.2-rc.5-session.jsonl`); and the raw `session/event` payloads of a live
  0.3.0-rc.2 run with a subagent, trimmed and scrubbed, through `slimEvent` and the reader
  (`tests/fixtures/dsh-0.3.0-rc.2-events.jsonl`). `tests/test_dsh.py` and
  `tests/test_live_hooks.py` cover each.
* **Verified on 0.2.2-rc.5,** headless with no model key: `--dump-config` lists the plugin's row;
  a run fires all four events and the session is folded with one prompt; with a fact in place
  and `TE_MICROSKILLS=envfacts`, the fact is in the system message dsh builds, after its own
  sections.
* **Verified live on 2026-11-24,** in the web UI (`dsh web`) with a live model: a new session
  received the 154-character block at the end of its system message and the model ran the test
  command the fact names; each turn was recorded with its tool calls; both sessions were folded
  when the server exited and priced on the fallback. A session reopened after a restart is a
  resume: its turn keys continue from its saved prompts, and one that started without facts gets
  none (dsh replays the system message it saved). The third-party `dsh-tui` 0.2.19 speaks the
  pre-0.1.5 `/api` protocol and cannot connect to 0.2.x.
* **Verified live on 2026-12-01,** on Windows, headless and in the web UI, with DeepSeek V4.1
  Flash and low guard thresholds: a turn told to rerun one failing `pwsh` command was judged
  stuck through the side call, the redirect was appended to the tool result the model read
  next, and the still-stuck notice was printed on stderr (headless) and appended to a later
  result for the model to relay. The model read that request as text injected into a tool
  result and did not relay it in either surface; the web UI shows no plugin message. The web
  UI's stop button ended the turn within a second and aborted the running command; Ctrl+C
  ended a headless run with exit code 130, and the session was still folded (`exit`). A side
  call with the overlay and `--permission-mode read-only` answered, and the model reported no
  write tool and a read-only file policy.
* **Verified live on 0.3.0-rc.2, 2026-12-17,** headless on Windows with DeepSeek V4.1 Flash: a
  turn ran a failing `pwsh` command and a subagent that read a file, and the parent took two more
  steps after the subagent settled. The session was folded once, at `agent/disposed`, its one
  turn closed by `Stop` with `completed`; the export held the parent's five steps and the
  subagent's four as `usage` records, all priced under one model. Those raw `session/event`
  payloads are the 0.3.0-rc.2 fixture.
* **Side call.** `dsh --profile headless --patch <overlay> --permission-mode read-only --json -`,
  the prompt on stdin, the overlay turning off every tool row (shell, files, search, skills,
  subagents, web, MCP resources and the rest) and the first-prompt session title, which makes a
  model request of its own; all 19 ids match the rows `--dump-config` lists on 0.2.2-rc.5. The
  base profile's `read-only` preset keeps a tool that is still mounted (an MCP server row the
  person added) from writing. A `provider/model` setting is split at the first slash, since a
  model id can hold its own (`magpie/opencode-go/deepseek-v4.1-flash`). It stays off unless
  `TE_DSH_SIDECALL=1`.
* **Tool pruning** is not available yet.

## 4. State and privacy

All state is local, under `$TOKENECONOMIZER_HOME` (default `~/.tokeneconomizer`), one directory
per repository and host: the mechanisms' own state, `ledger.jsonl` (one priced record per
session), `events.jsonl` (every injection, redirect and still-stuck notice), and per-session guard state.
Uninstalling the plugin leaves this directory; delete it to forget. `te repos` lists what it
holds.

Which repository a session belongs to (`plugin/paths.py`, `plugin/repos.py`):

* **One key per repository.** A checkout with an `origin` remote is identified by the remote, so
  every clone, worktree and re-clone shares what was learned, whatever its folder is called; one
  without a remote by its main checkout's path (its worktrees share it); a directory outside any
  checkout by itself. A `.git` counts only as git counts it -- a directory holding `HEAD`, or a
  `gitdir:` file naming one that exists -- and the walk up from a session's directory stops at
  the home directory, so a versioned (or stray, empty) `~/.git` is the repository of sessions
  started in `~` and of nothing below it. `GIT_CEILING_DIRECTORIES` is honoured as git does.
  `$TOKENECONOMIZER_REPO`, when set, is the repository's remote URL where git names none: a
  session in a directory without git metadata (an export of a checkout in a container, a new
  folder per run), or in a checkout without an `origin`, is keyed as a clone of that remote and
  shares what was learned there. A checkout's own `origin` wins.
* **One repository per session.** A hook's `cwd` is where the agent is now (Claude Code's
  follows its `cd`), so the first hook of a session pins it (`sessions/<host>/<id>.json`) and
  every later hook, and the fold it hands off, uses the repository it started in -- where the
  agent files its own session log. `te status` run inside a session says so when the two differ.
  With `microskills_repo_scope` on (Claude Code only; off by default), micro-skills are the one
  exception: the fold reads the directory each call ran in (`plugin/scoped_facts.py`), and a
  call in another checkout teaches that repository's micro-skills, if `envfacts` is on there,
  instead of the launch repository's. Those facts are injected only in sessions started in that
  repository; a call in a folder outside the launch checkout that is not itself a checkout
  teaches nothing. An import that finds another repository's micro-skills busy goes on without
  that repository's share of the session and notes it in `errors.log`.
  With `toolprune_repo_scope` on (Claude Code only; off by default), tool-pruning evidence also
  follows each call's repository. A repository with calls gets one session and one prompt of
  evidence, so the whole session's prompt count is not repeated across repositories. A fold
  started elsewhere stores another repository's proposal but does not write or restore that
  checkout's deny list; a later fold started there can apply it under the usual `toolprune=auto`
  quiet-period rules.
* **Deny lists stay per checkout.** The clones of a repository share its evidence and proposal,
  but each has its own settings file, so `untool_applied.json` records per file what was added,
  and what the person gave back with `restore`: `toolprune: auto`, the default, never applies that
  again (an explicit `toolprune apply NAME` does), as the evidence would keep proposing it.
* **State from earlier keys is carried over.** Up to 0.1.0 a checkout's folder name was part of
  the key, any `.git` entry made a checkout, and a session was recorded wherever the agent was.
  The first time a checkout is seen (`index.json`) the state under its earlier keys is sent
  where it belongs, and once after an upgrade a background `te repos migrate` does the same for
  every directory: each recorded session goes to the repository the first directory in its log
  resolves to now, sessions whose directory is gone stay put, and a directory none of whose
  sessions resolves to it any more is merged whole -- its learned state too, if it learned from
  more sessions than the destination. Learned state is not additive, so the other side's
  sessions are folded again from their logs where those still exist; a session folded under two
  keys counts once, at its later fold. Nothing is deleted: a merged directory moves to
  `merged/`, displaced learned state to `premerge-*`. `te repos merge KEY [INTO]` joins two by
  hand, for state whose checkouts are gone.

Besides the logs of the sessions whose hooks it sees, the plugin reads the agent's own logs
once per repository, for the import of its earlier sessions (with `history_import` on, or `te
history import`; off by default):
the head of each log under `~/.claude/projects/` (or `CLAUDE_CONFIG_DIR`, and `history_dirs`), to
tell which are the repository's, and those in full. On Droid it reads `~/.factory/sessions/`, and
on Pi `~/.pi/agent/sessions/` (or `PI_CODING_AGENT_DIR`) and `~/.omp/agent/sessions/`, the same
way.

The state directory, like the agents' own session logs it is derived from, is private to you:
the plugin creates it `0700` and its files `0600`, and tightens a looser one it finds.

The plugin reads most agents' session logs where they are. Hermes's, opencode's and dsh's have to
be exported beside the state: opencode's export is the conversation as it stands; Hermes's holds
the columns the fold reads, tool calls and results among them, with each prompt a placeholder and
the model's replies left out, so a prompt's words stay in Hermes's own database; dsh's keeps the
prompts, the replies' text, every tool call and every tool result, but not the model's reasoning.
A tool's arguments and results are kept, and can repeat what a person wrote.

Nothing leaves the machine but the model calls of the loop guard (its judge and nudge writer, on
by default with the guard), of micro-skills (its proposer, when it is on), and, only when you run
it, of `toolprune measure` on Claude Code; and feedback, only when the person chooses to share it
(below). Those calls send
**digests** — command templates, edited file basenames, error lines with paths and numbers
masked, never file contents — through your own agent CLI (`claude -p` / `codex exec` /
`copilot -p` / `pi -p` / `opencode run` / `grok -p` / `hermes chat` / `droid exec` / `dsh --profile headless`, the last two only with
`droid_sidecall` on or `TE_DSH_SIDECALL=1`), billed where your session is. The proposer keeps the digests of the last eight
sessions with its state, raw commands and output capped, so that each run sees more than the
session that just ended. Sessions imported from Claude Code's history call no model, but their
digests join that window, so the proposer's next call can include digests of sessions from
before the plugin.

Feedback is sent only after the person chose **Share** in answer to the plugin's question, which
shows the summary in full, or ran `te feedback --send` themselves: `te feedback --send` posts the
summary, their answer to "Is TokenEconomizer genuinely useful?" and their comment, if any, to the
project's Google Form, as the form's own page would (`plugin/feedback.py`). The summary is
counts only, from the repository's ledger and state: no repository name, path, command, fact
text, tool name or session id. The comment reaches the command on standard input, never on its
command line. The plugin asks at most three times in all, never in a headless run, a subagent or
`shadow`, and never once `feedback=off`; where the model asks (Claude Code, Codex, the Copilot
CLI, Grok Build), the agent's own approval of the command comes before anything is sent.
Without `--send`, `te feedback` sends nothing: it prints a link to the form with everything
filled in.

The deny-list writer adds and removes only deny rules it recorded adding, never one you wrote, and
adds a `settings.local.json` it creates to `.git/info/exclude`. A repository decides what its
`.claude`, `.codex` and `.github` paths are, so the writer refuses one that is, or goes through,
a symlink leading out of the repository, and refuses to edit a settings file that does not
parse rather than write over it. Its temporary file is created anew, never written through what
sat at that name, and (except on Windows) the settings file is read without following a symlink.
The detached `te` a hook starts runs in the repository but imports only the plugin's own code,
never a module the repository carries, whatever `PYTHONPATH` it inherits.

A learned fact is text injected into your agent's context, derived from your sessions' command
output — which a repository controls. The free layer only fills fixed templates with observed
command forms and hosts, and lints out completion advice; the proposer's facts are
open-vocabulary. On a repository you do not trust, leave micro-skills off (the default) or use
`microskills=envfacts`, and read what it learned with `te microskills`.

## 5. Known limitations

* **Copilot CLI** — the real-model checks used one model (Claude Haiku 4.5, over BYOK). A
  per-tool deny list waits on Copilot gaining a persistent per-tool filter.
* **The loop guard, live** — both rungs have run on a provoked loop on every agent (2026-10-21),
  not on a real spiral, and whether a nudge changes a looping model's course is not established
  (on Pi one run stopped after it, another went on). The rule counts edits and repeated
  failures, not understanding, so with a small learned envelope it could fire on a turn that had
  already found its cause and was working around it; since 2026-10-25 the judge decides every
  redirect but the backstop's, which still counts.
* **Pi** — tool pruning is not planned there, since Pi declares only four tools by default.
* **Cursor Agent (experimental)** — hook event mapping follows Cursor's published hook schemas.
  Cursor 3.24.9 loaded the local plugin. Verified on `cursor-agent` 2026.11.05 (macOS) with
  `cursor-agent --trust -p`: `sessionStart`, `postToolUse`, `afterShellExecution` and `sessionEnd`
  are delivered; `beforeSubmitPrompt` and `stop` are not (registered, never fired), and
  `postToolUseFailure` was not exercised. An `additional_context` reply to both `sessionStart` and
  `postToolUse` reaches the model. `transcript_path` is null on `sessionStart` and the first
  `postToolUse`, then Cursor's own log. Without `beforeSubmitPrompt` the first tool call opens the
  turn, the prompt count is read from the user rows of Cursor's own transcript, and a `sessionEnd`
  reporting `completed` closes the open turn as normal. The interactive TUI has not been tested.
  Cursor's transcript format is undocumented, and its hook payloads do not expose
  session token usage (the `-p` JSON result has it; hooks never see it). The adapter records prompt and tool events for learning and loop detection;
  session and side-call costs are reported as unavailable. Tool pruning is not implemented for
  Cursor. macOS and Linux only: Windows Cursor runs hooks through PowerShell, and the launcher
  is a POSIX shell script.
* **opencode (experimental)** — verified on 1.19.5, 2.2.0 and 2.2.5 (CI), not in the 2.x
  terminal UI. On 2.x the loop guard's notices go to the server's stderr because plugins cannot
  toast there; opencode has no deny-list settings file, so tool pruning does not apply (as on
  Pi), and a TUI quit is noticed by the plugin itself: a session quiet for `fold.STALE_S`
  (600 s; `TE_OPENCODE_QUIET_MS` overrides it) is handed over without waiting for a next start.
* **Grok Build (experimental)** — micro-skills and the loop guard, on 1.0.70. No tool pruning. The
  start context reaches the model only with the session's first tool call (a session with none
  never gets it), and the ledger counts it as injected from `SessionStart`. A turn interrupted
  with Ctrl+C is closed by the next prompt, not by an event. Side calls leave a session under
  `~/.grok/sessions/`; xAI models are priced on the fallback curve.
* **Hermes Agent** (experimental): micro-skills and the loop guard, on the classic CLI, the terminal
  UI, Desktop, one-shot runs, gateway sessions and `cron`, and `/te` where Hermes has `register_command`;
  verified with a scripted model and one free real model. Its limits are listed in
  `plugin/README.md`.
* **Antigravity CLI (`agy`, experimental)** — micro-skills' LLM-free facts, tested against
  `agy` 1.5.1 and 1.5.2 on Windows 11, macOS, and Linux, using its installed hook documentation;
  tool pruning is not implemented. The plugin makes no model call through `agy`, which has no
  option that runs a prompt with every tool off (`sidecall.NO_SIDE_CALLS`), so the paid proposer
  and the loop guard's judge never run. What was captured live: hooks come from a `hooks.json` at
  the plugin root, invoking `./scripts/te-hook` on macOS/Linux and native batch launcher
  `scripts\te-hook.cmd` on Windows, with camelCase payloads that name no event (the hook file's
  command does, `--event`) and leave out a zero (`invocationNum` 0, the first model call of a
  prompt). A `PreToolUse` hook that prints `{}` makes agy deny the tool, so none is registered;
  `PostToolUse` carries no tool result and a matcher `"*"` never matches, so the results are read
  from the conversation's `transcript_full.jsonl` at the next `PreInvocation` and at `Stop`, where
  every result of the previous model call is already written (`trace/antigravity.py`). The reader
  also takes `write_file` and `edit_file` (with `Path`), the names reported from Antigravity
  Desktop's transcripts, as Write and Edit; the plugin has not been run with Antigravity Desktop.
  There is no
  prompt event and no `SessionEnd`: a prompt is the `PreInvocation` with `invocationNum` 0, and a
  conversation is folded by the next session start in its repository once its transcript has been
  quiet for ten minutes. Context goes back as `injectSteps`: a persistent `systemMessage` at
  `SessionStart`, an `ephemeralMessage` (dropped after the turn) at `PreInvocation`. Calls a subagent
  makes are not in the transcript and are not seen. Transcript token fields are absent from older
  agy versions (unknown, not zero), and the transcript names no model, so session cost is priced
  on the ledger's labelled fallback. Works across Windows, macOS, and Linux (tested on `agy` 1.5.1
  and 1.5.2 on Windows 11, macOS, and Linux; on Windows, terminal commands run through the plugin's
  `scripts\te.cmd`, in the repository).
* **Factory Droid (experimental)** — micro-skills, the loop guard and session cost, on 0.233.0
  (macOS). No tool pruning: the TUI has no persistent per-tool setting (Factory issue #65). Side
  calls are off until `droid_sidecall` is on; see `docs/DROID.md`.
* **DeepSeek Harness (experimental)** — micro-skills, the loop guard and session cost, on dsh
  0.2.2-rc.5 (macOS and Windows, headless and in the web UI) and 0.3.0-rc.2 (Windows, headless).
  No tool pruning and no history import. Side calls are off
  unless `TE_DSH_SIDECALL=1`.
* **Known gaps:**
  * `codex exec` prints no hook messages, so a headless Codex run shows no notice; `te status`
    counts it afterwards. On Claude Code the notice reaches the conversation and `claude -p`'s
    output only because the model repeats it, which a model may word differently or leave out;
    the detailed transcript (Ctrl+O) always has it.
  * A turn that ran no recognised verification counts as ended green, so a failed turn without
    one can enter the envelope and loosen the guard for every later turn.
  * Test runs launched from a script are not recognised as verification.
  * `refresh-catalog` is manual, once per machine and agent; until it runs, evidence pruning
    sees only the tools sessions used (plus, on Claude Code, the deferred ones). Running it at
    an agent's first session on a machine would close that gap.
* Windows beyond Claude Code (Codex, the Copilot CLI and Pi there are untested; Copilot's `-p` is
  not told apart, having no `ps`), Python 3.9, and compressed Codex rollouts (`.zst`).
* Transcript formats are internal to each agent and change between versions; the readers are
  pinned by tests against the shapes observed on the versions above.
