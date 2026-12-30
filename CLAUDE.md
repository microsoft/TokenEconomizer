# TokenEconomizer

A plugin for Claude Code, Codex, the Copilot CLI and Pi (experimentally opencode, Cursor, Grok Build,
Hermes Agent, the Antigravity CLI, Factory Droid and DeepSeek Harness) that reads finished sessions and changes what
later sessions in the same repository pay for: micro-skills, tool pruning, and a loop guard.
See `README.md` for the overview, `docs/PLUGIN.md` for the design, `docs/ARCHITECTURE.md` for how
the package fits together. Situational rules live in `.claude/skills/` (repo-layout,
readme-results, plugin-text, model-tests).

## Always
- Standard library only, Python >= 3.10. A hook must start fast and fail open: any exception in
  a hook becomes `{}` and a line in `~/.tokeneconomizer/errors.log`.
- The mechanisms (`microskills`, `toolprune`, `loopguard`, `trace`) never import
  `tokeneconomizer.plugin`; nothing under `tokeneconomizer/` imports `experiments/`
  (pinned by `tests/test_plugin_package.py`).
- On-disk state names (`injection.json`, `untool.json`, `envelope.json`, event kinds) are a
  compatibility surface; never rename them. Settings keep earlier names as aliases
  (`tokeneconomizer/plugin/config.py`); write new code against the current names.
- No run outputs in git (see the readme-results skill for the one exception).
- Tests: `python -m pytest tests experiments/tests`.
