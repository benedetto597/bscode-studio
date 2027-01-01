"""Render engine: runs the HTML/Chromium workers in a subprocess with a scrubbed environment.

``run_worker`` is shared by the Shorts (``render_storyboard``) and the lyrics video.

Why a subprocess: headless Chromium and ffmpeg execute there, so a hang or crash must not
take the app down (hard timeout with full process-tree kill) and no secret from the parent
environment may leak in (R15).
"""

from __future__ import annotations

import json
import logging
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
from bscode_studio.visuals.direct import TWO_D
from bscode_studio.visuals.spec import BACKDROP_KINDS, WORLD_KINDS, Engine
from bscode_studio.visuals.store import CLIP_FPS, frames_dir, image_path, load_visuals
from bscode_studio.voice.transcribe import Word
from bscode_studio.world.canvas import PAPER, SPACE
from bscode_studio.world.store import load_world

log = logging.getLogger(__name__)

LOG_TAIL_LINES = 40
WORLD_TIME = 3  # how much longer a video with a 3D world may take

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
    # A 3D world or mural: renders averaged per frame and its size, in times 540 x 960.
    world_samples: int = 12
    world_scale: float = 1.0
    flat_scale: float = 1.0

    test: ClassVar[RenderPreset]
    preview: ClassVar[RenderPreset]
    final: ClassVar[RenderPreset]


RenderPreset.test = RenderPreset(
    270, 480, 10, 120, world_samples=3, world_scale=0.5, flat_scale=0.5
)
RenderPreset.preview = RenderPreset(540, 960, 15, 600, world_samples=10, flat_scale=1.0)
RenderPreset.final = RenderPreset(
    1080, 1920, 30, 1800, world_samples=14, world_scale=1.5, flat_scale=2.0
)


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


def _drain(proc: subprocess.Popen[bytes]) -> bytes:
    """What a killed worker had printed; never waits long for a stuck pipe."""
    try:
        output, _ = proc.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        return b""
    return output


def _render_error(message: str, output: bytes) -> RenderError:
    tail = _tail(_decode(output))
    log.error("%s; last worker output:\n%s", message, tail)
    return RenderError(message, tail)


def effective_browsers_path(browsers_path: Path | None) -> str | None:
    """The user's own ``PLAYWRIGHT_BROWSERS_PATH`` wins over the configured folder. It goes in
    the job file, because the worker's environment is scrubbed."""
    from_env = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    return from_env or (str(browsers_path) if browsers_path is not None else None)


def run_worker(
    module: str,
    job: Mapping[str, Any],
    out: Path,
    *,
    timeout: float,
    partials: Sequence[Path] = (),
) -> Path:
    """Run ``python -m module <job.json>`` until it writes ``out``; cwd is ``out``'s folder.

    After ``timeout`` seconds, or if the caller is interrupted, the whole process tree
    (Chromium, ffmpeg) is killed. The last good ``out`` stays until the worker replaces it
    whole; a failed run removes ``<out>.part.mp4`` and ``partials``."""
    out = Path(out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    # One job file per output: a preview and a final of the same draft may render at once.
    job_path = out.parent / f"job-{out.stem}.json"
    job_path.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
    half_done = [out.with_name(out.stem + ".part.mp4"), *partials]
    before = out.stat().st_mtime_ns if out.is_file() else None

    popen_kwargs: dict[str, Any] = {
        "cwd": out.parent,
        "env": build_worker_env(),
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
    }
    if os.name != "nt":
        popen_kwargs["start_new_session"] = True

    proc = subprocess.Popen([sys.executable, "-m", module, str(job_path)], **popen_kwargs)
    try:
        output, _ = proc.communicate(timeout=timeout)
    except BaseException as exc:
        _kill_tree(proc)
        output = _drain(proc)
        for path in half_done:
            _unlink_quiet(path)
        if isinstance(exc, subprocess.TimeoutExpired):
            raise _render_error(f"render timeout after {timeout:g}s", output) from None
        raise

    if proc.returncode != 0:
        for path in half_done:
            _unlink_quiet(path)
        raise _render_error(f"render worker exited with code {proc.returncode}", output)
    if not out.is_file() or out.stat().st_mtime_ns == before:
        raise _render_error("render worker finished but produced no video", output)
    return out


def _backdrops(sb: Storyboard, mdir: Path) -> dict[str, dict[str, Any]]:
    """AI backdrops saved next to the video, for the scenes that can carry one."""
    kinds = {b.id: b.kind for b in sb.beats}
    return {
        beat_id: {
            "source": str(frames_dir(mdir, beat_id) if v.frames else image_path(mdir, beat_id)),
            "frames": v.frames,
            "fps": CLIP_FPS,
            "travel": v.move == "camara" and not v.frames,
            "sway": v.move == "ambiente" and not v.frames,
        }
        for beat_id, v in load_visuals(mdir).items()
        if kinds.get(beat_id) in BACKDROP_KINDS and v.engine != Engine.claude
    }


def _sceneries(sb: Storyboard, mdir: Path, preset: RenderPreset) -> dict[str, dict[str, Any]]:
    """The 3D world and/or mural of the draft and the scenes shown with each, when they exist."""
    claude = {k: v for k, v in load_visuals(mdir).items() if v.engine == Engine.claude}
    by_canvas = {
        PAPER: {k for k, v in claude.items() if v.style == TWO_D},
        SPACE: {k for k, v in claude.items() if v.style != TWO_D},
    }
    views: dict[str, dict[str, Any]] = {}
    for key, canvas, extra in (
        ("world", SPACE, {"samples": preset.world_samples, "scale": preset.world_scale}),
        ("flat", PAPER, {"scale": preset.flat_scale}),
    ):
        beats = [b.id for b in sb.beats if b.id in by_canvas[canvas] and b.kind in WORLD_KINDS]
        scenery = load_world(mdir, canvas) if beats else None
        if scenery is not None:
            views[key] = {"world": scenery.model_dump(mode="json"), "beats": beats} | extra
    return views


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

    job = {
        "storyboard": sb.model_dump(mode="json"),
        "durations": list(durations),
        "out": str(out),
        "preset": {"width": preset.width, "height": preset.height, "fps": preset.fps},
        "custom_code": custom_code,
        "brand_dir": str(Path(brand_dir).resolve()),
        "words": [asdict(w) for w in words] if words is not None else None,
        "browsers_path": effective_browsers_path(browsers_path),
        "backdrops": _backdrops(sb, out.parent),
    }
    module = "bscode_studio.render.html.worker"
    sceneries = _sceneries(sb, out.parent, preset)
    if sceneries:
        timeout = preset.timeout * WORLD_TIME
        with_scenery = job | sceneries
        with_scenery["preset"] = {**job["preset"], "timeout": timeout}
        try:
            return run_worker(module, with_scenery, out, timeout=timeout)
        except RenderError as exc:  # never lose a draft for its scenery
            log.warning("rendering %s without its scenery: %s", out.name, exc)
    return run_worker(module, job, out, timeout=preset.timeout)
