# Registers the BSCode Studio scheduled tasks for the current user (no stored password).
# Idempotent: re-running replaces the tasks. Compatible with Windows PowerShell 5.1.
# The tasks run the code of the checkout this script is in; run it from the stable copy
# (see update-stable.ps1) and pass -ConfigDir with the folder that has the .env.
[CmdletBinding()]
param(
    [switch]$Force,
    [string]$ConfigDir = (Split-Path -Parent $PSScriptRoot)
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$exe = Join-Path $repo '.venv\Scripts\bscode-studio.exe'
if (-not (Test-Path $exe)) { throw "Not found: $exe (create the venv and install the project first)" }
if (-not (Test-Path (Join-Path $ConfigDir '.env'))) { throw "No .env in $ConfigDir" }

$user = "$env:USERDOMAIN\$env:USERNAME"
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited

# Nightly batch at 02:00, wakes the machine, runs late if it was off.
$batchSettings = New-ScheduledTaskSettingsSet -WakeToRun -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName 'BSCode Studio Batch' `
    -Action (New-ScheduledTaskAction -Execute $exe -Argument 'batch' -WorkingDirectory $ConfigDir) `
    -Trigger (New-ScheduledTaskTrigger -Daily -At '02:00') `
    -Settings $batchSettings -Principal $principal -Force | Out-Null

# Panel at logon: no execution time limit, restarted up to 3 times (1 min apart) if it dies,
# launched through a hidden PowerShell so no console window stays on the desktop.
# Priority 5 is normal: the default (7) also means low disk priority, and on a busy PC the
# panel took 7 minutes to start.
$panelSettings = New-ScheduledTaskSettingsSet -Priority 5 -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
$panelCommand = "& '$exe' serve"
$panelArgs = "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -Command `"$panelCommand`""
Register-ScheduledTask -TaskName 'BSCode Studio Panel' `
    -Action (New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $panelArgs -WorkingDirectory $ConfigDir) `
    -Trigger (New-ScheduledTaskTrigger -AtLogOn -User $user) `
    -Settings $panelSettings -Principal $principal -Force | Out-Null

Get-ScheduledTask -TaskName 'BSCode Studio*' | Select-Object TaskName, State
