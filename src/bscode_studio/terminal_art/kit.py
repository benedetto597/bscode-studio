"""The ``terminal`` module: everything the script on screen imports.

The worker runs that script for real, so these names are the public vocabulary of the videos:
``clip``/``still`` read the reference as a grid of cells, ``shade`` turns light into a density
ramp, ``weave`` writes a word across the grid, ``brand`` maps colors to the brand palette and
``loop`` registers the function that draws the frame at second ``t``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

from bscode_studio.brand import Brand
from bscode_studio.terminal_art.source import _decode, _probe_clip
from bscode_studio.terminal_art.spec import SAMPLE, TerminalArtError

Draw = Callable[[float], tuple[np.ndarray, np.ndarray]]

TARGET_LIGHT = 0.24  # mean light of a scene: a terminal is mostly dark
KNEE = 0.62  # above this light a cell moves from its brand hue to the foreground color
_HUES = np.radians([25.0, 125.0, 215.0])  # warm, green, cool


@dataclass(frozen=True)
class Frame:
    light: np.ndarray  # (rows, cols) 0..1
    color: np.ndarray  # (rows, cols, 3) 0..1, as in the reference


@dataclass
class _Context:
    folder: Path = Path(".")
    palette: Brand = Brand()
    draw: Draw | None = None
    seconds: float = 0.0
    fps: int = 30


_ctx = _Context()
_cache: dict[tuple, object] = {}


def start(folder: Path, palette: Brand) -> None:
    """Point the module at one art folder (called by the renderer before running a script)."""
    global _ctx
    _ctx = _Context(folder=Path(folder), palette=palette)
    _cache.clear()


def registered() -> tuple[Draw, float, int]:
    if _ctx.draw is None:
        raise TerminalArtError("the script registered no @loop function")
    return _ctx.draw, _ctx.seconds, _ctx.fps


def _box_blur(img: np.ndarray, radius: int) -> np.ndarray:
    """Mean filter over the last two axes, edges repeated."""
    out = img
    for axis in (-1, -2):
        pad = [(0, 0)] * out.ndim
        pad[axis] = (radius + 1, radius)
        total = np.cumsum(np.pad(out, pad, mode="edge"), axis=axis, dtype=np.float64)
        n = out.shape[axis]
        hi = np.take(total, np.arange(2 * radius + 1, 2 * radius + 1 + n), axis=axis)
        lo = np.take(total, np.arange(n), axis=axis)
        out = ((hi - lo) / (2 * radius + 1)).astype(np.float32)
    return out


def _on_paper(lum: np.ndarray) -> bool:
    """A plain bright border means dark subject on white: show it in dark mode."""
    edge = max(1, lum.shape[-2] // 14)
    ring = np.concatenate(
        [
            part.ravel()
            for part in (
                lum[..., :edge, :],
                lum[..., -edge:, :],
                lum[..., :, :edge],
                lum[..., :, -edge:],
            )
        ]
    )
    return bool(np.median(ring) > 0.8 and (ring > 0.7).mean() > 0.85)


def _light(rgb: np.ndarray, radius: int) -> np.ndarray:
    """Light 0..1 with one tone curve for the whole loop, so it never flickers."""
    lum = rgb @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    if _on_paper(lum):
        lum = 1.0 - lum
    detail = lum - _box_blur(lum, radius) + 0.8 * (lum - _box_blur(lum, max(1, radius // 4)))
    # Brighten edges a lot, darken around them a little: flat dark areas must stay empty.
    lum = lum + 0.7 * np.maximum(detail, 0) + 0.15 * np.minimum(detail, 0)
    lo, hi = np.percentile(lum[:: max(1, len(lum) // 40)] if lum.ndim == 3 else lum, [12, 99.6])
    light = np.clip((lum - lo) / max(hi - lo, 0.04), 0.0, 1.0)
    curves = np.linspace(0.55, 3.2, 28)
    sample = light.ravel()[:: max(1, light.size // 20_000)]
    means = np.array([(sample**g).mean() for g in curves])
    return light ** float(curves[int(np.argmin(np.abs(means - TARGET_LIGHT)))])


def _pool(img: np.ndarray, rows: int, cols: int) -> np.ndarray:
    ky, kx = img.shape[-3] // rows, img.shape[-2] // cols
    shape = (*img.shape[:-3], rows, ky, cols, kx, img.shape[-1])
    return img.reshape(shape).mean(axis=(-4, -2), dtype=np.float32)


def clip(name: str, t: float, cols: int, rows: int) -> Frame:
    """The frame of the looped clip at second ``t``; it wraps around at the end."""
    key = ("clip", name, cols, rows)
    if key not in _cache:
        path = _ctx.folder / name
        size = (cols * SAMPLE, rows * SAMPLE)
        ref = _probe_clip(path)
        raw = _decode(path, f"scale={size[0]}:{size[1]}:flags=area", size, 0.0, ref.duration + 1)
        color = np.concatenate(
            [_pool(raw[i : i + 64], rows, cols) / 255 for i in range(0, len(raw), 64)]
        )
        _cache[key] = (_light(color, 6), (color * 255).astype(np.uint8))
    light, color = _cache[key]  # type: ignore[misc]
    i = round(t * _ctx.fps) % len(light)
    return Frame(light[i], color[i].astype(np.float32) / 255)


@dataclass(frozen=True)
class Still:
    light: np.ndarray
    color: np.ndarray
    cols: int
    rows: int

    def sway(self, turn: float) -> Frame:
        """The picture breathing: slow zoom, a gentle current and a sweep of light. Every
        motion completes whole cycles per ``turn``, so turn 1 is exactly turn 0."""
        tau = 2 * np.pi
        p = turn % 1.0
        n = SAMPLE
        v, u = np.meshgrid(
            (np.arange(self.rows * n) + 0.5) / (self.rows * n),
            (np.arange(self.cols * n) + 0.5) / (self.cols * n),
            indexing="ij",
        )
        zoom = 1.10 + 0.04 * np.cos(tau * p)
        x = 0.5 + (u - 0.5) / zoom + 0.012 * np.sin(tau * p)
        y = 0.5 + (v - 0.5) / zoom + 0.009 * np.sin(2 * tau * p)
        x = x + 0.0065 * np.sin(tau * (2.5 * v + 2 * p))
        y = y + 0.0055 * np.sin(tau * (2.0 * u + 3 * p))
        layers = np.dstack([self.light, self.color])
        cell = _pool(_bilinear(layers, x, y), self.rows, self.cols)
        diagonal = _pool(((u + v) / 2)[..., None], self.rows, self.cols)[..., 0]
        gap = (diagonal - 2 * p + 0.5) % 1.0 - 0.5
        light = cell[..., 0] * (0.86 + 0.5 * np.exp(-((gap / 0.11) ** 2)))
        phase = np.random.default_rng(7).random(light.shape)
        light = light + 0.07 * np.sin(tau * (4 * p + phase)) * (light > 0.06)
        return Frame(np.clip(light, 0, 1).astype(np.float32), cell[..., 1:])


def _bilinear(img: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    h, w = img.shape[:2]
    fx = np.clip(x * w - 0.5, 0, w - 1.001)
    fy = np.clip(y * h - 0.5, 0, h - 1.001)
    ix, iy = fx.astype(int), fy.astype(int)
    ax, ay = (fx - ix)[..., None], (fy - iy)[..., None]
    top = img[iy, ix] * (1 - ax) + img[iy, ix + 1] * ax
    low = img[iy + 1, ix] * (1 - ax) + img[iy + 1, ix + 1] * ax
    return (top * (1 - ay) + low * ay).astype(np.float32)


def still(name: str, cols: int, rows: int) -> Still:
    key = ("still", name, cols, rows)
    if key not in _cache:
        with Image.open(_ctx.folder / name) as img:
            color = np.asarray(img.convert("RGB"), np.float32) / 255
        _cache[key] = Still(_light(color, max(6, img.height // 17)), color, cols, rows)
    return _cache[key]  # type: ignore[return-value]


def shade(light: np.ndarray, ramp: str) -> np.ndarray:
    """One character per cell: the brighter the cell, the denser the character."""
    glyphs = np.array(list(ramp), dtype="<U1")
    index = (np.clip(light, 0, 1) * len(glyphs)).astype(int)
    return glyphs[np.minimum(index, len(glyphs) - 1)]


def weave(word: str, cols: int, rows: int) -> np.ndarray:
    """``word`` written over and over along each row, staggered so it never makes columns."""
    letters = np.array(list(word), dtype="<U1")
    r, c = np.mgrid[0:rows, 0:cols]
    return letters[(c + 7 * r) % len(letters)]


def _hex(value: str) -> np.ndarray:
    return np.array([int(value[i : i + 2], 16) for i in (1, 3, 5)], np.float32)


def brand(frame: Frame) -> np.ndarray:
    """Brand color per cell: the reference decides the hue family, its light the strength."""
    palette = _ctx.palette
    # Color is read a little blurred, so a surface keeps one hue instead of sparkling.
    r, g, b = _box_blur(np.moveaxis(frame.color, -1, 0), 2)
    top, low = np.maximum(np.maximum(r, g), b), np.minimum(np.minimum(r, g), b)
    hue = np.arctan2(np.sqrt(3.0) * (g - b), 2 * r - g - b)
    weight = np.maximum(0.0, np.cos(hue[..., None] - _HUES)) ** 4 + 1e-4
    weight /= weight.sum(axis=-1, keepdims=True)
    families = np.stack([_hex(palette.warn), _hex(palette.accent2), _hex(palette.accent)])
    vivid = np.clip(((top - low) / (top + 0.03) - 0.07) / 0.13, 0, 1)[..., None]
    tone = vivid * (weight @ families) + (1 - vivid) * _hex(palette.accent)
    light = frame.light[..., None]
    base = _hex(palette.bg)
    body = base + (tone - base) * np.clip(0.30 + 0.95 * light / KNEE, 0, 1)
    glare = np.clip((light - KNEE * 0.6) / (1 - KNEE * 0.6), 0, 1) ** 1.25
    out = body + (_hex(palette.fg) - body) * glare
    return np.clip(np.round(out), 0, 255).astype(np.uint8)


def loop(seconds: float, fps: int) -> Callable[[Draw], Draw]:
    def register(draw: Draw) -> Draw:
        _ctx.draw, _ctx.seconds, _ctx.fps = draw, float(seconds), int(fps)
        return draw

    return register
