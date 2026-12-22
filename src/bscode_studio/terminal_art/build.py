"""From a reference file to an art folder: the looped media plus the script that draws it."""

from __future__ import annotations

import io
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np
from PIL import Image

from bscode_studio.terminal_art.loop import close_loop, find_loop
from bscode_studio.terminal_art.script import ScriptNames, build_script
from bscode_studio.terminal_art.source import Reference, load_clip, load_still
from bscode_studio.terminal_art.spec import FPS, TerminalArtError
from bscode_studio.voice.clean import _resolve as resolve_binary

STILL_SECONDS = 10.0
FLIPBOOK_FRAMES = 12
CHOSEN_SHIFT = 1.0  # when Edgar picks the second, the loop may begin up to 1 s later


@dataclass(frozen=True)
class Loop:
    """The part of the reference that will be drawn, before it has a name."""

    kind: Literal["still", "clip"]
    seconds: float
    start: float  # second of the reference where the loop begins
    media: Image.Image | np.ndarray


@dataclass(frozen=True)
class Art:
    script: Path
    seconds: float
    start: float


def _write_clip(frames: np.ndarray, path: Path) -> None:
    _, h, w, _ = frames.shape
    cmd = [resolve_binary("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y"]
    cmd += ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(FPS), "-i", "-"]
    cmd += ["-c:v", "libx264", "-preset", "slow", "-crf", "8", "-pix_fmt", "yuv444p", str(path)]
    proc = subprocess.run(cmd, input=frames.tobytes(), capture_output=True, check=False)
    if proc.returncode != 0:
        tail = proc.stderr.decode(errors="replace")[-300:]
        raise TerminalArtError(f"No pude preparar el bucle: {tail}")


def pick_loop(ref: Reference, start: float | None = None) -> Loop:
    """Choose and close the loop. ``start`` is the second Edgar asked for, if any."""
    if ref.kind == "still":
        return Loop("still", STILL_SECONDS, 0.0, load_still(ref))
    frames = load_clip(ref, start or 0.0)
    if len(frames) < FLIPBOOK_FRAMES:  # a GIF of two or three pictures
        frames = np.tile(frames, (6, 1, 1, 1))
    plan = find_loop(frames, max_shift=None if start is None else CHOSEN_SHIFT)
    begin = (start or 0.0) + plan.start / FPS
    return Loop("clip", plan.seconds, begin, close_loop(frames, plan))


def loop_preview(loop: Loop) -> bytes:
    """What the author looks at: the picture, or three moments of the loop side by side."""
    if isinstance(loop.media, np.ndarray):
        n = len(loop.media)
        image = Image.fromarray(np.hstack([loop.media[n * k // 6] for k in (1, 3, 5)]))
        image = image.resize((image.width * 2, image.height * 2), Image.Resampling.LANCZOS)
    else:
        image = loop.media
    out = io.BytesIO()
    image.save(out, "JPEG", quality=88)
    return out.getvalue()


def write_art(loop: Loop, names: ScriptNames, folder: Path) -> Art:
    """Write ``<func>.mp4|png`` and ``<func>.py`` in ``folder``."""
    folder = Path(folder)
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    if isinstance(loop.media, np.ndarray):
        _write_clip(loop.media, folder / f"{names.func}.mp4")
    else:
        loop.media.save(folder / f"{names.func}.png")
    script = folder / names.filename
    script.write_text(build_script(names, loop.kind, loop.seconds), encoding="utf-8", newline="\n")
    return Art(script, loop.seconds, loop.start)
