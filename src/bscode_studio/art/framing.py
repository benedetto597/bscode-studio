"""Camera framing over still artwork photos: always inside, sharp, and unhurried."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
from PIL import Image, ImageFilter

MIN_WINDOW = 400  # a pen stroke still looks clean, also in photos sent by chat
MAX_SPEED = 0.45
WHOLE_FROM = 0.94
PUSH = 0.88

_ASPECT = 9.0 / 16.0
_FPS = 30
_WORK_MARGIN = 1.06
_MAX_SOFT = 0.25  # share of a window that may be soft extended paper
_EXTEND_RAMP = 0.04  # shares of the width: where the edge is already soft...
_EXTEND_FADE = 0.15  # ...and where only the color of the paper is left
_SIDE_DEPTH = 0.15
_EXTEND_BLUR = 0.05
_EXTEND_EDGE = 0.015  # edge blur along the border, as a share of the width
_EXTEND_DOWN = 8
_GRAIN_BLUR = 5.0
_GRAIN_LIMIT = 10
_GRAIN_MAX_DIFF = 24
_ANALYSIS_SIDE = 400
_COLOR_SIDE = 64
_EMPTY_P90 = 3.0
_EMPTY_LIGHT = 24.0  # a shadow on bare paper changes its light less than this...
_EMPTY_COLOR = 6.0  # ...and hardly its color; a soft wash does one of the two
_SAME_VIEW = 0.55  # two windows that share more than this are the same picture
_VIEWS = frozenset({"whole", "detail", "travel"})

View = Literal["whole", "detail", "travel"]
Box = tuple[float, float, float, float]  # left, top, right, bottom in pixels


@dataclass(frozen=True)
class Area:
    """Axis-aligned rectangle as fractions of the photo."""

    left: float
    top: float
    right: float
    bottom: float

    def as_list(self) -> list[float]:
        """Serialize this area as ``[left, top, right, bottom]``."""
        return [float(self.left), float(self.top), float(self.right), float(self.bottom)]


@dataclass(frozen=True)
class Scene:
    """Where the drawn work is, and the clean paper area around it that contains it."""

    work: Area
    clean: Area

    def as_dict(self) -> dict[str, list[float]]:
        """Serialize this scene as a plain JSON-friendly dict."""
        return {"work": self.work.as_list(), "clean": self.clean.as_list()}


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
    scene: Scene | None = None

    def as_dict(self) -> dict[str, Any]:
        """Serialize this framing as a plain JSON-friendly dict."""
        data: dict[str, Any] = {"view": self.view}
        if self.a is not None:
            data["a"] = self.a.as_dict()
        if self.b is not None:
            data["b"] = self.b.as_dict()
        if self.scene is not None:
            data["scene"] = self.scene.as_dict()
        return data


WHOLE = Framing()


def _finite_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    out = float(value)
    return out if math.isfinite(out) else None


def _area_from_seq(raw: Any) -> Area | None:
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        return None
    vals = [_finite_float(v) for v in raw]
    if any(v is None or not 0.0 <= v <= 1.0 for v in vals):
        return None
    left, top, right, bottom = (float(v) for v in vals)  # type: ignore[arg-type]
    if right <= left or bottom <= top:
        return None
    return Area(left, top, right, bottom)


def scene_from_dict(raw: Any) -> Scene | None:
    """Parse a serialized scene; None when it is missing or invalid."""
    if not isinstance(raw, Mapping):
        return None
    work = _area_from_seq(raw.get("work"))
    clean = _area_from_seq(raw.get("clean"))
    if work is None or clean is None:
        return None
    return Scene(work, clean)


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
    """Parse a serialized framing, falling back to whole on missing or invalid input."""
    if not isinstance(raw, Mapping):
        return WHOLE
    scene = scene_from_dict(raw.get("scene"))
    whole = Framing(scene=scene)
    view = raw.get("view")
    if view not in _VIEWS or view == "whole":
        return whole
    a = _spot_from_dict(raw.get("a"))
    if a is None:
        return whole
    if view == "detail":
        return Framing("detail", a, scene=scene)
    b = _spot_from_dict(raw.get("b"))
    if b is None:
        return whole
    return Framing("travel", a, b, scene)


def _smoothstep(t: float) -> float:
    return 3.0 * t * t - 2.0 * t * t * t


def _place_axis(center: float, length: float, lo: float, hi: float) -> float:
    """Start of an interval of ``length`` near ``center``: inside ``[lo, hi]`` or centred on it."""
    if length >= hi - lo:
        return (lo + hi - length) / 2.0
    return max(lo, min(hi - length, center - length / 2.0))


def _area_pixels(area: Area, size: tuple[int, int]) -> Box:
    width, height = float(size[0]), float(size[1])
    return (area.left * width, area.top * height, area.right * width, area.bottom * height)


def _clean_pixels(size: tuple[int, int], scene: Scene | None) -> Box:
    if scene is None:
        return (0.0, 0.0, float(size[0]), float(size[1]))
    return _area_pixels(scene.clean, size)


def stage(size: tuple[int, int], scene: Scene | None = None) -> Box:
    """Return the 9:16 pixel rectangle where the camera moves; it may go beyond the photo."""
    clean_l, clean_t, clean_r, clean_b = clean = _clean_pixels(size, scene)
    work_l, work_t, work_r, work_b = clean if scene is None else _area_pixels(scene.work, size)
    margin = 1.0 if scene is None else _WORK_MARGIN

    base_w = max(work_r - work_l, (work_b - work_t) * _ASPECT) * margin / WHOLE_FROM
    clean_fit = min(clean_r - clean_l, (clean_b - clean_t) * _ASPECT)
    win_w = max(base_w, min(MIN_WINDOW / WHOLE_FROM, clean_fit))
    win_h = win_w / _ASPECT
    left = _place_axis((work_l + work_r) / 2.0, win_w, clean_l, clean_r)
    top = _place_axis((work_t + work_b) / 2.0, win_h, clean_t, clean_b)
    return (left, top, left + win_w, top + win_h)


def limits(size: tuple[int, int], scene: Scene | None = None) -> tuple[float, float] | None:
    """Return ``(narrowest, widest)`` 9:16 window width fractions, or None if too small."""
    width, height = size
    if width <= 0 or height <= 0:
        return None
    if scene is None:
        widest = min(1.0, (height * _ASPECT) / width)
    else:
        s_left, _, s_right, _ = stage(size, scene)
        clean_l, clean_t, clean_r, clean_b = _area_pixels(scene.clean, size)
        clean_fit = min(clean_r - clean_l, (clean_b - clean_t) * _ASPECT)
        widest = min((s_right - s_left) * WHOLE_FROM, clean_fit / (1.0 - _MAX_SOFT)) / width
    narrowest = MIN_WINDOW / width
    if narrowest > PUSH * widest:
        return None
    return (narrowest, widest)


def _place_box(
    cx: float,
    cy: float,
    w_frac: float,
    size: tuple[int, int],
    scene: Scene | None,
    home: Box,
) -> Box:
    width, height = float(size[0]), float(size[1])
    s_left, s_top, s_right, s_bottom = home
    clean_l, clean_t, clean_r, clean_b = _clean_pixels(size, scene)
    win_w = min(s_right - s_left, max(1e-6, w_frac * width))
    win_h = win_w / _ASPECT
    left = _place_axis(cx * width, win_w, clean_l, clean_r)
    top = _place_axis(cy * height, win_h, clean_t, clean_b)
    left = max(s_left, min(s_right - win_w, left))
    top = max(s_top, min(s_bottom - win_h, top))
    return (left, top, left + win_w, top + win_h)


def _clamp_spot(
    spot: Spot,
    size: tuple[int, int],
    min_w: float,
    max_w: float,
    scene: Scene | None = None,
) -> Spot:
    w = max(min_w, min(max_w, float(spot.width)))
    home = stage(size, scene)
    left, top, right, bottom = _place_box(float(spot.x), float(spot.y), w, size, scene, home)
    return Spot((left + right) / 2.0 / size[0], (top + bottom) / 2.0 / size[1], w)


def settle(framing: Framing, size: tuple[int, int], seconds: float) -> Framing:
    """Clamp ``framing`` so every window is inside stage, sharp, and within :data:`MAX_SPEED`."""
    scene = framing.scene
    whole = Framing(scene=scene)
    if framing.view == "whole":
        return whole
    bound = limits(size, scene)
    if bound is None:
        return whole
    narrowest, widest = bound

    if framing.view == "detail":
        if not _spot_is_finite(framing.a):
            return whole
        assert framing.a is not None
        return Framing(
            "detail",
            _clamp_spot(framing.a, size, narrowest / PUSH, widest, scene),
            scene=scene,
        )

    if framing.view == "travel":
        if not _spot_is_finite(framing.a) or not _spot_is_finite(framing.b):
            return whole
        assert framing.a is not None and framing.b is not None
        a = _clamp_spot(framing.a, size, narrowest, widest, scene)
        b = _clamp_spot(framing.b, size, narrowest, widest, scene)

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
                a = _clamp_spot(a, size, narrowest, widest, scene)
                b = _clamp_spot(b, size, narrowest, widest, scene)
        return Framing("travel", a, b, scene)

    return whole


def windows(framing: Framing, size: tuple[int, int], frames: int) -> list[Box]:
    """Return one ``(left, top, right, bottom)`` 9:16 pixel box per frame."""
    if frames <= 0:
        return []
    scene = framing.scene
    home = stage(size, scene)
    us = [1.0] if frames == 1 else [_smoothstep(i / (frames - 1)) for i in range(frames)]

    if framing.view == "detail" and framing.a is not None:
        a = framing.a
        return [
            _place_box(a.x, a.y, a.width * (1.0 - (1.0 - PUSH) * u), size, scene, home) for u in us
        ]

    if framing.view == "travel" and framing.a is not None and framing.b is not None:
        a, b = framing.a, framing.b
        return [
            _place_box(
                a.x + (b.x - a.x) * u,
                a.y + (b.y - a.y) * u,
                a.width + (b.width - a.width) * u,
                size,
                scene,
                home,
            )
            for u in us
        ]

    stage_w_frac = (home[2] - home[0]) / float(size[0])
    if scene is None:
        cx, cy = 0.5, 0.5
    else:
        cx = (scene.work.left + scene.work.right) / 2.0
        cy = (scene.work.top + scene.work.bottom) / 2.0
    return [
        _place_box(cx, cy, stage_w_frac * (1.0 - (1.0 - WHOLE_FROM) * u), size, scene, home)
        for u in us
    ]


def extend(
    image: Image.Image, box: tuple[int, int, int, int], clean: Area | None = None
) -> Image.Image:
    """Crop ``box`` from an RGB photo; outside ``clean`` its edge melts into the paper color."""
    left, top, right, bottom = box
    c_left, c_top, c_right, c_bottom = _clean_grid(image.size, clean)
    if left >= c_left and top >= c_top and right <= c_right and bottom <= c_bottom:
        return image.crop(box)

    size = (right - left, bottom - top)
    xs, ys = np.arange(left, right), np.arange(top, bottom)
    near_x, near_y = np.clip(xs, c_left, c_right - 1), np.clip(ys, c_top, c_bottom - 1)
    photo = np.asarray(image)
    sharp = _extended_sharp(photo[c_top:c_bottom, c_left:c_right], xs - c_left, ys - c_top)
    away = np.maximum(np.abs(xs - near_x)[None, :], np.abs(ys - near_y)[:, None]) / size[0]

    step = _EXTEND_DOWN
    blur = ImageFilter.GaussianBlur(_EXTEND_BLUR * size[0] / step)
    small_xs, small_ys = xs[step // 2 :: step], ys[step // 2 :: step]
    reduced = (len(small_xs), len(small_ys))
    if 0 in reduced:
        return sharp
    sides = _side_colors(photo[c_top:c_bottom, c_left:c_right])
    paper = np.where(small_xs[None, :, None] < (c_left + c_right) / 2, sides[0], sides[2])
    paper = np.where(small_ys[:, None, None] < c_top, sides[1], paper)
    paper = np.where(small_ys[:, None, None] >= c_bottom, sides[3], paper)
    soft = Image.composite(
        Image.fromarray(paper.astype(np.uint8)).filter(blur),
        sharp.resize(reduced, Image.Resampling.BOX).filter(blur),
        _mask(away[step // 2 :: step, step // 2 :: step] / _EXTEND_FADE),
    )
    return Image.composite(
        soft.resize(size, Image.Resampling.BICUBIC), sharp, _mask(away / _EXTEND_RAMP)
    )


def _mirror(coords: np.ndarray, size: int) -> np.ndarray:
    """Reflect ``coords`` inside ``[0, size)`` without repeating the boundary pixel."""
    period = 2 * (size - 1)
    mod = coords % period if period > 0 else np.zeros_like(coords)
    return np.minimum(mod, period - mod) if period > 0 else mod


def _paper_grain(sample: np.ndarray) -> np.ndarray:
    """The fine grain of bare paper; nothing near a drawn stroke, which would be mirrored."""
    luma = Image.fromarray(sample).convert("L")
    diff = np.subtract(luma, luma.filter(ImageFilter.BoxBlur(_GRAIN_BLUR)), dtype=np.int16)
    strong = Image.fromarray(np.where(np.abs(diff) > _GRAIN_MAX_DIFF, 255, 0).astype(np.uint8))
    bare = np.asarray(strong.filter(ImageFilter.BoxBlur(3 * _GRAIN_BLUR))) < 8  # 3% of 255
    return np.where(bare, np.clip(diff, -_GRAIN_LIMIT, _GRAIN_LIMIT), 0).astype(np.int8)


def _extended_sharp(inside: np.ndarray, rx: np.ndarray, ry: np.ndarray) -> Image.Image:
    """Keep ``inside`` untouched; outside it, repeat a blurred edge with mirrored paper grain."""
    h, w = inside.shape[:2]
    blur = ImageFilter.GaussianBlur(max(1.0, _EXTEND_EDGE * len(rx)))
    top_e, bot_e, left_e, right_e = (
        np.asarray(Image.fromarray(s).filter(blur)).squeeze(ax)
        for s, ax in ((inside[:1], 0), (inside[-1:], 0), (inside[:, :1], 1), (inside[:, -1:], 1))
    )
    rim = inside.copy()
    rim[0], rim[-1], rim[:, 0], rim[:, -1] = top_e, bot_e, left_e, right_e
    for r, h_e in ((0, top_e), (-1, bot_e)):
        for c, v_e in ((0, left_e), (-1, right_e)):
            rim[r, c] = (h_e[c].astype(np.uint16) + v_e[r]) // 2
    ix, iy = np.clip(rx, 0, w - 1), np.clip(ry, 0, h - 1)
    grain = _paper_grain(inside).take(_mirror(ry, h), 0).take(_mirror(rx, w), 1)[..., None]
    buf = np.add(rim.take(iy, 0).take(ix, 1), grain, dtype=np.int16)
    out = np.clip(buf, 0, 255, out=buf).astype(np.uint8)
    r0, r1, c0, c1 = *np.searchsorted(ry, (0, h)), *np.searchsorted(rx, (0, w))
    if r0 < r1 and c0 < c1:
        out[r0:r1, c0:c1] = inside[ry[r0] : ry[r1 - 1] + 1, rx[c0] : rx[c1 - 1] + 1]
    return Image.fromarray(out)


def _mask(share: np.ndarray) -> Image.Image:
    return Image.fromarray((np.minimum(share, 1.0) * 255.0).astype(np.uint8))


def _side_colors(photo: np.ndarray) -> list[np.ndarray]:
    """Usual color next to each side: left, top, right, bottom. A dark corner does not count."""
    depth = max(1, round(_SIDE_DEPTH * min(photo.shape[:2])))
    strips = (photo[:, :depth], photo[:depth], photo[:, -depth:], photo[-depth:])
    return [np.median(strip, axis=(0, 1)) for strip in strips]


def _clean_grid(size: tuple[int, int], clean: Area | None) -> tuple[int, int, int, int]:
    """Whole pixels inside ``clean``, at least one; the complete photo without it."""
    width, height = size
    if clean is None:
        return (0, 0, width, height)
    left = min(width - 1, math.ceil(clean.left * width - 1e-6))
    top = min(height - 1, math.ceil(clean.top * height - 1e-6))
    right = max(left + 1, math.floor(clean.right * width + 1e-6))
    bottom = max(top + 1, math.floor(clean.bottom * height + 1e-6))
    return (left, top, right, bottom)


def cover(
    image: Image.Image, boxes: Sequence[Box], clean: Area | None = None
) -> tuple[Image.Image, list[Box]]:
    """One picture that holds every box, extended where needed, and the boxes inside it."""
    left = math.floor(min(box[0] for box in boxes))
    top = math.floor(min(box[1] for box in boxes))
    right = math.ceil(max(box[2] for box in boxes))
    bottom = math.ceil(max(box[3] for box in boxes))
    inside = [(a - left, b - top, c - left, d - top) for a, b, c, d in boxes]
    return extend(image, (left, top, right, bottom), clean), inside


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


def busiest(image: Image.Image, count: int = 2, scene: Scene | None = None) -> list[Spot]:
    """Return up to ``count`` well-separated high-detail spots, or ``[]`` if empty or too small."""
    if count <= 0:
        return []
    bound = limits(image.size, scene)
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
    if scene is not None:
        inside = (
            (cx_grid[None, :] >= scene.work.left)
            & (cx_grid[None, :] <= scene.work.right)
            & (cy_grid[:, None] >= scene.work.top)
            & (cy_grid[:, None] <= scene.work.bottom)
        )
        scores = np.where(inside, scores, -1.0)
    span = (
        1.0
        if scene is None
        else min(scene.work.right - scene.work.left, scene.work.bottom - scene.work.top)
    )
    min_sep2 = max(0.25 * span, 0.5 * min(win_frac, h_frac)) ** 2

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
            scene,
        )
        if scene is not None:
            spot = Spot(
                max(scene.work.left, min(scene.work.right, spot.x)),
                max(scene.work.top, min(scene.work.bottom, spot.y)),
                spot.width,
            )
        scores[r, c] = -1.0
        dist2 = (cy_grid[:, None] - spot.y) ** 2 + (cx_grid[None, :] - spot.x) ** 2
        scores[dist2 < min_sep2] = -1.0
        if _patch_is_empty(contrast, image.size, spot):
            continue
        found.append(spot)

    return found
