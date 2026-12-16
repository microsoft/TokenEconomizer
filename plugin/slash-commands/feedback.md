---
description: Tell the TokenEconomizer authors how it went - a short form, pre-filled with a summary of what the plugin did here
argument-hint: "[yes | somewhat | no | cant-tell]"
---
The arguments I typed after the command are: "$ARGUMENTS".

1. If they are `yes`, `somewhat`, `no` or `cant-tell`, that is my answer. Otherwise ask me "Is TokenEconomizer genuinely useful?" with the choices Yes, Somewhat, No and Can't tell yet (as a multiple-choice question, if you have a tool for one), and wait for my answer. If I would rather not say, go on without one.
2. Run the command for this shell, with ANSWER replaced by `yes`, `somewhat`, `no` or `cant-tell` for my answer; with no answer, leave out `--useful ANSWER`.
3. Show me its output verbatim in a code block, the link included, and nothing else. Do not summarize this conversation, read session logs, or add anything to the summary or the form: what else I want to say, I write in the form myself.

In Copilot CLI on Windows, use the PowerShell tool:

```powershell
$root = if ($env:TOKENECONOMIZER_HOME) { $env:TOKENECONOMIZER_HOME } else { Join-Path $HOME '.tokeneconomizer' }
$meta = Join-Path $root 'bin\te.json'
$OutputEncoding = [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding
if (Test-Path -LiteralPath $meta) {
  $launcher = Get-Content -LiteralPath $meta -Raw -ErrorAction Stop | ConvertFrom-Json
  & $launcher.python -X utf8 $launcher.bootstrap cli --host copilot --cwd (Get-Location).Path feedback --useful ANSWER
} elseif ($env:COPILOT_PLUGIN_ROOT -and (Test-Path -LiteralPath (Join-Path $env:COPILOT_PLUGIN_ROOT 'scripts\te_bootstrap.py'))) {
  $py = if ($env:TE_PYTHON) { $env:TE_PYTHON } else { 'python' }
  & $py -X utf8 (Join-Path $env:COPILOT_PLUGIN_ROOT 'scripts\te_bootstrap.py') cli --host copilot --cwd (Get-Location).Path feedback --useful ANSWER
} else {
  $err = Join-Path $root 'errors.log'
  $detail = if (Test-Path -LiteralPath $err) { (Get-Content -LiteralPath $err -Tail 3) -join "`n" } else { "start a new chat session or install from a local clone / bundle so the hook writes $meta" }
  [Console]::Error.WriteLine("TokenEconomizer is not initialized yet ($meta missing): $detail")
  cmd /c exit 1
}
```

Otherwise, run this command with the Bash tool:

```
te="${CLAUDE_PLUGIN_ROOT}/scripts/te"; [ -x "$te" ] || te="${TOKENECONOMIZER_HOME:-$HOME/.tokeneconomizer}/bin/te"; "$te" --cwd "$(pwd)" feedback --useful ANSWER
```

The command sends nothing: it prints a summary of what the plugin did (counts only) and a link to the form with it filled in, and opens the link in my browser when it can. I submit the form, or not.
