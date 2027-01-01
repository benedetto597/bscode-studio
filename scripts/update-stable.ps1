# Creates or updates the fixed copy of the code that the scheduled tasks run.
#
# The tasks must not run the folder where code is being written: a half-done change, or its
# migration, would reach the real data at 02:00. This keeps "<repo>-estable", a git worktree
# with its own venv, at one approved version. Compatible with Windows PowerShell 5.1.
[CmdletBinding()]
param(
    [string]$Ref = 'main',
    [string]$Stable,
    [switch]$Restart,  # restart the panel, to load the new code (or its new dependencies)
    [switch]$Force     # stop the panel even while it is working (passed to restart-panel.ps1)
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$main = Split-Path -Parent ((git -C $repo rev-parse --path-format=absolute --git-common-dir) -replace '/', '\')
if (-not $Stable) { $Stable = "$main-estable" }

function Invoke-Checked([string]$Exe, [string[]]$Arguments) {
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Exe $($Arguments -join ' ') failed (exit $LASTEXITCODE)" }
}

function Test-StableRunning {
    [bool](Get-CimInstance Win32_Process |
        Where-Object { "$($_.ExecutablePath)".StartsWith("$Stable\.venv\", 'OrdinalIgnoreCase') })
}

$commit = git -C $main rev-parse --verify --quiet "$Ref^{commit}"
if (-not $commit) { throw "Unknown version: $Ref" }
$restartPanel = Join-Path $PSScriptRoot 'restart-panel.ps1'
$python = Join-Path $Stable '.venv\Scripts\python.exe'

# Written only after a complete install, so one that failed halfway is done again.
$marker = Join-Path $Stable '.venv\installed-pyproject.txt'
$wanted = git -C $main rev-parse "${commit}:pyproject.toml"
$fresh = -not (Test-Path $python)
$install = $fresh -or -not (Test-Path $marker) -or (Get-Content $marker) -ne $wanted

if (Test-Path $Stable) {
    if (git -C $Stable status --porcelain) { throw "$Stable has local changes. Nothing was updated." }
}

if (Test-StableRunning) {
    if ($Restart) {
        # Stop before changing the code (not just before pip), so a working panel finishes first.
        & $restartPanel -StopOnly -Force:$Force
    } elseif ($install) {
        # Windows does not let pip replace bscode-studio.exe while the panel runs it.
        throw 'The panel is running and this version needs an install: add -Restart. Nothing was updated.'
    }
}
try {
    if ($install -and (Test-StableRunning)) {
        throw 'A scheduled task is running from the stable copy: try again later. Nothing was updated.'
    }
    if (Test-Path $Stable) {
        Invoke-Checked git @('-C', $Stable, 'checkout', '--quiet', '--detach', $commit)
    } else {
        Invoke-Checked git @('-C', $main, 'worktree', 'add', '--detach', $Stable, $commit)
    }
    if ($fresh) { Invoke-Checked python @('-m', 'venv', (Join-Path $Stable '.venv')) }
    if ($install) {
        # Same versions as the folder where they were tested.
        $pins = Join-Path $Stable '.venv\tested-versions.txt'
        & (Join-Path $main '.venv\Scripts\python.exe') -m pip freeze --exclude-editable |
            Out-File -Encoding ascii $pins
        Remove-Item $marker -ErrorAction SilentlyContinue
        Invoke-Checked $python @('-m', 'pip', 'install', '--quiet', '--disable-pip-version-check', '-e', $Stable, '-c', $pins)
        $wanted | Out-File -Encoding ascii $marker
    }
    Write-Host "Stable copy: $Stable at $(git -C $Stable log -1 --format='%h %s')"
} finally {
    if ($Restart) { & $restartPanel -Force:$Force }  # also after a failure: a stopped panel must come back
}
