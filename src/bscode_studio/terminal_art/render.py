"""Draw the loop: run the script, print its characters, scroll its code, encode the video.

Everything is numpy and Pillow. It runs in the shared subprocess worker (see ``worker.py``), so
a hung render can be killed and no secret of the app reaches it."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import types
from collections import deque
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from bscode_studio.brand import load_brand
from bscode_studio.render.engine import run_worker
from bscode_studio.terminal_art import kit
from bscode_studio.terminal_art.audio import AudioCut, mux
from bscode_studio.terminal_art.spec import (
    ART_H,
    ART_W,
    CELL_H,
    CELL_W,
    COLS,
    ROWS,
    H,
    TerminalArtError,
    W,
)
from bscode_studio.terminal_art.window import MONO_BOLD, EditorWindow
from bscode_studio.voice.clean import _resolve as resolve_binary

WORKER = "bscode_studio.terminal_art.worker"
RENDER_TIMEOUT = 900
MAX_THREADS = 4
GLYPH_PX = 13
GLOW = 0.30
MAX_RATE = "16M"  # Instagram refuses Reels above 25 Mbps; this texture would go past it


class Atlas:
    """Characters rendered once and looked up by code point."""

    def __init__(self, font: Path) -> None:
        face = ImageFont.truetype(str(font), GLYPH_PX)
        self.slots = np.zeros(0x110000, np.int32)  # anything unknown prints as a blank
        glyphs = [np.zeros((CELL_H, CELL_W), np.float32)]
        for code in range(0x21, 0x7F):
            cell = Image.new("L", (CELL_W, CELL_H), 0)
            ImageDraw.Draw(cell).text(
                (CELL_W / 2, CELL_H - 2.5), chr(code), font=face, fill=255, anchor="ms"
            )
            self.slots[code] = len(glyphs)
            glyphs.append(np.asarray(cell, np.float32) / 255)
        self.stack = np.stack(glyphs)

    def alpha(self, chars: np.ndarray) -> np.ndarray:
        """(rows, cols) characters -> (ART_H, ART_W) coverage."""
        codes = np.ascontiguousarray(chars.astype("<U1")).view(np.uint32).reshape(chars.shape)
        cells = self.stack[self.slots[codes]]
        return cells.transpose(0, 2, 1, 3).reshape(ART_H, ART_W)


def run_script(path: Path) -> tuple[kit.Draw, float, int]:
    """Execute the program shown on screen; it registers its ``@loop`` function."""
    module = types.ModuleType("terminal")
    for name in ("brand", "clip", "loop", "shade", "still", "weave"):
        setattr(module, name, getattr(kit, name))
    before = sys.modules.get("terminal")
    sys.modules["terminal"] = module
    try:
        exec(compile(path.read_text(encoding="utf-8"), path.name, "exec"), {"__name__": path.stem})
    finally:
        if before is None:
            del sys.modules["terminal"]
        else:
            sys.modules["terminal"] = before
    return kit.registered()


class Scene:
    """Every frame of one draft: ``frame(i)`` is a (1920, 1080, 3) uint8 image."""

    def __init__(self, script: Path, brand_dir: Path) -> None:
        self.brand = load_brand(brand_dir / "brand.toml")
        kit.start(script.parent, self.brand)
        self.draw, self.seconds, self.fps = run_script(script)
        self.frames = round(self.seconds * self.fps)
        self.atlas = Atlas(brand_dir / MONO_BOLD)
        source = script.read_text(encoding="utf-8")
        self.window = EditorWindow(source, script.name, self.seconds, brand_dir, self.brand)
        self.base = np.asarray(self.window.chrome)
        self.art = self.base[:ART_H].astype(np.float32)
        rows = np.arange(ROWS, dtype=np.float32)
        self.edge = np.clip((ROWS - 0.5 - rows) / 7, 0, 1)[:, None]  # melts into the window
        self.fade = np.repeat(self.edge, CELL_H, axis=0)

    def frame(self, i: int) -> np.ndarray:
        t = (i % self.frames) / self.fps
        chars, rgb = self.draw(t)
        if chars.shape != (ROWS, COLS) or rgb.shape != (ROWS, COLS, 3):
            raise TerminalArtError(f"the script must return a {COLS}x{ROWS} grid")
        ink = rgb.astype(np.float32)
        alpha = self.atlas.alpha(chars)
        alpha *= self.fade
        out = _grow(ink)
        out -= self.art
        out *= alpha[..., None]
        out += self.art
        out += self._glow(ink)
        np.clip(out, 0, 255, out=out)
        canvas = self.base.copy()
        canvas[:ART_H] = out  # truncates to uint8
        self.window.draw(canvas, t)
        return canvas

    def ordered(self) -> Iterator[np.ndarray]:
        """All frames in order, drawn by a few threads (numpy releases the GIL)."""
        self.frame(0)  # fills every cache before the threads share them
        workers = max(1, min(MAX_THREADS, (os.cpu_count() or 2) - 1))
        with ThreadPoolExecutor(workers) as pool:
            queue: deque[Future[np.ndarray]] = deque()
            try:
                for i in range(self.frames):
                    queue.append(pool.submit(self.frame, i))
                    if len(queue) > workers + 2:
                        yield queue.popleft().result()
                while queue:
                    yield queue.popleft().result()
            finally:
                for job in queue:
                    job.cancel()

    def _glow(self, ink: np.ndarray) -> np.ndarray:
        """Screen glow: the light of the characters spilling around them."""
        light = np.clip(ink.max(axis=-1, keepdims=True) / 255 - 0.22, 0, 1) * self.edge[..., None]
        halo = kit._box_blur(np.moveaxis(ink * light, -1, 0), 1)
        halo = np.moveaxis((halo + kit._box_blur(halo, 4)) / 2 * GLOW, 0, -1)
        small = Image.fromarray(np.clip(halo * 2, 0, 255).astype(np.uint8))
        return np.asarray(small.resize((ART_W, ART_H), Image.Resampling.BILINEAR), np.float32) / 2


def _grow(grid: np.ndarray) -> np.ndarray:
    return np.repeat(np.repeat(grid, CELL_H, axis=0), CELL_W, axis=1)


def capture(
    script: Path,
    out: Path,
    *,
    brand_dir: Path,
    poster: Path | None = None,
    audio: AudioCut | None = None,
    on_frame: Callable[[int, int], None] | None = None,
) -> Path:
    """The render itself, in this process (only the worker and the tests call it)."""
    scene = Scene(Path(script), Path(brand_dir))
    out = Path(out).resolve()
    with tempfile.TemporaryDirectory(prefix="terminal-art-") as tmp:
        raw = Path(tmp) / "video.mp4"
        cmd = [resolve_binary("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y"]
        cmd += ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(scene.fps)]
        cmd += ["-i", "-", "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"]
        cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", "19", "-maxrate", MAX_RATE]
        cmd += ["-bufsize", "32M", "-colorspace", "bt709", "-color_primaries", "bt709"]
        cmd += ["-color_trc", "bt709", "-color_range", "tv", str(raw)]
        with tempfile.TemporaryFile() as err:
            ff = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=err)
            assert ff.stdin is not None
            try:
                for i, image in enumerate(scene.ordered()):
                    ff.stdin.write(image.tobytes())
                    if on_frame is not None:
                        on_frame(i, scene.frames)
                ff.stdin.close()
                code = ff.wait(timeout=300)
            except BaseException:
                ff.kill()
                ff.wait()
                raise
            if code != 0:
                err.seek(0)
                raise RuntimeError(f"ffmpeg failed: {err.read().decode(errors='replace')[-400:]}")
        mux(raw, out, scene.seconds, audio)
    if poster is not None:
        poster = Path(poster).resolve()
        part = poster.with_name(poster.stem + ".part.png")
        Image.fromarray(scene.frame(poster_frame(scene))).save(part)
        part.replace(poster)
    return out


def poster_frame(scene: Scene) -> int:
    """The cover: the moment the last line of the program has just been typed."""
    last = len(scene.window.rows) - 1
    return max(0, int(float(scene.window.typing.starts[last + 1]) * scene.fps) - 1)


def render_terminal_video(
    script: Path,
    out: Path,
    *,
    brand_dir: Path,
    poster: Path | None = None,
    audio: AudioCut | None = None,
    timeout: float = RENDER_TIMEOUT,
) -> Path:
    """Render in the killable worker. Raises ``RenderError`` on failure or timeout."""
    poster = Path(poster).resolve() if poster is not None else None
    job = {
        "script": str(Path(script).resolve()),
        "out": str(Path(out).resolve()),
        "brand_dir": str(Path(brand_dir).resolve()),
        "poster": str(poster) if poster else None,
        "audio": {"path": str(Path(audio.path).resolve()), "start": audio.start} if audio else None,
    }
    partials = [poster.with_name(poster.stem + ".part.png")] if poster else []
    return run_worker(WORKER, job, Path(out), timeout=timeout, partials=partials)
