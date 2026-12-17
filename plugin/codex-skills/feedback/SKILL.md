---
name: "feedback"
description: >
  Ask the user three quick questions for TokenEconomizer's authors and, if they choose Share, send them with a counts-only summary of what the plugin did in this repository. Use when the user asks to give feedback on TokenEconomizer.
---

# TokenEconomizer: feedback

1. Unless the user already said whether TokenEconomizer is useful (then ask only the other two), ask them these three questions in one message, worded exactly, and wait for the answers:
   - "Share a summary of what TokenEconomizer did in this repository (counts only: no names, paths, commands or facts), with your answers below, with its authors?" Share, Not now, or Don't ask again.
   - "Is TokenEconomizer genuinely useful?" Yes, Somewhat, No, or Can't tell yet.
   - "Anything you'd like to tell the authors? (e.g. what kind of workflow you use the plugin for)" (optional)
2. By the answer to the first question:
   - Share: run the block for your shell from the repository root, with ANSWER replaced by `yes`, `somewhat`, `no` or `cant-tell`. Only if the user gave a comment, pass it on standard input with `--comment-stdin`: in sh, end the command with ` --comment-stdin <<'TE_FEEDBACK_COMMENT_END'`, then the comment exactly as given, then a line `TE_FEEDBACK_COMMENT_END`; in PowerShell, put `@'`, the comment, and `'@ |` on the lines before the command, and add ` --comment-stdin` to its end.
   - Don't ask again: run the block with `config set feedback=off --global` in place of `feedback --send --useful ANSWER`.
   - Not now: run nothing.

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
& $launcher.python -X utf8 $launcher.bootstrap cli --host codex --cwd (Get-Location).Path feedback --send --useful ANSWER
```

## Bash or sh

```sh
"${TOKENECONOMIZER_HOME:-$HOME/.tokeneconomizer}/bin/te" --host codex --cwd "$(pwd)" feedback --send --useful ANSWER
```

Show the output verbatim in a code block and add nothing (when answering the plugin's own ask, do what that ask says instead). Do not summarize the conversation, read session logs, or add to the summary or the answers.

The command makes no model call. It sends the summary and the answers to the authors' form only because the user chose Share (if sending fails, it prints a link to the form with them filled in), and records under `~/.tokeneconomizer` that feedback was given, so the plugin stops asking. Sending needs the network and that state is outside the workspace, both of which the sandbox refuses: run the command with `sandbox_permissions` set to `"require_escalated"` and a one-line `justification`, so that Codex asks the user to approve it. If it reports that the launcher does not exist, the plugin has not run in a session yet: ask the user to start a new Codex session in this repository first.
