"""From a reference file to an art folder: the baked looped media plus the standalone script."""

from __future__ import annotations

import io
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np
from PIL import Image

from bscode_studio.brand import Brand
from bscode_studio.terminal_art.bake import bake
from bscode_studio.terminal_art.loop import close_loop, find_loop
from bscode_studio.terminal_art.script import ScriptNames, build_script
from bscode_studio.terminal_art.source import Reference, load_clip, load_still
from bscode_studio.terminal_art.spec import FPS

STILL_SECONDS = 10.0
FLIPBOOK_FRAMES = 12
CHOSEN_SHIFT = 1.0  # when Edgar picks the second, the loop may begin up to 1 s later
_DEFAULT_BRAND = Brand()
_BLOCK = 60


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


def _half(frames: np.ndarray) -> np.ndarray:
    """Average 2x2 pixel blocks (270 x 308 -> 135 x 154) before baking."""
    n, h, w, c = frames.shape
    out = np.empty((n, h // 2, w // 2, c), np.uint8)
    for i in range(0, n, _BLOCK):
        b = frames[i : i + _BLOCK]
        total = b[:, 0::2, 0::2].astype(np.uint16)
        total += b[:, 0::2, 1::2]
        total += b[:, 1::2, 0::2]
        total += b[:, 1::2, 1::2]
        total += 2
        total //= 4
        out[i : i + _BLOCK] = total
    return out


def _write_webp(frames: np.ndarray, path: Path) -> None:
    """Lossless animated WebP with one stored frame per video frame."""
    # libwebp merges consecutive bit-identical frames; flip one invisible corner bit to keep 1:1.
    images: list[Image.Image] = []
    prev: np.ndarray | None = None
    for frame in frames:
        if prev is not None and np.array_equal(frame, prev):
            frame = frame.copy()
            frame[-1, -1, 0] ^= 1
        images.append(Image.fromarray(frame))
        prev = frame
    images[0].save(
        path,
        save_all=True,
        append_images=images[1:],
        duration=33,
        loop=0,
        lossless=True,
        quality=60,
        method=2,
        kmin=0,
        kmax=0,
        minimize_size=False,
    )


def pick_loop(ref: Reference, start: float | None = None) -> Loop:
    """Choose and close the loop. ``start`` is the second Edgar asked for, if any."""
    if ref.kind == "still":
        return Loop("still", STILL_SECONDS, 0.0, load_still(ref))
    frames = load_clip(ref, start or 0.0)
    if len(frames) < FLIPBOOK_FRAMES:  # a GIF of two or three pictures
        frames = np.tile(frames, (6, 1, 1, 1))
    plan = find_loop(frames, max_shift=None if start is None else CHOSEN_SHIFT)
    begin = (start or 0.0) + plan.start / FPS
    closed = close_loop(frames, plan)
    if plan.repeats > 1:
        closed = np.tile(closed, (plan.repeats, 1, 1, 1))
    return Loop("clip", len(closed) / FPS, begin, closed)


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


def write_art(loop: Loop, names: ScriptNames, folder: Path, brand: Brand = _DEFAULT_BRAND) -> Art:
    """Bake and write ``<func>.webp|png`` and ``<func>.py`` in ``folder``."""
    folder = Path(folder)
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    if isinstance(loop.media, np.ndarray):
        baked = bake(_half(loop.media), brand)
        _write_webp(baked, folder / f"{names.func}.webp")
    else:
        baked = bake(np.asarray(loop.media.convert("RGB"))[None], brand)[0]
        Image.fromarray(baked).save(folder / f"{names.func}.png")
    script = folder / names.filename
    script.write_text(build_script(names, loop.kind, loop.seconds), encoding="utf-8", newline="\n")
    return Art(script, loop.seconds, loop.start)
