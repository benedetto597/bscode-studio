"""Render engine: runs the Manim worker in a subprocess with a scrubbed environment.

Why a subprocess: LLM-authored ``custom`` scenes execute there, so a hang or crash must not
take the app down (hard timeout) and no secret from the parent environment may leak in (R15).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from bscode_studio.render.footage import resolve_footage_path
from bscode_studio.storyboard.schema import Storyboard

LOG_TAIL_LINES = 40

# Only what Windows needs for Manim/Pango/ffmpeg to start, plus HOME on POSIX (R15).
ENV_ALLOWLIST = (
    "PATH",
    "SYSTEMROOT",
    "WINDIR",
    "TEMP",
    "TMP",
    "HOME",
    "USERPROFILE",
    "LOCALAPPDATA",
    "APPDATA",
)


class RenderError(Exception):
    """The worker failed or timed out; ``log_tail`` has the last 40 output lines."""

    def __init__(self, message: str, log_tail: str = "") -> None:
        super().__init__(message)
        self.log_tail = log_tail


@dataclass(frozen=True)
class RenderPreset:
    width: int
    height: int
    fps: int
    timeout: int  # seconds for the whole worker run

    test: ClassVar[RenderPreset]
    preview: ClassVar[RenderPreset]
    final: ClassVar[RenderPreset]


RenderPreset.test = RenderPreset(270, 480, 10, 120)
RenderPreset.preview = RenderPreset(540, 960, 15, 600)
RenderPreset.final = RenderPreset(1080, 1920, 30, 1800)


def build_worker_env(parent: Mapping[str, str] | None = None) -> dict[str, str]:
    """Scrubbed child environment: allowlisted keys only (R15), ffmpeg dir on PATH (R7)."""
    parent = os.environ if parent is None else parent
    upper = {k.upper(): v for k, v in parent.items()}
    env = {k: upper[k] for k in ENV_ALLOWLIST if k in upper}
    env["PYTHONIOENCODING"] = "utf-8"
    local = upper.get("LOCALAPPDATA")
    if local:
        links = Path(local) / "Microsoft" / "WinGet" / "Links"
        if links.is_dir():
            env["PATH"] = os.pathsep.join([str(links), env.get("PATH", "")]).rstrip(os.pathsep)
    return env


def _tail(text: str) -> str:
    return "\n".join(text.splitlines()[-LOG_TAIL_LINES:])


def _decode(data: bytes | str | None) -> str:
    if data is None:
        return ""
    return data if isinstance(data, str) else data.decode("utf-8", errors="replace")


def render_storyboard(
    sb: Storyboard,
    durations: list[float],
    out: Path,
    preset: RenderPreset,
    custom_code: dict[str, str],
    brand_dir: Path,
) -> Path:
    """Render all beats into one mp4 at ``out``. cwd is ``out``'s parent (the draft media dir)."""
    if len(durations) != len(sb.beats):
        raise ValueError(f"{len(durations)} durations for {len(sb.beats)} beats")
    out = Path(out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    if sb.uses_footage:
        src = resolve_footage_path(out.parent, sb)
        if src.resolve() != out:
            shutil.copy2(src, out)
        return out
    job = {
        "storyboard": sb.model_dump(mode="json"),
        "durations": list(durations),
        "out": str(out),
        "preset": {"width": preset.width, "height": preset.height, "fps": preset.fps},
        "custom_code": custom_code,
        "brand_dir": str(Path(brand_dir).resolve()),
    }
    job_path = out.parent / "job.json"
    job_path.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
    if out.exists():
        out.unlink()

    cmd = [sys.executable, "-m", "bscode_studio.render.worker", str(job_path)]
    try:
        proc = subprocess.run(
            cmd,
            cwd=out.parent,
            env=build_worker_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=preset.timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RenderError(
            f"render timeout after {preset.timeout}s", _tail(_decode(exc.stdout))
        ) from None
    log = _tail(_decode(proc.stdout))
    if proc.returncode != 0:
        raise RenderError(f"render worker exited with code {proc.returncode}", log)
    if not out.is_file():
        raise RenderError("render worker finished but produced no video", log)
    return out
