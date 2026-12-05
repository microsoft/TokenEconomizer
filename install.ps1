param(
  [string]$Project
)

$ErrorActionPreference = "Stop"
$repoUrl = if ($env:TOKENECONOMIZER_REPO) {
  $env:TOKENECONOMIZER_REPO
} else {
  "https://github.com/microsoft/TokenEconomizer.git"
}
$repoRoot = ""
$tempRoot = ""

if (-not [string]::IsNullOrWhiteSpace($PSScriptRoot) -and
    (Test-Path -LiteralPath (Join-Path $PSScriptRoot "scripts/install_antigravity.py"))) {
  $repoRoot = $PSScriptRoot
} else {
  $git = Get-Command git -ErrorAction SilentlyContinue
  if (-not $git) {
    throw "git is required to download TokenEconomizer."
  }
  $tempRoot = Join-Path ([System.IO.Path]::GetTempPath()) `
    ("tokeneconomizer-install-" + [guid]::NewGuid().ToString("N"))
  try {
    & $git.Source clone --depth 1 -- $repoUrl $tempRoot
    if ($LASTEXITCODE -ne 0) {
      throw "git clone failed with exit code $LASTEXITCODE."
    }
    $repoRoot = $tempRoot

    $python = Get-Command python3 -ErrorAction SilentlyContinue
    $pythonArgs = @()
    if (-not $python) {
      $python = Get-Command python -ErrorAction SilentlyContinue
    }
    if (-not $python) {
      $python = Get-Command py -ErrorAction SilentlyContinue
      if ($python) {
        $pythonArgs = @("-3")
      }
    }
    if (-not $python) {
      throw "Python 3.10 or newer is required."
    }
    $installArgs = @((Join-Path $repoRoot "scripts/install_antigravity.py"))
    if (-not [string]::IsNullOrWhiteSpace($Project)) {
      $installArgs += @("--project", $Project)
    }
    & $python.Source @pythonArgs @installArgs
    if ($LASTEXITCODE -ne 0) {
      throw "TokenEconomizer installer failed with exit code $LASTEXITCODE."
    }
  } finally {
    if ($tempRoot -and (Test-Path -LiteralPath $tempRoot)) {
      Remove-Item -LiteralPath $tempRoot -Recurse -Force
    }
  }
  exit 0
}

$python = Get-Command python3 -ErrorAction SilentlyContinue
$pythonArgs = @()
if (-not $python) {
  $python = Get-Command python -ErrorAction SilentlyContinue
}
if (-not $python) {
  $python = Get-Command py -ErrorAction SilentlyContinue
  if ($python) {
    $pythonArgs = @("-3")
  }
}
if (-not $python) {
  throw "Python 3.10 or newer is required."
}
$installArgs = @((Join-Path $repoRoot "scripts/install_antigravity.py"))
if (-not [string]::IsNullOrWhiteSpace($Project)) {
  $installArgs += @("--project", $Project)
}
& $python.Source @pythonArgs @installArgs
exit $LASTEXITCODE
