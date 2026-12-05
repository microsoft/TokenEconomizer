---
name: te-config
description: >-
  Review or change TokenEconomizer settings for the current repository. Use
  when the user asks to inspect, enable, disable, or tune a supported setting.
  Do not use for general Antigravity settings.
---

# Review or change Antigravity TokenEconomizer settings

Use the platform-specific launcher procedure in `/te-status`, from the
workspace root, with `--host antigravity`.

First run `te config show` and report the current values. For a requested
change, use `te config set KEY=VALUE` with the user's requested value and the
same workspace path. Make repository-scoped changes only; do not use
`--global` unless the user explicitly asks for a global setting. Confirm the
result by running `te config show` again.

Do not silently enable model-backed behavior. Antigravity does not support
TokenEconomizer's tool-pruning mechanism or model-backed side calls. If the
requested setting is unavailable on this host, explain that instead of
pretending it took effect.
