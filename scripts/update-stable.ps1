# Creates or updates the fixed copy of the code that the scheduled tasks run.
#
# The tasks must not run the folder where code is being written: a half-done change, or its
# migration, would reach the real data at 02:00. This keeps "<repo>-estable", a git worktree
# with its own venv, at one approved version. Compatible with Windows PowerShell 5.1.
[CmdletBinding()]
param(
    [string]$Ref = 'main',
    [string]$Stable,
    [switch]$Restart  # restart the panel afterwards, to load the new code
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$main = Split-Path -Parent ((git -C $repo rev-parse --path-format=absolute --git-common-dir) -replace '/', '\')
if (-not $Stable) { $Stable = "$main-estable" }

function Invoke-Checked([string]$Exe, [string[]]$Arguments) {
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Exe $($Arguments -join ' ') failed (exit $LASTEXITCODE)" }
}

$commit = git -C $main rev-parse --verify --quiet "$Ref^{commit}"
if (-not $commit) { throw "Unknown version: $Ref" }

if (Test-Path $Stable) {
    if (git -C $Stable status --porcelain) { throw "$Stable has local changes. Nothing was updated." }
    $before = git -C $Stable rev-parse HEAD
    Invoke-Checked git @('-C', $Stable, 'checkout', '--quiet', '--detach', $commit)
} else {
    $before = ''
    Invoke-Checked git @('-C', $main, 'worktree', 'add', '--detach', $Stable, $commit)
}

$python = Join-Path $Stable '.venv\Scripts\python.exe'
$fresh = -not (Test-Path $python)
if ($fresh) { Invoke-Checked python @('-m', 'venv', (Join-Path $Stable '.venv')) }
$changed = $before -and (git -C $Stable diff --name-only $before $commit -- pyproject.toml)
if ($fresh -or $changed) {
    # Same versions as the folder where they were tested.
    $pins = Join-Path $Stable '.venv\tested-versions.txt'
    & (Join-Path $main '.venv\Scripts\python.exe') -m pip freeze --exclude-editable |
        Out-File -Encoding ascii $pins
    Invoke-Checked $python @('-m', 'pip', 'install', '--quiet', '--disable-pip-version-check', '-e', $Stable, '-c', $pins)
}
Write-Host "Stable copy: $Stable at $(git -C $Stable log -1 --format='%h %s')"

if ($Restart) { & (Join-Path $Stable 'scripts\restart-panel.ps1') }
