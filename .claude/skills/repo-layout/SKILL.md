---
name: repo-layout
description: Where each part of TokenEconomizer lives (package modules, plugin directory, per-agent manifests and hooks, experiments, build script). Use when adding a file, looking for where an agent, hook, slash command or skill is wired, or touching plugin/ or experiments/.
---

- `tokeneconomizer/` — the one Python package, standard library only
  - `microskills/` — learn repository facts from finished sessions; render the injected block
  - `toolprune/` — unused-tool evidence and the deny-list proposal; Codex capability packages
  - `loopguard/` — the per-call failure-loop guard and its per-repository envelope
  - `trace/` — each agent's session-log format (Claude Code, Codex, Copilot CLI, Pi, opencode,
    Cursor, Grok Build, Hermes Agent, Antigravity CLI, Factory Droid, dsh)
  - `plugin/` — the runtime: hook dispatch, per-repository state, settings, the `te` CLI
  - `config.py`, `ledger.py`, `pricing.py`, `domain.py`, `stage.py` — shared by all three
- `plugin/` — the installable plugin directory: manifests per agent, hook files, launchers
  (`scripts/te`, `scripts/te-hook`), slash commands (`slash-commands/`, named in the Claude Code
  and Copilot manifests, since Codex would turn a `commands/` folder into duplicate skills), Codex
  skills (`codex-skills/`, Codex having no plugin slash commands), the Pi extension, the opencode
  plugin (`opencode/`, one file whose default export serves 1.x via `server` and 2.x via
  `setup`), the Hermes plugin, and the Droid manifest (`plugin/.factory-plugin/`, with
  `plugin/hooks/droid-hooks.json`), and the dsh plugin (`dsh/`, a plain ES module mounted by its
  bundle patch); `lib/` links the package
- `experiments/` — benchmark-only: `te_bench/` (adapters, arms, facade, benchmark-only
  controllers), `te_harness/` (Docker runners), `scripts/`, `workloads/`, its own `tests/`;
  its `README.md` is the run book
- `package.json` — the repository as a Pi package (`pi install git:github.com/…`); it names
  the same extension as `plugin/package.json`, which a test pins
- `scripts/build_plugin.py` — a self-contained plugin bundle for marketplace installs
- `tests/` — offline tests for the package and the plugin
