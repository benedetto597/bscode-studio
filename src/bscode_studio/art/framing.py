"""Camera framing over still artwork photos: always inside, sharp, and unhurried."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
from PIL import Image

MIN_WINDOW = 540  # twice its size on the screen: still sharp, also in photos sent by chat
MAX_SPEED = 0.25
WHOLE_FROM = 0.94
PUSH = 0.92

_ASPECT = 9.0 / 16.0
_FPS = 30
_ANALYSIS_SIDE = 400
_COLOR_SIDE = 64
_EMPTY_P90 = 3.0
_EMPTY_LIGHT = 24.0  # a shadow on bare paper changes its light less than this...
_EMPTY_COLOR = 6.0  # ...and hardly its color; a soft wash does one of the two
_SAME_VIEW = 0.55  # two windows that share more than this are the same picture
_VIEWS = frozenset({"whole", "detail", "travel"})

View = Literal["whole", "detail", "travel"]


@dataclass(frozen=True)
class Spot:
    """Centre and width of a 9:16 camera window as fractions of the photo."""

    x: float
    y: float
    width: float

    def as_dict(self) -> dict[str, float]:
        """Serialize this spot as a plain JSON-friendly dict."""
        return {"x": float(self.x), "y": float(self.y), "width": float(self.width)}


@dataclass(frozen=True)
class Framing:
    """How a camera moves over a photo: whole work, a detail push-in, or a travel."""

    view: View = "whole"
    a: Spot | None = None
    b: Spot | None = None

    def as_dict(self) -> dict[str, Any]:
        """Serialize this framing as a plain JSON-friendly dict."""
        data: dict[str, Any] = {"view": self.view}
        if self.a is not None:
            data["a"] = self.a.as_dict()
        if self.b is not None:
            data["b"] = self.b.as_dict()
        return data


WHOLE = Framing()


def _finite_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    out = float(value)
    return out if math.isfinite(out) else None


def _spot_from_dict(raw: Any) -> Spot | None:
    if not isinstance(raw, Mapping):
        return None
    x = _finite_float(raw.get("x"))
    y = _finite_float(raw.get("y"))
    width = _finite_float(raw.get("width"))
    if x is None or y is None or width is None:
        return None
    return Spot(x, y, width)


def _spot_is_finite(spot: Spot | None) -> bool:
    if spot is None:
        return False
    return all(
        not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v)
        for v in (spot.x, spot.y, spot.width)
    )


def from_dict(raw: Any) -> Framing:
    """Parse a serialized framing, falling back to :data:`WHOLE` on missing or invalid input."""
    if not isinstance(raw, Mapping):
        return WHOLE
    view = raw.get("view")
    if view not in _VIEWS:
        return WHOLE
    if view == "whole":
        return WHOLE
    a = _spot_from_dict(raw.get("a"))
    if a is None:
        return WHOLE
    if view == "detail":
        return Framing("detail", a)
    b = _spot_from_dict(raw.get("b"))
    if b is None:
        return WHOLE
    return Framing("travel", a, b)


def _smoothstep(t: float) -> float:
    return 3.0 * t * t - 2.0 * t * t * t


def limits(size: tuple[int, int]) -> tuple[float, float] | None:
    """Return ``(narrowest, widest)`` 9:16 window width fractions, or None if too small."""
    width, height = size
    if width <= 0 or height <= 0:
        return None
    widest = min(1.0, (height * _ASPECT) / width)
    narrowest = MIN_WINDOW / width
    if narrowest > PUSH * widest:
        return None
    return (narrowest, widest)


def _clamp_spot(spot: Spot, size: tuple[int, int], min_w: float, max_w: float) -> Spot:
    width, height = size
    w = max(min_w, min(max_w, float(spot.width)))
    h_frac = w * (width / height) / _ASPECT
    half_w = min(0.5, w / 2.0)
    half_h = min(0.5, h_frac / 2.0)
    x = max(half_w, min(1.0 - half_w, float(spot.x)))
    y = max(half_h, min(1.0 - half_h, float(spot.y)))
    return Spot(x, y, w)


def settle(framing: Framing, size: tuple[int, int], seconds: float) -> Framing:
    """Clamp ``framing`` so every window is inside ``size``, sharp, and within :data:`MAX_SPEED`."""
    if framing.view == "whole":
        return WHOLE
    bound = limits(size)
    if bound is None:
        return WHOLE
    narrowest, widest = bound

    if framing.view == "detail":
        if not _spot_is_finite(framing.a):
            return WHOLE
        assert framing.a is not None
        return Framing("detail", _clamp_spot(framing.a, size, narrowest / PUSH, widest))

    if framing.view == "travel":
        if not _spot_is_finite(framing.a) or not _spot_is_finite(framing.b):
            return WHOLE
        assert framing.a is not None and framing.b is not None
        a = _clamp_spot(framing.a, size, narrowest, widest)
        b = _clamp_spot(framing.b, size, narrowest, widest)

        frames = (
            max(1, round(float(seconds) * _FPS)) if math.isfinite(seconds) and seconds > 0 else 1
        )
        if frames > 1:
            steps = frames - 1
            aspect_scale = (size[0] / size[1]) / _ASPECT
            min_w = min(a.width, b.width)
            min_h = min_w * aspect_scale
            dw = abs(b.width - a.width)
            dx_screens = (abs(b.x - a.x) + dw / 2.0) / min_w
            dy_screens = (abs(b.y - a.y) + dw * aspect_scale / 2.0) / min_h
            peak = max(dx_screens, dy_screens) * (1.5 / steps) * _FPS
            if peak > MAX_SPEED * (1.0 + 1e-12):
                factor = MAX_SPEED / peak
                mid_x = (a.x + b.x) / 2.0
                mid_y = (a.y + b.y) / 2.0
                mid_w = (a.width + b.width) / 2.0
                a = Spot(
                    mid_x + (a.x - mid_x) * factor,
                    mid_y + (a.y - mid_y) * factor,
                    mid_w + (a.width - mid_w) * factor,
                )
                b = Spot(
                    mid_x + (b.x - mid_x) * factor,
                    mid_y + (b.y - mid_y) * factor,
                    mid_w + (b.width - mid_w) * factor,
                )
        return Framing("travel", a, b)

    return WHOLE


def _pixel_box(
    cx: float, cy: float, w_frac: float, size: tuple[int, int]
) -> tuple[float, float, float, float]:
    width, height = float(size[0]), float(size[1])
    max_win_w = min(width, height * _ASPECT)
    win_w = min(max_win_w, max(1e-6, w_frac * width))
    win_h = win_w / _ASPECT
    left = max(0.0, min(max(0.0, width - win_w), cx * width - win_w / 2.0))
    top = max(0.0, min(max(0.0, height - win_h), cy * height - win_h / 2.0))
    return (left, top, left + win_w, top + win_h)


def windows(
    framing: Framing, size: tuple[int, int], frames: int
) -> list[tuple[float, float, float, float]]:
    """Return one ``(left, top, right, bottom)`` 9:16 pixel box per frame."""
    if frames <= 0:
        return []
    us = [1.0] if frames == 1 else [_smoothstep(i / (frames - 1)) for i in range(frames)]

    if framing.view == "detail" and framing.a is not None:
        a = framing.a
        return [_pixel_box(a.x, a.y, a.width * (1.0 - (1.0 - PUSH) * u), size) for u in us]

    if framing.view == "travel" and framing.a is not None and framing.b is not None:
        a, b = framing.a, framing.b
        return [
            _pixel_box(
                a.x + (b.x - a.x) * u,
                a.y + (b.y - a.y) * u,
                a.width + (b.width - a.width) * u,
                size,
            )
            for u in us
        ]

    widest = min(1.0, (size[1] * _ASPECT) / size[0])
    return [_pixel_box(0.5, 0.5, widest * (1.0 - (1.0 - WHOLE_FROM) * u), size) for u in us]


def scales(frames: int) -> list[float]:
    """Scale factors for the whole work, growing smoothly from :data:`WHOLE_FROM` to 1.0."""
    if frames <= 0:
        return []
    if frames == 1:
        return [1.0]
    return [WHOLE_FROM + (1.0 - WHOLE_FROM) * _smoothstep(i / (frames - 1)) for i in range(frames)]


def looks_the_same(before: Framing, after: Framing, size: tuple[int, int]) -> bool:
    """Return whether cutting from ``before`` to ``after`` in one photo hardly changes the view."""
    if before.view == "whole" or after.view == "whole":
        return False
    settled_before = settle(before, size, 0.0)
    settled_after = settle(after, size, 0.0)
    if settled_before.view == "whole" or settled_after.view == "whole":
        return False
    a_left, a_top, a_right, a_bottom = windows(settled_before, size, 2)[-1]
    b_left, b_top, b_right, b_bottom = windows(settled_after, size, 2)[0]
    inter_w = max(0.0, min(a_right, b_right) - max(a_left, b_left))
    inter_h = max(0.0, min(a_bottom, b_bottom) - max(a_top, b_top))
    inter = inter_w * inter_h
    area_a = max(0.0, a_right - a_left) * max(0.0, a_bottom - a_top)
    area_b = max(0.0, b_right - b_left) * max(0.0, b_bottom - b_top)
    union = area_a + area_b - inter
    return union > 0.0 and inter / union >= _SAME_VIEW


def _detail_map(image: Image.Image) -> np.ndarray:
    """Local gradient contrast on a small grey copy (~400 px long side) that averages grain."""
    width, height = image.size
    if width <= 0 or height <= 0:
        return np.zeros((1, 1), dtype=np.float32)
    scale = min(1.0, _ANALYSIS_SIDE / max(width, height))
    mw = max(4, round(width * scale))
    mh = max(4, round(height * scale))
    resample = Image.Resampling.BOX if scale < 1.0 else Image.Resampling.BILINEAR
    grey = np.asarray(image.convert("L").resize((mw, mh), resample), dtype=np.float32)
    gx = np.zeros_like(grey)
    gy = np.zeros_like(grey)
    gx[:, 1:-1] = 0.5 * (grey[:, 2:] - grey[:, :-2])
    gy[1:-1, :] = 0.5 * (grey[2:, :] - grey[:-2, :])
    return np.hypot(gx, gy)


def _patch(values: np.ndarray, size: tuple[int, int], spot: Spot) -> np.ndarray | None:
    """The part of a small map of the photo that ``spot`` shows, or None if it shows nothing."""
    width, height = size
    mh, mw = values.shape[:2]
    if width <= 0 or height <= 0 or not _spot_is_finite(spot) or spot.width <= 0:
        return None
    win_w = spot.width * width
    win_h = win_w / _ASPECT
    left = max(0, int(math.floor((spot.x * width - win_w / 2.0) / width * mw)))
    right = min(mw, max(left + 1, int(math.ceil((spot.x * width + win_w / 2.0) / width * mw))))
    top = max(0, int(math.floor((spot.y * height - win_h / 2.0) / height * mh)))
    bottom = min(mh, max(top + 1, int(math.ceil((spot.y * height + win_h / 2.0) / height * mh))))
    patch = values[top:bottom, left:right]
    return patch if patch.size else None


def _patch_is_empty(contrast: np.ndarray, size: tuple[int, int], spot: Spot) -> bool:
    patch = _patch(contrast, size, spot)
    return patch is None or float(np.percentile(patch, 90)) < _EMPTY_P90


def _is_one_color(image: Image.Image, spot: Spot) -> bool:
    """Whether ``spot`` is a single color, whatever the light on it."""
    small = image.convert("RGB").resize((_COLOR_SIDE, _COLOR_SIDE), Image.Resampling.BOX)
    patch = _patch(np.asarray(small.convert("YCbCr"), dtype=np.float32), image.size, spot)
    if patch is None:
        return True
    low, high = np.percentile(patch.reshape(-1, 3), (5, 95), axis=0)
    light, *color = (high - low).tolist()
    return light < _EMPTY_LIGHT and max(color) < _EMPTY_COLOR


def is_empty(image: Image.Image, spot: Spot) -> bool:
    """Return whether ``spot`` shows almost nothing (bare paper, flat wall, or grain).

    A soft watercolor has hardly any contrast, but its color changes: that is not empty.
    """
    return _patch_is_empty(_detail_map(image), image.size, spot) and _is_one_color(image, spot)


def busiest(image: Image.Image, count: int = 2) -> list[Spot]:
    """Return up to ``count`` well-separated high-detail spots, or ``[]`` if empty or too small."""
    if count <= 0:
        return []
    bound = limits(image.size)
    if bound is None:
        return []
    narrowest, widest = bound
    width, height = image.size
    win_frac = min(widest, max(narrowest / PUSH, narrowest + 0.2 * (widest - narrowest)))
    h_frac = win_frac * (width / height) / _ASPECT

    contrast = _detail_map(image)
    mh, mw = contrast.shape
    bw = max(1, min(mw, round(win_frac * mw)))
    bh = max(1, min(mh, round(h_frac * mh)))

    integral = np.pad(contrast, ((1, 0), (1, 0))).cumsum(axis=0).cumsum(axis=1)
    sums = integral[bh:, bw:] - integral[:-bh, bw:] - integral[bh:, :-bw] + integral[:-bh, :-bw]
    scores = sums / float(bw * bh)

    rows, cols = scores.shape
    cx_grid = (np.arange(cols, dtype=np.float32) + bw / 2.0) / mw
    cy_grid = (np.arange(rows, dtype=np.float32) + bh / 2.0) / mh
    min_sep2 = max(0.25, 0.5 * min(win_frac, h_frac)) ** 2

    found: list[Spot] = []
    min_detail_w = narrowest / PUSH
    while len(found) < count:
        best_idx = int(np.argmax(scores))
        r, c = divmod(best_idx, cols)
        if scores[r, c] <= 0.0:
            break
        spot = _clamp_spot(
            Spot(float(cx_grid[c]), float(cy_grid[r]), win_frac),
            image.size,
            min_detail_w,
            widest,
        )
        dist2 = (cy_grid[:, None] - spot.y) ** 2 + (cx_grid[None, :] - spot.x) ** 2
        scores[dist2 < min_sep2] = -1.0
        if _patch_is_empty(contrast, image.size, spot):
            continue
        found.append(spot)

    return found
