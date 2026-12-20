"""Render engine: runs the HTML/Chromium worker in a subprocess with a scrubbed environment.

Why a subprocess: headless Chromium and ffmpeg execute there, so a hang or crash must not
take the app down (hard timeout with full process-tree kill) and no secret from the parent
environment may leak in (R15).
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, ClassVar

from bscode_studio.render.footage import resolve_footage_path
from bscode_studio.storyboard.schema import Storyboard
from bscode_studio.voice.transcribe import Word

LOG_TAIL_LINES = 40

# Only what Windows needs for Chromium/ffmpeg to start, plus HOME on POSIX (R15).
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


def _kill_tree(proc: subprocess.Popen[bytes]) -> None:
    """Terminate the worker subprocess and all descendants (Chromium, ffmpeg)."""
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            return
        except OSError:
            pass
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
            return
        except ProcessLookupError:
            return
        except OSError:
            pass
    proc.kill()


def _unlink_quiet(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def render_storyboard(
    sb: Storyboard,
    durations: list[float],
    out: Path,
    preset: RenderPreset,
    custom_code: dict[str, str],
    brand_dir: Path,
    *,
    words: Sequence[Word] | None = None,
    browsers_path: Path | None = None,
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

    env_browsers = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    effective_browsers = env_browsers or (str(browsers_path) if browsers_path is not None else None)
    job = {
        "storyboard": sb.model_dump(mode="json"),
        "durations": list(durations),
        "out": str(out),
        "preset": {"width": preset.width, "height": preset.height, "fps": preset.fps},
        "custom_code": custom_code,
        "brand_dir": str(Path(brand_dir).resolve()),
        "words": [asdict(w) for w in words] if words is not None else None,
        "browsers_path": effective_browsers,
    }
    # One job file per output: a preview and a final of the same draft may render at once.
    job_path = out.parent / f"job-{out.stem}.json"
    job_path.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
    part = out.with_name(out.stem + ".part.mp4")
    # The last good video stays until the worker replaces it whole (os.replace of the part).
    before = out.stat().st_mtime_ns if out.is_file() else None

    cmd = [sys.executable, "-m", "bscode_studio.render.html.worker", str(job_path)]
    popen_kwargs: dict[str, Any] = {
        "cwd": out.parent,
        "env": build_worker_env(),
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
    }
    if os.name != "nt":
        popen_kwargs["start_new_session"] = True

    proc = subprocess.Popen(cmd, **popen_kwargs)
    try:
        stdout_bytes, _ = proc.communicate(timeout=preset.timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        try:
            stdout_bytes, _ = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            stdout_bytes = b""
        _unlink_quiet(part)
        raise RenderError(
            f"render timeout after {preset.timeout}s", _tail(_decode(stdout_bytes))
        ) from None

    log = _tail(_decode(stdout_bytes))
    if proc.returncode != 0:
        _unlink_quiet(part)
        raise RenderError(f"render worker exited with code {proc.returncode}", log)
    if not out.is_file() or out.stat().st_mtime_ns == before:
        raise RenderError("render worker finished but produced no video", log)
    return out
