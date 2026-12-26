# Restarts the "BSCode Studio Panel" scheduled task so the panel loads new code.
# `schtasks /End` only stops the hidden powershell.exe host: bscode-studio.exe and its python.exe
# child keep serving the old code. This stops the whole tree, waits until the port is free, runs
# the task again and waits until http://127.0.0.1:<Port>/ answers.
#
# On a busy machine the panel can take minutes
# to stop and start: both waits are long, and a panel that dies while starting ends them early.
[CmdletBinding()]
param(
    [string]$TaskName = 'BSCode Studio Panel',
    [int]$Port = 8765,
    [int]$StopTimeoutSeconds = 60,
    [int]$TimeoutSeconds = 300,
    [switch]$StopOnly  # leave it stopped, for update-stable.ps1 to install dependencies
)

$ErrorActionPreference = 'Stop'
$url = "http://127.0.0.1:$Port"

function Get-ProcessTree([int]$RootId) {
    $all = Get-CimInstance Win32_Process
    $ids = [System.Collections.Generic.List[int]]::new()
    $queue = [System.Collections.Generic.Queue[int]]::new()
    $queue.Enqueue($RootId)
    while ($queue.Count -gt 0) {
        $id = $queue.Dequeue()
        $ids.Add($id)
        $all | Where-Object { $_.ParentProcessId -eq $id -and $_.ProcessId -ne $id } |
            ForEach-Object { $queue.Enqueue([int]$_.ProcessId) }
    }
    return $ids
}

function Get-PortOwner {
    Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
        ForEach-Object { [int]$_.OwningProcess } | Select-Object -Unique
}

function Test-TaskRunning {
    "$((Get-ScheduledTask -TaskName $TaskName).State)" -in 'Running', 'Queued'
}

$servers = Get-CimInstance Win32_Process -Filter "Name='bscode-studio.exe'" |
    Where-Object { $_.CommandLine -match '\sserve(\s|$)' }
$targets = [System.Collections.Generic.HashSet[int]]::new()
foreach ($s in $servers) {
    # include the powershell.exe host the task started, then every child down the tree
    $parent = Get-CimInstance Win32_Process -Filter "ProcessId=$($s.ParentProcessId)"
    if ($parent -and $parent.Name -eq 'powershell.exe' -and $parent.CommandLine -match 'bscode-studio') {
        [void]$targets.Add([int]$parent.ProcessId)
    }
    foreach ($id in (Get-ProcessTree ([int]$s.ProcessId))) { [void]$targets.Add($id) }
}

# Check this before stopping anything: a panel that cannot come back must not be taken down.
foreach ($id in (Get-PortOwner)) {
    if (-not $targets.Contains($id)) {
        $name = (Get-Process -Id $id -ErrorAction SilentlyContinue).ProcessName
        throw "Port $Port belongs to another program (PID $id, $name). Nothing was stopped."
    }
}

if ($targets.Count -gt 0) {
    Write-Host "Stopping panel processes: $($targets -join ', ')"
    foreach ($id in $targets) { Stop-Process -Id $id -Force -ErrorAction SilentlyContinue }
} else {
    Write-Host 'No running panel found.'
}

# reset the task state (MultipleInstances=IgnoreNew would skip the start while it looks "running")
Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue

$deadline = (Get-Date).AddSeconds($StopTimeoutSeconds)
while ((Get-PortOwner) -or (Test-TaskRunning)) {
    if ((Get-Date) -ge $deadline) {
        throw "The old panel did not finish stopping within $StopTimeoutSeconds s. The panel is off: run this script again."
    }
    Start-Sleep -Seconds 1
}

if ($StopOnly) {
    Write-Host 'Panel stopped.'
    return
}

Start-ScheduledTask -TaskName $TaskName
$begin = Get-Date
$nextNote = 15
while ($true) {
    try {
        $r = Invoke-WebRequest -UseBasicParsing "$url/status" -TimeoutSec 15
        if ($r.StatusCode -eq 200) {
            Write-Host "Panel up on $url" -ForegroundColor Green
            exit 0
        }
    } catch { Start-Sleep -Seconds 2 }

    $waited = [int]((Get-Date) - $begin).TotalSeconds
    if ($waited -ge 5 -and -not (Test-TaskRunning)) {
        $code = (Get-ScheduledTaskInfo -TaskName $TaskName).LastTaskResult
        throw "The panel stopped while starting (task result $code). See logs\studio.log in the data folder."
    }
    if ($waited -ge $TimeoutSeconds) {
        throw "The panel is still starting after $waited s. It was left running: open $url in a while, or see logs\studio.log in the data folder."
    }
    if ($waited -ge $nextNote) {
        Write-Host "Still starting ($waited s)..."
        $nextNote = $waited + 15
    }
}
