---
description: Tell the TokenEconomizer authors how it went - three quick questions, sent with a summary of what the plugin did here if you choose Share
argument-hint: "[yes | somewhat | no | cant-tell]"
---
The arguments I typed after the command are: "$ARGUMENTS".

1. Unless they are `yes`, `somewhat`, `no` or `cant-tell` (then that is my answer to the second question, and you ask only the other two), ask me these three questions in one go, with your tool for multiple-choice questions if you have one, worded exactly:
   - "Share a summary of what TokenEconomizer did in this repository (counts only: no names, paths, commands or facts), with your answers below, with its authors?" Options: Share, Not now, Don't ask again.
   - "Is TokenEconomizer genuinely useful?" Options: Yes, Somewhat, No, Can't tell yet.
   - "Anything you'd like to tell the authors? (e.g. what kind of workflow you use the plugin for)" Options: No comment, Write one (I type it as my own answer).
2. By my answer to the first question:
   - Share: run the command for this shell, with ANSWER replaced by `yes`, `somewhat`, `no` or `cant-tell` for my answer to the second. Only if I typed a comment, give it to the command on standard input with `--comment-stdin`: in Bash, end the command with ` --comment-stdin <<'TE_FEEDBACK_COMMENT_END'`, then my comment exactly as typed, then a line `TE_FEEDBACK_COMMENT_END`; in PowerShell, put `@'`, my comment, and `'@ |` on the lines before the command, and add ` --comment-stdin` to its end.
   - Don't ask again: run the same command with `config set feedback=off --global` in place of `feedback --send --useful ANSWER`.
   - Not now: run nothing.
3. Show me the command's output verbatim in a code block, and nothing else. Do not summarize this conversation, read session logs, or add anything to the summary or my answers.

In Copilot CLI on Windows, use the PowerShell tool:

```powershell
$root = if ($env:TOKENECONOMIZER_HOME) { $env:TOKENECONOMIZER_HOME } else { Join-Path $HOME '.tokeneconomizer' }
$meta = Join-Path $root 'bin\te.json'
$OutputEncoding = [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding
if (Test-Path -LiteralPath $meta) {
  $launcher = Get-Content -LiteralPath $meta -Raw -ErrorAction Stop | ConvertFrom-Json
  & $launcher.python -X utf8 $launcher.bootstrap cli --host copilot --cwd (Get-Location).Path feedback --send --useful ANSWER
} elseif ($env:COPILOT_PLUGIN_ROOT -and (Test-Path -LiteralPath (Join-Path $env:COPILOT_PLUGIN_ROOT 'scripts\te_bootstrap.py'))) {
  $py = if ($env:TE_PYTHON) { $env:TE_PYTHON } else { 'python' }
  & $py -X utf8 (Join-Path $env:COPILOT_PLUGIN_ROOT 'scripts\te_bootstrap.py') cli --host copilot --cwd (Get-Location).Path feedback --send --useful ANSWER
} else {
  $err = Join-Path $root 'errors.log'
  $detail = if (Test-Path -LiteralPath $err) { (Get-Content -LiteralPath $err -Tail 3) -join "`n" } else { "start a new chat session or install from a local clone / bundle so the hook writes $meta" }
  [Console]::Error.WriteLine("TokenEconomizer is not initialized yet ($meta missing): $detail")
  cmd /c exit 1
}
```

Otherwise, run this command with the Bash tool:

```
te="${CLAUDE_PLUGIN_ROOT}/scripts/te"; [ -x "$te" ] || te="${TOKENECONOMIZER_HOME:-$HOME/.tokeneconomizer}/bin/te"; "$te" --cwd "$(pwd)" feedback --send --useful ANSWER
```

The command sends the summary and my answers to the authors' form only because I chose Share; if sending fails, it prints a link to the form with them filled in instead.
