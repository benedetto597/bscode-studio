"""Bake light balance and brand colors into the media so the on-screen script stays tiny."""

from __future__ import annotations

import numpy as np

from bscode_studio.brand import Brand
from bscode_studio.terminal_art.spec import COLS

LUMA = np.array([0.2126, 0.7152, 0.0722], np.float32)
_HUES = np.radians(np.array([25.0, 125.0, 215.0], np.float32))  # warm, green, cool
_SQRT3 = np.float32(np.sqrt(3.0))
_BLOCK = 60


def box_blur(img: np.ndarray, radius: int) -> np.ndarray:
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


def on_paper(lum: np.ndarray) -> bool:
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


def hex_rgb(value: str) -> np.ndarray:
    """``#rrggbb`` -> float32 RGB in 0..255."""
    return np.array([int(value[i : i + 2], 16) for i in (1, 3, 5)], np.float32)


def _smooth(a: np.ndarray, r: int) -> np.ndarray:
    """Flat areas become flat while edges stay sharp."""
    m = box_blur(a, r)
    e = np.clip(np.abs(a - m) / 0.07, 0.0, 1.0) ** 2
    return m + (a - m) * e


def _rank(a: np.ndarray, r: int, ufunc: np.ufunc) -> np.ndarray:
    """Separable running extremum over the last two axes, edges repeated."""
    out = a
    for axis in (-1, -2):
        pad = [(0, 0)] * out.ndim
        pad[axis] = (r, r)
        padded = np.pad(out, pad, mode="edge")
        n = out.shape[axis]
        sl = [slice(None)] * out.ndim
        sl[axis] = slice(0, n)
        acc = padded[tuple(sl)].copy()
        for shift in range(1, 2 * r + 1):
            sl[axis] = slice(shift, shift + n)
            ufunc(acc, padded[tuple(sl)], out=acc)
        out = acc
    return out


def _closing(a: np.ndarray, r: int) -> np.ndarray:
    """Fill the dark details narrower than ``2 * r`` pixels."""
    return _rank(_rank(a, r, np.maximum), r, np.minimum)


def bake(frames: np.ndarray, brand: Brand) -> np.ndarray:
    """Map ``(n, h, w, 3)`` uint8 frames into brand-lit RGB ready for the standalone script."""
    n, h, w, _ = frames.shape
    k = max(1, w // COLS)

    val = np.empty((n, h, w), np.float32)
    for i in range(0, n, _BLOCK):
        rgb = frames[i : i + _BLOCK].astype(np.float32) / 255.0
        val[i : i + _BLOCK] = 0.5 * (rgb @ LUMA) + 0.5 * rgb.max(axis=-1)

    if on_paper(val):
        val = 1.0 - val

    lo, hi = np.percentile(val[:: max(1, n // 40)], [2, 99.7])
    lo = min(float(lo), 0.12)
    span = max(float(hi) - lo, 0.15)
    val -= lo
    val /= span
    np.clip(val, 0.0, 1.0, out=val)

    mean = float(np.clip(val.mean(), 1e-3, 1.0 - 1e-6))
    gamma = np.float32(np.clip(np.log(0.30) / np.log(mean), 0.75, 1.5))

    families = (
        np.stack([hex_rgb(brand.warn), hex_rgb(brand.accent2), hex_rgb(brand.accent)]) / 255.0
    )
    accent = hex_rgb(brand.accent) / 255.0
    fg = hex_rgb(brand.fg) / 255.0
    bg = hex_rgb(brand.bg)

    out = np.empty_like(frames)
    for i in range(0, n, _BLOCK):
        vb = val[i : i + _BLOCK] ** gamma
        a = _smooth(_smooth(vb, k), 3 * k)
        d = 0.6 * (a - box_blur(a, 10 * k)) + 0.7 * (a - box_blur(a, 2 * k))
        holes = np.maximum(_closing(vb, 2 * k) - vb - 0.05, 0.0)
        light = (
            np.clip(a + np.maximum(d, 0.0) + 0.35 * np.minimum(d, 0.0) - 2.0 * holes, 0.0, 1.0)
            ** 0.6
        )

        rgb = frames[i : i + _BLOCK].astype(np.float32) / 255.0
        blurred = box_blur(np.moveaxis(rgb, -1, 1), k)
        r, g, b = blurred[:, 0], blurred[:, 1], blurred[:, 2]
        top = np.maximum(np.maximum(r, g), b)
        low = np.minimum(np.minimum(r, g), b)
        hue = np.arctan2(_SQRT3 * (g - b), 2.0 * r - g - b)
        weight = np.maximum(0.0, np.cos(hue[..., None] - _HUES)) ** 4 + 1e-4
        weight /= weight.sum(axis=-1, keepdims=True)

        vivid = np.clip(((top - low) / (top + 0.03) - 0.12) / 0.25, 0.0, 1.0)[..., None]
        light3 = light[..., None]
        pale = accent + (fg - accent) * np.clip((light3 - 0.45) / 0.35, 0.0, 1.0)
        tone = vivid * (weight @ families) + (1.0 - vivid) * pale
        tone = tone + (1.0 - tone) * 0.18 * np.clip((light3 - 0.85) / 0.15, 0.0, 1.0)
        tone = tone / np.maximum(tone.max(axis=-1, keepdims=True), 1e-6)

        pixel = tone * light3 * 255.0 + 2.0 * bg * (1.0 - light3) ** 3
        out[i : i + _BLOCK] = np.clip(np.round(pixel), 0.0, 255.0).astype(np.uint8)
    return out
