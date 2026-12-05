---
name: te-microskills
description: >-
  Inspect repository facts recorded by TokenEconomizer and explain their current
  state, or forget and restore facts at the user's request. Use when asked what
  the plugin has learned or injects.
---

# Inspect Antigravity repository facts

Run `te microskills` for the current workspace using the same platform-specific
launcher procedure in `/te-status`. Use the workspace root as `--cwd` and set
`--host antigravity`.

Summarize which facts are injected, still forming, or forgotten. If the output
says micro-skills are off, explain that this is the current configuration; do
not enable them unless the user asks. Never treat a fact as verified just
because it appears in the learned-facts list.

If the user explicitly asks to forget or restore a fact, use only its exact ID
from the displayed list with `te microskills forget ID` or
`te microskills unforget ID`, respectively. Do not infer IDs or forget facts
without that request. Run `te microskills` again to confirm the resulting
state.
