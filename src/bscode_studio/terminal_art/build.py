"""From a reference file to an art folder: the looped media plus the script that draws it."""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

from bscode_studio.terminal_art.loop import close_loop, find_loop
from bscode_studio.terminal_art.script import ScriptNames, build_script
from bscode_studio.terminal_art.source import Reference, load_clip, load_still
from bscode_studio.terminal_art.spec import FPS, MIN_SECONDS, TerminalArtError
from bscode_studio.voice.clean import _resolve as resolve_binary

STILL_SECONDS = 10.0
CHOSEN_SHIFT = 1.0  # when Edgar picks the second, the loop may begin up to 1 s later


def _write_clip(frames: np.ndarray, path: Path) -> None:
    _, h, w, _ = frames.shape
    cmd = [resolve_binary("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y"]
    cmd += ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(FPS), "-i", "-"]
    cmd += ["-c:v", "libx264", "-preset", "slow", "-crf", "8", "-pix_fmt", "yuv444p", str(path)]
    proc = subprocess.run(cmd, input=frames.tobytes(), capture_output=True, check=False)
    if proc.returncode != 0:
        tail = proc.stderr.decode(errors="replace")[-300:]
        raise TerminalArtError(f"No pude preparar el bucle: {tail}")


def build_art(ref: Reference, names: ScriptNames, folder: Path, start: float | None = None) -> Path:
    """Write ``<func>.mp4|png`` and ``<func>.py`` in ``folder``; returns the script's path."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    if ref.kind == "still":
        load_still(ref).save(folder / f"{names.func}.png")
        seconds = STILL_SECONDS
    else:
        frames = load_clip(ref, start or 0.0)
        plan = find_loop(frames, max_shift=None if start is None else CHOSEN_SHIFT)
        _write_clip(close_loop(frames, plan), folder / f"{names.func}.mp4")
        seconds = plan.seconds
    assert seconds >= MIN_SECONDS
    script = folder / names.filename
    script.write_text(build_script(names, ref.kind, seconds), encoding="utf-8", newline="\n")
    return script
