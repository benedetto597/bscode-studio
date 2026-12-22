"""Draw the loop: run the standalone script, parse its ANSI output, scroll its code, encode."""

from __future__ import annotations

import contextlib
import os
import re
import subprocess
import tempfile
import threading
from collections import deque
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from bscode_studio.brand import load_brand
from bscode_studio.render.engine import run_worker
from bscode_studio.terminal_art.audio import AudioCut, mux
from bscode_studio.terminal_art.bake import box_blur
from bscode_studio.terminal_art.spec import (
    ART_H,
    ART_W,
    CELL_H,
    CELL_W,
    COLS,
    FPS,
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
GLOW = 0.18
MAX_RATE = "16M"  # Instagram refuses Reels above 25 Mbps; this texture would go past it

_CELL = re.compile(r"\x1b\[48;2;(\d+;\d+;\d+)m\x1b\[38;2;(\d+;\d+;\d+)m([ -~])")
_CELL_FIXED = len("\x1b[48;2;m\x1b[38;2;m ")  # fixed chars around the two RGB triplets


@dataclass(frozen=True)
class _Program:
    draw: Callable[[float], str]
    frames: int
    fps: int
    media: tuple[Image.Image, ...]


class Atlas:
    """Characters rendered once and looked up by code point."""

    def __init__(self, font: Path) -> None:
        face = ImageFont.truetype(str(font), GLYPH_PX)
        self.slots = np.zeros(0x110000, np.int32)  # anything unknown prints as a blank
        glyphs = [np.zeros((CELL_H, CELL_W), np.float32)]
        for code in range(0x21, 0x7F):
            cell = Image.new("L", (CELL_W, CELL_H), 0)
            ImageDraw.Draw(cell).text(
                (CELL_W / 2, CELL_H - 4), chr(code), font=face, fill=255, anchor="ms"
            )
            self.slots[code] = len(glyphs)
            glyphs.append(np.asarray(cell, np.float32) / 255)
        self.stack = np.stack(glyphs)

    def alpha(self, chars: np.ndarray) -> np.ndarray:
        """(rows, cols) characters -> (ART_H, ART_W) coverage."""
        codes = np.ascontiguousarray(chars.astype("<U1")).view(np.uint32).reshape(chars.shape)
        cells = self.stack[self.slots[codes]]
        return cells.transpose(0, 2, 1, 3).reshape(ART_H, ART_W)


@contextlib.contextmanager
def _terminal(cols: int, lines: int) -> Iterator[None]:
    saved = {name: os.environ.get(name) for name in ("COLUMNS", "LINES")}
    os.environ["COLUMNS"], os.environ["LINES"] = str(cols), str(lines)
    try:
        yield
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def run_script(path: Path) -> _Program:
    """Execute the standalone program in its folder with the canvas terminal size."""
    path = Path(path).resolve()
    source = path.read_text(encoding="utf-8")
    namespace: dict[str, object] = {"__name__": path.stem}
    with _terminal(COLS, ROWS + 2), contextlib.chdir(path.parent):
        exec(compile(source, path.name, "exec"), namespace)
    media = tuple(v for v in namespace.values() if isinstance(v, Image.Image))
    draw = namespace.get(path.stem)
    if not callable(draw) or not media:
        for img in media:
            img.close()
        raise TerminalArtError(f"El programa no define {path.stem}(t) ni abre su imagen")
    frames = (
        round(float(namespace["SECONDS"]) * FPS)  # type: ignore[arg-type]
        if "SECONDS" in namespace
        else int(getattr(media[0], "n_frames", 1))
    )
    return _Program(draw=draw, frames=frames, fps=FPS, media=media)


def parse_ansi(text: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Parse ANSI 24-bit text into ``(chars, fg, bg)`` of exact shape ``(ROWS, COLS)``."""
    err = TerminalArtError(f"El programa no imprimió una cuadrícula de {COLS}x{ROWS}")
    lines = text.removeprefix("\x1b[H").split("\x1b[0m\n")
    if len(lines) != ROWS + 1 or lines.pop() != "":
        raise err
    bgs: list[str] = []
    fgs: list[str] = []
    chars: list[str] = []
    for line in lines:
        cells = _CELL.findall(line)
        if len(cells) != COLS or sum(
            len(b) + len(f) for b, f, _ in cells
        ) + COLS * _CELL_FIXED != len(line):
            raise err
        b_col, f_col, c_col = zip(*cells, strict=True)
        bgs.append(";".join(b_col))
        fgs.append(";".join(f_col))
        chars.append("".join(c_col))
    bg = np.fromstring(";".join(bgs), dtype=np.int32, sep=";")
    fg = np.fromstring(";".join(fgs), dtype=np.int32, sep=";")
    if (
        bg.size != ROWS * COLS * 3
        or fg.size != ROWS * COLS * 3
        or bg.min() < 0
        or bg.max() > 255
        or fg.min() < 0
        or fg.max() > 255
    ):
        raise err
    return (
        np.frombuffer("".join(chars).encode("utf-32-le"), dtype="<U1").reshape(ROWS, COLS),
        fg.astype(np.uint8).reshape(ROWS, COLS, 3),
        bg.astype(np.uint8).reshape(ROWS, COLS, 3),
    )


class Scene:
    """Every frame of one draft: ``frame(i)`` is a (1920, 1080, 3) uint8 image."""

    def __init__(self, script: Path, brand_dir: Path) -> None:
        script = Path(script)
        brand_dir = Path(brand_dir)
        self.brand = load_brand(brand_dir / "brand.toml")
        program = run_script(script)
        self._draw = program.draw
        self._media = program.media
        self._lock = threading.Lock()
        self.frames = program.frames
        self.fps = program.fps
        self.seconds = self.frames / self.fps
        self.atlas = Atlas(brand_dir / MONO_BOLD)
        source = script.read_text(encoding="utf-8")
        self.window = EditorWindow(source, script.name, self.seconds, brand_dir, self.brand)
        self.base = np.asarray(self.window.chrome)
        self.art = self.base[:ART_H].astype(np.float32)
        rows = np.arange(ROWS, dtype=np.float32)
        self.edge = np.clip((ROWS - 0.5 - rows) / 7, 0, 1)[:, None]  # melts into the window
        self.fade = np.repeat(self.edge, CELL_H, axis=0)[..., None]

    def text(self, i: int) -> str:
        """ANSI text emitted by the script at the middle of frame ``i``."""
        t = ((i % self.frames) + 0.5) / self.fps
        with self._lock:
            return self._draw(t)

    def grid(self, i: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """``(chars, fg, bg)`` parsed from ``text(i)``."""
        return parse_ansi(self.text(i))

    def _draw_frame(self, text: str, t: float) -> np.ndarray:
        chars, fg, bg = parse_ansi(text)
        fg_f = fg.astype(np.float32)
        out = _grow(bg.astype(np.float32))
        out += (_grow(fg_f) - out) * self.atlas.alpha(chars)[..., None]
        out -= self.art
        out *= self.fade
        out += self.art
        out += self._glow(fg_f)
        np.clip(out, 0, 255, out=out)
        canvas = self.base.copy()
        canvas[:ART_H] = out  # truncates to uint8
        self.window.draw(canvas, t)
        return canvas

    def frame(self, i: int) -> np.ndarray:
        return self._draw_frame(self.text(i), (i % self.frames) / self.fps)

    def ordered(self) -> Iterator[np.ndarray]:
        """Produce texts sequentially in one thread; parse and draw in a worker pool."""
        workers = max(1, min(MAX_THREADS, (os.cpu_count() or 2) - 1))
        with ThreadPoolExecutor(workers) as pool:
            queue: deque[Future[np.ndarray]] = deque()
            try:
                for i in range(self.frames):
                    text = self.text(i)
                    queue.append(pool.submit(self._draw_frame, text, i / self.fps))
                    if len(queue) > workers + 2:
                        yield queue.popleft().result()
                while queue:
                    yield queue.popleft().result()
            finally:
                for job in queue:
                    job.cancel()

    def close(self) -> None:
        """Close open media handles so the art folder can be replaced on Windows."""
        with self._lock:
            for img in self._media:
                img.close()
            self._media = ()

    def _glow(self, ink: np.ndarray) -> np.ndarray:
        """Screen glow: the light of the characters spilling around them."""
        light = np.clip(ink.max(axis=-1, keepdims=True) / 255 - 0.22, 0, 1) * self.edge[..., None]
        halo = box_blur(np.moveaxis(ink * light, -1, 0), 1)
        halo = np.moveaxis((halo + box_blur(halo, 4)) / 2 * GLOW, 0, -1)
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
    try:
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
                    msg = err.read().decode(errors="replace")[-400:]
                    raise RuntimeError(f"ffmpeg failed: {msg}")
            mux(raw, out, scene.seconds, audio)
        if poster is not None:
            poster = Path(poster).resolve()
            part = poster.with_name(poster.stem + ".part.png")
            Image.fromarray(scene.frame(poster_frame(scene))).save(part)
            part.replace(poster)
    finally:
        scene.close()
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
