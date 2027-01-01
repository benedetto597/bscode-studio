"""``scripts/restart-panel.ps1`` on a slow machine. Processes, port, scheduled task and clock
are PowerShell functions that shadow the real cmdlets, so no real panel is touched."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell script")

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "restart-panel.ps1"

# 10 powershell host > 11 bscode-studio.exe > 12 python (owns the port); 99 is unrelated
FAKE_WINDOWS = r"""
$t0 = [datetime]'2026-01-01'
$procs = @(
  @(10, 1, 'powershell.exe', 'x bscode-studio.exe serve'),
  @(11, 10, 'bscode-studio.exe', 'bscode-studio.exe serve'),
  @(12, 11, 'python.exe', 'python serve'),
  @(99, 1, 'other.exe', 'other')
) | ForEach-Object {
  [pscustomobject]@{
    ProcessId = $_[0]; ParentProcessId = $_[1]; Name = $_[2]; CommandLine = $_[3]
  }
}
function Get-Date { $t0.AddSeconds($global:sec) }
function Start-Sleep { param($Seconds) $global:sec += $Seconds }
function Get-CimInstance { param($ClassName, $Filter)
  $gone = $null -ne $global:killed
  $list = $procs | Where-Object { -not $gone -or $_.ProcessId -eq 99 }
  if ($Filter -match "^(\w+)='?([^']+)'?$") {
    $key, $value = $Matches[1], $Matches[2]
    $list = $list | Where-Object { "$($_.$key)" -eq $value }
  }
  $list
}
function Get-Process { [CmdletBinding()] param($Id)
  $procs | Where-Object ProcessId -eq $Id | Select-Object @{ n = 'ProcessName'; e = { $_.Name } }
}
function Stop-Process { [CmdletBinding()] param($Id, [switch]$Force)
  "KILL $Id at $global:sec" | Out-Host
  $global:killed = $global:sec
}
function Get-NetTCPConnection { [CmdletBinding()] param($LocalPort, $State)
  $freed = $null -ne $global:killed -and $global:sec -ge $global:killed + $release
  if ($owner -eq 99 -or -not $freed) { [pscustomobject]@{ OwningProcess = $owner } }
}
function Stop-ScheduledTask { [CmdletBinding()] param($TaskName) }
function Start-ScheduledTask { [CmdletBinding()] param($TaskName)
  "START at $global:sec" | Out-Host
  $global:started = $global:sec
}
function Get-ScheduledTask { [CmdletBinding()] param($TaskName)
  $up = $null -ne $global:started -and $global:sec -lt $global:started + $dies
  [pscustomobject]@{ State = $(if ($up) { 'Running' } else { 'Ready' }) }
}
function Get-ScheduledTaskInfo { [CmdletBinding()] param($TaskName)
  [pscustomobject]@{ LastTaskResult = 1 }
}
function Invoke-WebRequest { [CmdletBinding()] param($Uri, [switch]$UseBasicParsing, $TimeoutSec)
  if ($Uri -like '*/busy') {
    if ($mute -or $null -ne $global:killed) { throw 'no answer' }
    $jobs = if ($global:sec -lt $busy) { '"voice", "art"' } else { '' }
    return [pscustomobject]@{ StatusCode = 200; Content = "{""busy"": [$jobs]}" }
  }
  if ($null -eq $global:started -or $global:sec -lt $global:started + $boot) { throw 'refused' }
  [pscustomobject]@{ StatusCode = 200 }
}
"""
NEVER = 10_000

# seconds until the old panel frees the port, until the new one answers, until it exits, until
# the old one ends its work; ``mute``: it does not say whether it is working
SCENARIOS = {
    "normal": {"release": 1, "boot": 5},
    "slow_port": {"release": 20},
    "slow_start": {"boot": 210},  # seen on a machine at 100% CPU
    "dies_on_start": {"boot": NEVER, "dies": 8},
    "never_ready": {"boot": NEVER},
    "never_stops": {"release": NEVER},
    "port_taken": {"owner": 99},
    "stop_only": {"release": 1, "flags": "-StopOnly"},
    "busy": {"busy": 40},
    "busy_stop_only": {"busy": 40, "flags": "-StopOnly"},
    "always_busy": {"busy": NEVER},
    "forced": {"busy": NEVER, "flags": "-Force"},
    "mute": {"mute": "$true"},
}


@pytest.fixture(scope="module")
def outputs() -> dict[str, str]:
    """What the script prints in each scenario (one PowerShell process for all of them)."""
    parts = [FAKE_WINDOWS]
    for name, values in SCENARIOS.items():
        state = {"release": 0, "boot": 0, "dies": NEVER, "owner": 12, "busy": 0} | values
        state.setdefault("mute", "$false")
        flags = state.pop("flags", "")
        parts.append("; ".join(f"${k} = {v}" for k, v in state.items()))
        parts.append("$global:sec = 0; $global:killed = $null; $global:started = $null")
        parts.append(f"'@@{name}'")
        parts.append(
            f'try {{ & \'{SCRIPT}\' {flags}; "EXIT $LASTEXITCODE" }} catch {{ "THROW $_" }}'
        )
    cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", "-"]
    # "-Command -" runs a block typed on stdin only after an empty line
    code = "\n\n".join(parts) + "\n\n"
    res = subprocess.run(cmd, input=code, capture_output=True, text=True, timeout=120)
    assert res.stderr == ""
    blocks = (block.partition("\n") for block in res.stdout.split("@@")[1:])
    return {name.strip(): text for name, _, text in blocks}


def test_restarts_the_whole_panel_tree(outputs):
    out = outputs["normal"]
    assert [f"KILL {i}" in out for i in (10, 11, 12, 99)] == [True, True, True, False]
    assert "START at 1" in out and "EXIT 0" in out


def test_waits_for_a_slow_port_instead_of_leaving_the_panel_off(outputs):
    assert "START at 20" in outputs["slow_port"] and "EXIT 0" in outputs["slow_port"]


def test_keeps_waiting_while_the_panel_is_still_starting(outputs):
    assert "EXIT 0" in outputs["slow_start"] and "Still starting" in outputs["slow_start"]


def test_reports_a_panel_that_exits_on_start_without_waiting(outputs):
    out = outputs["dies_on_start"]
    assert "THROW The panel stopped while starting (task result 1)" in out
    assert "Still starting" not in out


def test_says_when_the_panel_is_only_slow(outputs):
    assert "THROW The panel is still starting after 300 s" in outputs["never_ready"]


def test_says_the_panel_is_off_when_the_old_one_does_not_stop(outputs):
    out = outputs["never_stops"]
    assert "The panel is off" in out and "START" not in out


def test_stops_nothing_when_another_program_has_the_port(outputs):
    out = outputs["port_taken"]
    assert "THROW Port 8765 belongs to another program (PID 99, other.exe)" in out
    assert "KILL" not in out and "START" not in out


def test_can_leave_the_panel_stopped(outputs):
    out = outputs["stop_only"]
    assert "KILL 11" in out and "Panel stopped." in out and "START" not in out


def _killed_at(out: str) -> int:
    return int(out.partition("KILL 11 at ")[2].split()[0])


@pytest.mark.parametrize("name", ["busy", "busy_stop_only"])
def test_waits_for_the_work_in_progress(outputs, name):
    """A voice sent from the phone was lost because the panel stopped in the middle of it."""
    out = outputs[name]
    assert 40 <= _killed_at(out) <= 50
    assert "voice, art" in out and "THROW" not in out


def test_stops_nothing_if_the_work_does_not_end(outputs):
    out = outputs["always_busy"]
    assert "KILL" not in out and "START" not in out
    assert "THROW The panel is still working (voice, art)" in out
    assert "Nothing was stopped" in out and "-Force" in out


def test_can_be_told_not_to_wait(outputs):
    assert _killed_at(outputs["forced"]) == 0 and "EXIT 0" in outputs["forced"]


def test_a_panel_that_does_not_answer_can_still_be_restarted(outputs):
    """Hung, or older than the question; but one slow answer is not enough to stop it."""
    out = outputs["mute"]
    assert 30 <= _killed_at(out) <= 90 and "EXIT 0" in out
