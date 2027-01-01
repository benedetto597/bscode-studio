"""``scripts/update-stable.ps1`` with a real git repository, a pip that only writes down its
arguments and a restart script that only says what it was asked. No real panel is touched."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell script")

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
RESTART = """param([switch]$StopOnly, [switch]$Force)
if ($StopOnly -and $global:busy -and -not $Force) { throw 'The panel is still working (voice)' }
if ($StopOnly) { $global:panel = $false; 'STOP' } else { 'START' }
"""
FAKE_PIP = """import os, sys
if "install" in sys.argv:
    print("PIP")
    sys.exit(int(os.environ.get("FAKE_PIP_EXIT", "0")))
"""


def _git(repo: Path, *args: str) -> str:
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    cmd = ["git", "-C", str(repo), *who, *args]
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.strip()


def _commit(repo: Path, pyproject: str) -> str:
    (repo / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "version")
    return _git(repo, "rev-parse", "HEAD")


class Studio:
    def __init__(self, tmp: Path) -> None:
        self.repo, self.stable, self.fake = tmp / "studio", tmp / "studio-estable", tmp / "fake"
        (self.repo / "scripts").mkdir(parents=True)
        (self.fake / "pip").mkdir(parents=True)
        (self.fake / "pip" / "__main__.py").write_text(FAKE_PIP, encoding="utf-8")
        shutil.copy(SCRIPTS / "update-stable.ps1", self.repo / "scripts")
        (self.repo / "scripts" / "restart-panel.ps1").write_text(RESTART, encoding="utf-8")
        (self.repo / ".gitignore").write_text(".venv/\n", encoding="utf-8")
        _git(tmp, "init", "-q", "-b", "main", str(self.repo))
        self.first = _commit(self.repo, "one")
        _git(self.repo, "worktree", "add", "-q", "--detach", str(self.stable), self.first)
        for folder in (self.repo, self.stable):
            subprocess.run([sys.executable, "-m", "venv", "--without-pip", folder / ".venv"])

    def head(self) -> str:
        return _git(self.stable, "rev-parse", "HEAD")

    def update(
        self, *flags: str, panel: bool = False, busy: bool = False, pip_exit: int = 0
    ) -> str:
        """What the script prints; ``panel`` says whether the stable copy is running."""
        fake = (
            f"$global:panel = ${str(panel).lower()}; $global:busy = ${str(busy).lower()}\n"
            "function Get-CimInstance { if ($global:panel) { [pscustomobject]@{ "
            f"ExecutablePath = '{self.stable}\\.venv\\Scripts\\bscode-studio.exe' }} }} }}\n"
        )
        script = self.repo / "scripts" / "update-stable.ps1"
        call = f"try {{ & '{script}' {' '.join(flags)} 6>&1 }} catch {{ \"THROW $_\" }}"
        env = os.environ | {"PYTHONPATH": str(self.fake), "FAKE_PIP_EXIT": str(pip_exit)}
        cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", fake + call]
        return subprocess.run(cmd, capture_output=True, text=True, timeout=120, env=env).stdout


@pytest.fixture
def studio(tmp_path) -> Studio:
    studio = Studio(tmp_path)
    assert "PIP" in studio.update()
    return studio


def test_without_new_dependencies_nothing_is_installed(studio):
    new = _commit(studio.repo, "one")
    out = studio.update("-Restart", panel=True)
    assert "PIP" not in out and out.index("STOP") < out.index("Stable copy") < out.index("START")
    assert studio.head() == new


def test_the_code_does_not_change_under_a_panel_that_is_working(studio):
    new = _commit(studio.repo, "one")
    out = studio.update("-Restart", panel=True, busy=True)
    assert "THROW The panel is still working" in out
    assert "STOP" not in out and "START" not in out and studio.head() == studio.first
    assert "START" in studio.update("-Restart", "-Force", panel=True, busy=True)
    assert studio.head() == new


def test_the_panel_stops_before_installing_and_comes_back(studio):
    """Windows does not let pip replace the program that the panel is running."""
    new = _commit(studio.repo, "two")
    out = studio.update("-Restart", panel=True)
    assert out.index("STOP") < out.index("PIP") < out.index("START")
    assert studio.head() == new


def test_a_running_panel_is_not_stopped_without_permission(studio):
    _commit(studio.repo, "two")
    out = studio.update(panel=True)
    assert "THROW" in out and "-Restart" in out
    assert "STOP" not in out and "PIP" not in out and studio.head() == studio.first


def test_a_failed_install_is_tried_again_and_the_panel_comes_back(studio):
    _commit(studio.repo, "two")
    out = studio.update("-Restart", panel=True, pip_exit=1)
    assert "THROW" in out and "START" in out
    assert "PIP" in studio.update()
