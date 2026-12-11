# Restarts the "BSCode Studio Panel" scheduled task so the panel loads new code.
# `schtasks /End` only stops the hidden powershell.exe host: bscode-studio.exe and its python.exe
# child keep serving the old code. This stops the whole tree, then runs the task again and waits
# until http://127.0.0.1:<Port>/ answers.
[CmdletBinding()]
param(
    [string]$TaskName = 'BSCode Studio Panel',
    [int]$Port = 8765,
    [int]$TimeoutSeconds = 60
)

$ErrorActionPreference = 'Stop'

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

if ($targets.Count -gt 0) {
    Write-Host "Stopping panel processes: $($targets -join ', ')"
    foreach ($id in $targets) { Stop-Process -Id $id -Force -ErrorAction SilentlyContinue }
} else {
    Write-Host 'No running panel found.'
}

# reset the task state (MultipleInstances=IgnoreNew would skip /Run while it looks "running")
& schtasks /End /TN $TaskName 2>$null | Out-Null
Start-Sleep -Seconds 2

$busy = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($busy) { throw "Port $Port is still in use by PID $($busy.OwningProcess -join ', ')" }

& schtasks /Run /TN $TaskName | Out-Null
if ($LASTEXITCODE -ne 0) { throw "schtasks /Run failed (exit $LASTEXITCODE)" }

$deadline = (Get-Date).AddSeconds($TimeoutSeconds)
while ((Get-Date) -lt $deadline) {
    try {
        $r = Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:$Port/status" -TimeoutSec 5
        if ($r.StatusCode -eq 200) {
            Write-Host "Panel up on http://127.0.0.1:$Port" -ForegroundColor Green
            exit 0
        }
    } catch { Start-Sleep -Seconds 2 }
}
throw "Panel did not answer on port $Port within $TimeoutSeconds s (see logs\studio.log)"
