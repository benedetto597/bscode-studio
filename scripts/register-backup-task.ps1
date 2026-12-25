# Registers the daily "BSCode Studio Backup" task (03:30) for the current user.
# Run it from the checkout whose code must make the backup. It touches no other task.
# Compatible with Windows PowerShell 5.1.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$To,
    # Folder with the .env (its values are encrypted together with the secrets).
    [string]$ConfigDir = (Split-Path -Parent $PSScriptRoot),
    [string]$At = '03:30'
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$python = Join-Path $repo '.venv\Scripts\pythonw.exe'  # no console window at night
if (-not (Test-Path $python)) { throw "Not found: $python (create the venv and install the project first)" }
if (-not (Test-Path (Join-Path $ConfigDir '.env'))) { throw "No .env in $ConfigDir" }
if (-not (Test-Path (Split-Path -Parent $To))) { throw "Not found: $(Split-Path -Parent $To) (is the backup disk connected?)" }

$user = "$env:USERDOMAIN\$env:USERNAME"
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -WakeToRun -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 2)
Register-ScheduledTask -TaskName 'BSCode Studio Backup' `
    -Description 'Daily copy of bscode-data to another disk, with the secrets encrypted.' `
    -Action (New-ScheduledTaskAction -Execute $python -Argument "-P -m bscode_studio.backup run --to `"$To`"" -WorkingDirectory $ConfigDir) `
    -Trigger (New-ScheduledTaskTrigger -Daily -At $At) `
    -Settings $settings -Principal $principal -Force | Out-Null

Get-ScheduledTask -TaskName 'BSCode Studio Backup' | Select-Object TaskName, State
