---
name: "feedback"
description: >
  Open TokenEconomizer's short feedback form, pre-filled with a summary of what the plugin did in this repository (counts only). Use when the user wants to give feedback on TokenEconomizer, or answers its ask for feedback.
---

# TokenEconomizer: feedback

First, unless the user already said, ask them "Is TokenEconomizer genuinely useful?" with the choices Yes, Somewhat, No and Can't tell yet, and wait for the answer. Then run the block for your shell from the repository root, with ANSWER replaced by `yes`, `somewhat`, `no` or `cant-tell`; if they would rather not say, leave out `--useful ANSWER`.

## Windows PowerShell

The extensionless `te` file is a shell script. Use the Python launcher recorded by the hook.

```powershell
$root = if ($env:TOKENECONOMIZER_HOME) { $env:TOKENECONOMIZER_HOME } else { Join-Path $HOME '.tokeneconomizer' }
$meta = Join-Path $root 'bin\te.json'
if (-not (Test-Path -LiteralPath $meta -PathType Leaf)) {
    throw "Missing $meta. Start a new Codex session in this repository to initialize TokenEconomizer."
}
$launcher = Get-Content -LiteralPath $meta -Encoding UTF8 -Raw -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
& $launcher.python -X utf8 $launcher.bootstrap cli --host codex --cwd (Get-Location).Path feedback --useful ANSWER
```

## Bash or sh

```sh
"${TOKENECONOMIZER_HOME:-$HOME/.tokeneconomizer}/bin/te" --host codex --cwd "$(pwd)" feedback --useful ANSWER
```

Show the output verbatim in a code block, the link included, and add nothing. Do not summarize the conversation, read session logs, or add to the summary or the form: the user writes anything else in the form.

The command sends nothing and makes no model call: it prints the summary and a link to the form with it filled in, opens the link in the user's browser when it can, and records under `~/.tokeneconomizer` that feedback was asked for, so the plugin stops asking. That state is outside the workspace, which the sandbox keeps read-only, and opening a browser leaves the sandbox too: run the command with `sandbox_permissions` set to `"require_escalated"` and a one-line `justification`, so that Codex asks the user to approve it. If it reports that the launcher does not exist, the plugin has not run in a session yet: ask the user to start a new Codex session in this repository first.
