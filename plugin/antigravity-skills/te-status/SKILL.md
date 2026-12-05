---
name: te-status
description: >-
  Inspect TokenEconomizer configuration and recorded activity for the current
  repository. Use when asked for status, settings, diagnostics, or available
  features. Do not use to change configuration.
---

# Inspect TokenEconomizer in Antigravity

Run the command for the user's shell from the workspace root. Prefer the global
plugin install; use the workspace plugin path if the global launcher is absent.

## Bash

```sh
plugin="${TOKENECONOMIZER_PLUGIN_ROOT:-$HOME/.gemini/config/plugins/tokeneconomizer}"
if [ ! -x "$plugin/scripts/te" ]; then
  plugin="$PWD/.agents/plugins/tokeneconomizer"
fi
if [ ! -x "$plugin/scripts/te" ]; then
  printf '%s\n' "TokenEconomizer launcher not found; check the Antigravity plugin installation." >&2
  exit 1
fi
"$plugin/scripts/te" --host antigravity --cwd "$PWD" status --json
```

## PowerShell

```powershell
$plugin = if ($env:TOKENECONOMIZER_PLUGIN_ROOT) {
    $env:TOKENECONOMIZER_PLUGIN_ROOT
} else {
    Join-Path $HOME '.gemini\config\plugins\tokeneconomizer'
}
$launcher = Join-Path $plugin 'scripts\te.cmd'
if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) {
    $plugin = Join-Path (Get-Location).Path '.agents\plugins\tokeneconomizer'
    $launcher = Join-Path $plugin 'scripts\te.cmd'
}
if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) {
    throw 'TokenEconomizer launcher not found; check the Antigravity plugin installation.'
}
& $launcher --host antigravity --cwd (Get-Location).Path status --json
if ($LASTEXITCODE -ne 0) { throw "TokenEconomizer exited with code $LASTEXITCODE." }
```

Summarize the output without inferring savings or claiming that an unverified IDE
hook ran. Explain any warnings and distinguish unsupported Antigravity features.
