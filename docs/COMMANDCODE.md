# Command Code (experimental)

This adapter uses the documented [Command Code hooks](https://commandcode.ai/docs/hooks)
and the existing TokenEconomizer controller. Requires Python 3.10+ and a POSIX shell
(macOS/Linux). No live Command Code version has been verified yet.

## Install

Clone the repository and keep the clone in place. In
`~/.commandcode/settings.json` (or a project's `.commandcode/settings.json`),
merge the following event definitions into the existing `hooks` object. Preserve
any other handlers and settings. Replace `/absolute/path/TokenEconomizer` with
your actual clone path.

```json
{
  "hooks": {
    "SessionStart": [{"hooks": [{"type": "command", "command": "python3 '/absolute/path/TokenEconomizer/plugin/scripts/te_bootstrap.py' hook --host commandcode", "timeout": 30}]}],
    "PostToolUse": [{"hooks": [{"type": "command", "command": "python3 '/absolute/path/TokenEconomizer/plugin/scripts/te_bootstrap.py' hook --host commandcode", "timeout": 30}]}],
    "Stop": [{"hooks": [{"type": "command", "command": "python3 '/absolute/path/TokenEconomizer/plugin/scripts/te_bootstrap.py' hook --host commandcode", "timeout": 30}]}]
  }
}
```

Restart `cmd`, work in a repository, and from that repository run:

```sh
python3 /absolute/path/TokenEconomizer/plugin/scripts/te_bootstrap.py cli --host commandcode status
python3 /absolute/path/TokenEconomizer/plugin/scripts/te_bootstrap.py cli --host commandcode config set microskills=envfacts
```

## Scope and limitations

- SessionStart can inject previously learned facts; PostToolUse supplies tool observations
  and can carry a rule-based redirect; Stop closes the current turn, never the session.
- With no documented SessionEnd hook, the normal stale-session folding heuristic is used.
  A long-idle session may fold before it resumes, and later work in that session is not
  learned again.
- The adapter keeps bounded tool results and normalized arguments locally in
  `~/.tokeneconomizer/commandcode-sessions/` until folding. It does not copy full native
  transcripts, file-write contents, or credentials from the environment.
- No paid side calls through Command Code, tool pruning, native history import, token/cost
  reporting or exact prompt counts. Existing optional local model settings remain applicable.
- The documented tool response is text: an explicit exit code is used when available,
  otherwise the existing failure markers decide. Subagent calls may be indistinguishable;
  interrupted turns without Stop may be combined. Plan mode skips hooks.
- Hooks never return a block/deny/stop decision. Remove the three added handlers to uninstall.

The tests use synthetic documented hook payloads. A live smoke test and a full regression
run are required before declaring the integration stable.
