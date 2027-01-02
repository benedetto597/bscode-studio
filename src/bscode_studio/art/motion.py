"""Move the strokes of a drawing: only what the artist drew, and only the pieces marked."""

from __future__ import annotations

import math
from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Literal

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

Move = Literal["sway", "pulse", "twinkle", "fall", "rise", "turn"]
Point = tuple[float, float]  # shares of the photo, 0..1 from its top left corner

MAX_STRETCH = 0.65

_ATTACHED_MOVES = frozenset({"sway", "pulse", "turn"})
_LOOSE_MOVES = frozenset({"twinkle", "fall", "rise"})
_ENVELOPE_FADE = 0.8
_SWAY_PERIODS = (3.2, 2.667, 4.0)
_PULSE_CYCLE = 1.333
_PULSE_OFFSET = 0.13
_PULSE_PEAK_PHASE = 0.2
_PULSE_SECOND_PHASE = 0.48
_PULSE_SIGMA = 0.09
_MIN_BEAT_GAP = 0.5
_TURN_PERIOD = 2.667
_TWINKLE_TURN_PERIOD = 2.667
_DRIFT_CYCLE = 1.8
_SNAP_PX = 0.02
_BRAKE_MOMENTS = tuple(k * 0.25 for k in range(16))
_PAPER_STRIDE = 4
_PAPER_RANK_SIZE = 15
_PAPER_RANK_INDEX = round(0.85 * (_PAPER_RANK_SIZE * _PAPER_RANK_SIZE - 1))
_PAPER_BLUR = 3


@dataclass(frozen=True)
class Stroke:
    """One piece of the drawing that moves."""

    name: str
    move: Move
    outline: tuple[Point, ...]
    anchor: Point  # the fixed end, or the center
    toward: Point  # the free end of a sway; where a fall or a rise goes
    gain: float = 1.0
    on: bool = True


@dataclass(frozen=True)
class Life:
    """What moves in a photo, and what must never bend."""

    strokes: tuple[Stroke, ...]
    still: tuple[tuple[Point, ...], ...] = ()


def _smoothstep(x: float) -> float:
    t = 0.0 if x <= 0.0 else (1.0 if x >= 1.0 else x)
    return t * t * (3.0 - 2.0 * t)


def _smoothstep_array(x: np.ndarray) -> np.ndarray:
    t = np.clip(x, 0.0, 1.0, dtype=np.float32)
    return t * t * (3.0 - 2.0 * t)


def envelope(second: float, total: float) -> float:
    """Smooth fade-in and fade-out envelope over ``0..total`` seconds."""
    if not (0.0 < second < total):
        return 0.0
    return _smoothstep(second / _ENVELOPE_FADE) * _smoothstep((total - second) / _ENVELOPE_FADE)


def _valid_polygon(
    points: Sequence[Point],
    width: int,
    height: int,
) -> list[tuple[float, float]] | None:
    """Convert normalized polygon points to pixels, returning None if malformed or zero-area."""
    if len(points) < 3:
        return None
    pixel_pts: list[tuple[float, float]] = []
    for x, y in points:
        if not (math.isfinite(x) and math.isfinite(y)):
            return None
        pixel_pts.append((float(x) * width, float(y) * height))
    twice_area = 0.0
    x0, y0 = pixel_pts[-1]
    for x1, y1 in pixel_pts:
        twice_area += x0 * y1 - x1 * y0
        x0, y0 = x1, y1
    if abs(twice_area) <= 1e-6:
        return None
    return pixel_pts


def _rasterize(points: list[tuple[float, float]], width: int, height: int) -> np.ndarray:
    """Rasterize a pixel-space polygon into a boolean mask of shape ``(height, width)``."""
    canvas = Image.new("1", (width, height))
    ImageDraw.Draw(canvas).polygon(points, fill=1)
    return np.asarray(canvas, dtype=bool)


def _edt(mask: np.ndarray, max_dist: float) -> np.ndarray:
    """Exact 2D Euclidean distance to the nearest False pixel, capped at ``max_dist``."""
    h, w = mask.shape
    if max_dist <= 0.0 or not mask.any():
        return np.zeros((h, w), dtype=np.float32)
    zeros = ~mask
    if not zeros.any():
        return np.full((h, w), float(max_dist), dtype=np.float32)

    limit = int(math.ceil(max_dist)) + 1
    rows = np.arange(h, dtype=np.int32)[:, None]
    big = h + limit + 1
    above = np.maximum.accumulate(np.where(zeros, rows, -big), axis=0)
    below = np.minimum.accumulate(np.where(zeros, rows, big)[::-1], axis=0)[::-1]
    dy = np.minimum(np.minimum(rows - above, below - rows), limit)
    d2_col = (dy * dy).astype(np.float32)

    cap = float(max_dist * max_dist)
    best = np.minimum(d2_col, cap)
    max_k = min(w - 1, limit)
    for k in range(1, max_k + 1):
        k2 = float(k * k)
        if k2 >= cap:
            break
        np.minimum(best[:, k:], d2_col[:, :-k] + k2, out=best[:, k:])
        np.minimum(best[:, :-k], d2_col[:, k:] + k2, out=best[:, :-k])
    return np.sqrt(best)


def _blur_1d(arr: np.ndarray, sigma: float, axis: int) -> np.ndarray:
    """Apply a 1D Gaussian blur along ``axis`` using edge padding."""
    if sigma <= 0.0 or arr.shape[axis] <= 1:
        return arr.astype(np.float32, copy=True)
    radius = max(1, int(math.ceil(3.0 * sigma)))
    xs = np.arange(-radius, radius + 1, dtype=np.float32)
    kernel = np.exp(-0.5 * (xs / sigma) ** 2)
    kernel /= kernel.sum()

    pad = [(0, 0)] * arr.ndim
    pad[axis] = (radius, radius)
    padded = np.pad(arr.astype(np.float32, copy=False), pad, mode="edge")
    length = arr.shape[axis]
    if len(kernel) <= 25:
        out = np.zeros_like(arr, dtype=np.float32)
        sl = [slice(None)] * arr.ndim
        for offset, weight in enumerate(kernel):
            sl[axis] = slice(offset, offset + length)
            out += padded[tuple(sl)] * weight
        return out

    fft_n = 1 << (padded.shape[axis] + len(kernel) - 2).bit_length()
    fk = np.fft.rfft(kernel, n=fft_n)
    shape = [1] * arr.ndim
    shape[axis] = len(fk)
    conv = np.fft.irfft(
        np.fft.rfft(padded, n=fft_n, axis=axis) * fk.reshape(shape),
        n=fft_n,
        axis=axis,
    )
    sl = [slice(None)] * arr.ndim
    sl[axis] = slice(2 * radius, 2 * radius + length)
    return conv[tuple(sl)].astype(np.float32)


def _blur_2d(arr: np.ndarray, sigma_y: float, sigma_x: float) -> np.ndarray:
    """Separable 2D Gaussian blur on a 2D or 3D float32 array."""
    return _blur_1d(_blur_1d(arr, sigma_y, axis=0), sigma_x, axis=1)


def _sample_bilinear(img: np.ndarray, ys: np.ndarray, xs: np.ndarray) -> np.ndarray:
    """Bilinear sample an ``(H, W, C)`` float32 image at ``(ys, xs)`` with edge clamping."""
    h, w = img.shape[:2]
    yc = np.clip(ys, 0.0, h - 1.0)
    xc = np.clip(xs, 0.0, w - 1.0)
    y0 = np.floor(yc).astype(np.intp)
    x0 = np.floor(xc).astype(np.intp)
    y1 = np.minimum(y0 + 1, h - 1)
    x1 = np.minimum(x0 + 1, w - 1)
    fy = (yc - y0)[..., None]
    fx = (xc - x0)[..., None]
    i00 = img[y0, x0]
    i10 = img[y1, x0]
    top = i00 + (img[y0, x1] - i00) * fx
    bot = i10 + (img[y1, x1] - i10) * fx
    return top + (bot - top) * fy


def _estimate_paper(gray: np.ndarray) -> np.ndarray:
    """Estimate local paper brightness from a reduced grayscale image."""
    h, w = gray.shape
    small = gray[::_PAPER_STRIDE, ::_PAPER_STRIDE]
    small_u8 = np.clip(small * 255.0 + 0.5, 0.0, 255.0).astype(np.uint8)
    filtered = (
        Image.fromarray(small_u8, mode="L")
        .filter(ImageFilter.RankFilter(_PAPER_RANK_SIZE, _PAPER_RANK_INDEX))
        .filter(ImageFilter.GaussianBlur(_PAPER_BLUR))
    )
    resized = filtered.resize((w, h), Image.Resampling.BICUBIC)
    return np.asarray(resized, dtype=np.float32) / 255.0


def _pulse_wave(phase: float) -> float:
    a = (phase - _PULSE_PEAK_PHASE) / _PULSE_SIGMA
    b = (phase - _PULSE_SECOND_PHASE) / _PULSE_SIGMA
    return math.exp(-(a * a)) + 0.6 * math.exp(-(b * b))


def _pulse_factor(second: float, index: int, beats: Sequence[float]) -> float:
    """Heartbeat waveform at ``second``, free-running or synced to ``beats``."""
    if not beats:
        phase = ((second + _PULSE_OFFSET * index) % _PULSE_CYCLE) / _PULSE_CYCLE
        return _pulse_wave(phase)

    used: list[float] = []
    for raw in beats:
        beat = float(raw)
        if not math.isfinite(beat):
            continue
        if not used or beat - used[-1] >= _MIN_BEAT_GAP:
            used.append(beat)
    if not used:
        phase = ((second + _PULSE_OFFSET * index) % _PULSE_CYCLE) / _PULSE_CYCLE
        return _pulse_wave(phase)

    lo = bisect_left(used, second - 1.4)
    hi = bisect_left(used, second + 0.6)
    best = 0.0
    for idx in range(max(0, lo - 1), min(len(used), hi + 1)):
        phase = (second - used[idx]) / _PULSE_CYCLE + _PULSE_PEAK_PHASE
        val = _pulse_wave(phase)
        if val > best:
            best = val
    return best


def _grad_p997(field: np.ndarray) -> float:
    """Return the 99.7th percentile of the gradient magnitude of a 2D field."""
    if field.shape[0] < 2 or field.shape[1] < 2:
        return 0.0
    gy, gx = np.gradient(field)
    return float(np.percentile(np.hypot(gy, gx), 99.7))


@dataclass(frozen=True)
class _AttachedPiece:
    """Prepared displacement field for an attached stroke (sway, pulse, turn)."""

    index: int
    move: Move
    x0: int
    y0: int
    x1: int
    y1: int
    weight: np.ndarray
    dx: np.ndarray
    dy: np.ndarray
    length: float
    normal: tuple[float, float]
    far: np.ndarray | None
    scale: float
    stretch: float

    def field(
        self,
        second: float,
        env: float,
        beats: Sequence[float] = (),
    ) -> tuple[np.ndarray, np.ndarray]:
        """Displacement ``(ax, ay)`` in pixels over this piece's local window."""
        factor = env * self.scale
        if self.move == "sway":
            period = _SWAY_PERIODS[self.index % len(_SWAY_PERIODS)]
            assert self.far is not None
            phase = 2.0 * math.pi * second / period - 2.4 * self.far + self.index
            mag = (factor * 0.075 * self.length) * np.sin(phase) * self.far * self.weight
            return mag * self.normal[0], mag * self.normal[1]

        if self.move == "pulse":
            amp = factor * 0.10 * _pulse_factor(second, self.index, beats)
            scaled = self.weight * amp
            return self.dx * scaled, self.dy * scaled

        # turn: exact area-preserving inverse rotation around the centroid
        angle = factor * 0.30 * math.sin(2.0 * math.pi * second / _TURN_PERIOD + self.index)
        cos_a = math.cos(angle)
        sin_a = math.sin(angle)
        ax = (self.dx * (1.0 - cos_a) - self.dy * sin_a) * self.weight
        ay = (self.dx * sin_a + self.dy * (1.0 - cos_a)) * self.weight
        return ax, ay


@dataclass(frozen=True)
class _LoosePiece:
    """Prepared lifted piece for a loose stroke (twinkle, fall, rise)."""

    index: int
    move: Move
    x0: int
    y0: int
    x1: int
    y1: int
    anchor: tuple[float, float]
    size: float
    unit: tuple[float, float]
    scale: float
    under: np.ndarray
    soft: np.ndarray
    shade_img: Image.Image
    still_mask: np.ndarray | None

    def composite(self, region_u8: np.ndarray, second: float, env: float) -> None:
        """Lift this piece off the paper and composite its moved shade onto ``region_u8``."""
        factor = env * self.scale
        cx = self.anchor[0] - self.x0 + 0.5
        cy = self.anchor[1] - self.y0 + 0.5
        if self.move == "twinkle":
            period = 1.6 + 0.4 * (self.index % 2)
            zoom = max(
                0.15,
                1.0 + factor * 0.38 * math.sin(2.0 * math.pi * second / period + 2.0 * self.index),
            )
            angle = (
                factor * 0.35 * math.sin(2.0 * math.pi * second / _TWINKLE_TURN_PERIOD + self.index)
            )
            a = math.cos(angle) / zoom
            b = math.sin(angle) / zoom
            d, e = -b, a
            coeffs = (a, b, cx - a * cx - b * cy, d, e, cy - d * cx - e * cy)
            alpha = 1.0
        else:
            phase = (second / _DRIFT_CYCLE + 0.3 * self.index) % 1.0
            shift = factor * self.size * 0.9 * (phase - 0.35)
            fade = _smoothstep(phase / 0.18) * _smoothstep((1.0 - phase) / 0.18)
            alpha = max(0.0, min(1.0, 1.0 - min(1.0, abs(factor)) * (1.0 - fade)))
            coeffs = (1.0, 0.0, -shift * self.unit[0], 0.0, 1.0, -shift * self.unit[1])

        warped = self.shade_img.transform(
            self.shade_img.size,
            Image.Transform.AFFINE,
            coeffs,
            resample=Image.Resampling.BILINEAR,
            fillcolor=(255, 255, 255),
        )
        sampled_shade = np.asarray(warped, dtype=np.float32) * (1.0 / 255.0)
        shade = 1.0 - (1.0 - sampled_shade) * alpha

        blend = min(1.0, max(0.0, env) * 6.0)
        region = region_u8.astype(np.float32) * (1.0 / 255.0)
        soft = self.soft[..., None]
        replaced = region * (1.0 - soft) + self.under * soft
        updated = region * (1.0 - blend) + (replaced * shade) * blend
        out = np.clip(updated * 255.0 + 0.5, 0.0, 255.0).astype(np.uint8)
        if self.still_mask is not None:
            region_u8[:] = np.where(self.still_mask[..., None], region_u8, out)
        else:
            region_u8[:] = out


def _still_weight(
    still: np.ndarray,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    grow: float,
) -> np.ndarray | None:
    """Smooth factor in ``0..1`` that is 0 on ``still`` and within 2 px of it."""
    if not still.any():
        return None
    h, w = still.shape
    max_dist = 2.0 + 1.8 * grow
    margin = int(math.ceil(max_dist)) + 2
    sx0, sy0 = max(0, x0 - margin), max(0, y0 - margin)
    sx1, sy1 = min(w, x1 + margin), min(h, y1 + margin)
    sub = still[sy0:sy1, sx0:sx1]
    if not sub.any():
        return None
    dist = _edt(~sub, max_dist)[y0 - sy0 : y1 - sy0, x0 - sx0 : x1 - sx0]
    return _smoothstep_array((dist - 2.0) / (1.8 * grow))


def _build_attached(
    index: int,
    stroke: Stroke,
    mask: np.ndarray,
    xs: np.ndarray,
    ys: np.ndarray,
    size: float,
    still: np.ndarray,
    width: int,
    height: int,
    base_scale: float,
) -> _AttachedPiece | None:
    """Build a braked attached piece, or None if completely locked by ``still``."""
    grow = max(1.0, 0.14 * size)
    pad = int(math.ceil(grow)) + 4
    x0 = max(0, int(xs.min()) - pad)
    y0 = max(0, int(ys.min()) - pad)
    x1 = min(width, int(xs.max()) + 1 + pad)
    y1 = min(height, int(ys.max()) + 1 + pad)

    local_mask = mask[y0:y1, x0:x1]
    expanded = local_mask | (_edt(~local_mask, grow) < grow)
    weight = _smoothstep_array(_edt(expanded, grow) / grow)
    st_factor = _still_weight(still, x0, y0, x1, y1, grow)
    if st_factor is not None:
        weight = weight * st_factor
    if not (weight > 0.0).any():
        return None

    ax_pt = stroke.anchor[0] * width
    ay_pt = stroke.anchor[1] * height
    bx_pt = stroke.toward[0] * width
    by_pt = stroke.toward[1] * height
    if stroke.move in ("pulse", "turn"):
        ax_pt = float(xs.mean())
        ay_pt = float(ys.mean())

    raw_len = math.hypot(bx_pt - ax_pt, by_pt - ay_pt)
    length = raw_len if raw_len >= 0.2 * size else size
    if raw_len > 1.0:
        ux, uy = (bx_pt - ax_pt) / raw_len, (by_pt - ay_pt) / raw_len
    else:
        ux, uy = 0.0, 1.0
    normal = (-uy, ux)

    dx = (np.arange(x0, x1, dtype=np.float32) - ax_pt)[None, :]
    dy = (np.arange(y0, y1, dtype=np.float32) - ay_pt)[:, None]
    far: np.ndarray | None = None
    if stroke.move == "sway":
        proj = (dx * ux + dy * uy) / length
        far = np.power(np.clip(proj, 0.0, 1.2, dtype=np.float32), 1.4, dtype=np.float32)

    candidate = _AttachedPiece(
        index=index,
        move=stroke.move,
        x0=x0,
        y0=y0,
        x1=x1,
        y1=y1,
        weight=weight,
        dx=dx,
        dy=dy,
        length=length,
        normal=normal,
        far=far,
        scale=base_scale,
        stretch=0.0,
    )
    brake, stretch = _compute_brake(candidate)
    return replace(candidate, scale=base_scale * brake, stretch=stretch)


def _measure_stretch(piece: _AttachedPiece) -> float:
    """Largest 99.7th percentile gradient magnitude across 16 moments of 4 s."""
    if piece.move == "pulse":
        amp = abs(piece.scale) * 0.10 * _pulse_wave(_PULSE_PEAK_PHASE)
        if amp == 0.0:
            return 0.0
        base_x = piece.dx * piece.weight
        base_y = piece.dy * piece.weight
        return amp * max(_grad_p997(base_x), _grad_p997(base_y))

    worst = 0.0
    for moment in _BRAKE_MOMENTS:
        ax, ay = piece.field(moment, 1.0)
        worst = max(worst, _grad_p997(ax), _grad_p997(ay))
    return worst


def _compute_brake(piece: _AttachedPiece) -> tuple[float, float]:
    """Compute brake multiplier and resulting stretch so stretch <= MAX_STRETCH."""
    worst = _measure_stretch(piece)
    if worst <= MAX_STRETCH:
        return 1.0, worst

    brake = MAX_STRETCH / worst
    if piece.move != "turn":
        return brake, worst * brake

    # Rotation is mildly nonlinear in angle; re-measure to guarantee <= MAX_STRETCH.
    actual = _measure_stretch(replace(piece, scale=piece.scale * brake))
    if actual > MAX_STRETCH:
        brake *= MAX_STRETCH / actual
        actual = MAX_STRETCH
    return brake, actual


def _build_loose(
    index: int,
    stroke: Stroke,
    mask: np.ndarray,
    xs: np.ndarray,
    ys: np.ndarray,
    size: float,
    photo: np.ndarray,
    gray: np.ndarray,
    paper: np.ndarray,
    ink: np.ndarray,
    still: np.ndarray,
    width: int,
    height: int,
    base_scale: float,
) -> _LoosePiece | None:
    """Build a loose lifted piece, or None if surroundings are not bare paper."""
    ax_pt = stroke.anchor[0] * width
    ay_pt = stroke.anchor[1] * height
    bx_pt = stroke.toward[0] * width
    by_pt = stroke.toward[1] * height

    raw_len = math.hypot(bx_pt - ax_pt, by_pt - ay_pt)
    if raw_len >= 2.0:
        ux, uy = (bx_pt - ax_pt) / raw_len, (by_pt - ay_pt) / raw_len
    elif stroke.move == "rise":
        ux, uy = 0.0, -1.0
    else:
        ux, uy = 0.0, 1.0

    if stroke.move == "twinkle":
        ax_pt = float(xs.mean())
        ay_pt = float(ys.mean())

    base_pad = int(0.40 * size + 4)
    scale_cap = min(abs(base_scale), 2.0)
    if stroke.move == "twinkle":
        pad_l = pad_r = pad_t = pad_b = max(base_pad, int(math.ceil(0.38 * scale_cap * size)) + 4)
    else:
        v_pos = 0.585 * scale_cap * size
        v_neg = -0.315 * scale_cap * size
        pad_l = max(base_pad, int(math.ceil(max(-v_pos * ux, -v_neg * ux, 0.0))) + 4)
        pad_r = max(base_pad, int(math.ceil(max(v_pos * ux, v_neg * ux, 0.0))) + 4)
        pad_t = max(base_pad, int(math.ceil(max(-v_pos * uy, -v_neg * uy, 0.0))) + 4)
        pad_b = max(base_pad, int(math.ceil(max(v_pos * uy, v_neg * uy, 0.0))) + 4)

    x0 = max(0, int(xs.min()) - pad_l)
    y0 = max(0, int(ys.min()) - pad_t)
    x1 = min(width, int(xs.max()) + 1 + pad_r)
    y1 = min(height, int(ys.max()) + 1 + pad_b)

    sl = (slice(y0, y1), slice(x0, x1))
    local_mask = mask[sl]
    local_ink = ink[sl]

    ring_radius = max(3.0, 0.12 * size)
    dist_outside = _edt(~local_mask, ring_radius)
    ring = (dist_outside < ring_radius) & ~local_mask
    if not ring.any():
        return None
    if float(local_ink[ring].mean()) >= 0.22 or float(local_ink[local_mask].mean()) <= 0.03:
        return None

    big_radius = max(2.0, 0.05 * size)
    big = dist_outside < big_radius
    dark_soft = _blur_2d((gray[sl] < paper[sl] * 0.93).astype(np.float32), 1.0, 1.0) > 0.12
    hole = _blur_2d((big & dark_soft).astype(np.float32), 1.0, 1.0) > 0.15

    src = photo[sl]
    wt = (~hole).astype(np.float32) + 1e-4
    sigma_x = 0.45 * size
    den = _blur_2d(wt, 0.8, sigma_x)
    filled = _blur_2d(src * wt[..., None], 0.8, sigma_x) / den[..., None]

    soft = np.clip(_blur_2d(hole.astype(np.float32), 1.2, 1.2) * 1.3, 0.0, 1.0)
    soft3 = soft[..., None]
    under = src * (1.0 - soft3) + filled * soft3
    shade = 1.0 - (1.0 - np.clip(src / np.maximum(filled, 0.05), 0.0, 1.0)) * soft3
    shade_img = Image.fromarray(
        np.clip(shade * 255.0 + 0.5, 0.0, 255.0).astype(np.uint8),
        mode="RGB",
    )

    local_still = still[sl]
    still_mask = local_still.copy() if local_still.any() else None

    return _LoosePiece(
        index=index,
        move=stroke.move,
        x0=x0,
        y0=y0,
        x1=x1,
        y1=y1,
        anchor=(ax_pt, ay_pt),
        size=size,
        unit=(ux, uy),
        scale=base_scale,
        under=under,
        soft=soft,
        shade_img=shade_img,
        still_mask=still_mask,
    )


class Motion:
    """Prepare and render per-stroke motion patches over a single drawing photo."""

    def __init__(self, image: Image.Image, life: Life, *, strength: float = 1.0) -> None:
        rgb = image.convert("RGB")
        width, height = rgb.size
        safe_strength = float(strength) if math.isfinite(strength) else 0.0
        photo = np.asarray(rgb, dtype=np.float32) / 255.0

        still = np.zeros((height, width), dtype=bool)
        for poly in life.still:
            pts = _valid_polygon(poly, width, height)
            if pts is not None:
                still |= _rasterize(pts, width, height)

        gray: np.ndarray | None = None
        paper: np.ndarray | None = None
        ink: np.ndarray | None = None

        attached: list[_AttachedPiece] = []
        loose: list[_LoosePiece] = []
        moving: list[int] = []

        for index, stroke in enumerate(life.strokes):
            if not stroke.on:
                continue
            if stroke.move not in _ATTACHED_MOVES and stroke.move not in _LOOSE_MOVES:
                continue
            if not (
                math.isfinite(stroke.gain)
                and math.isfinite(stroke.anchor[0])
                and math.isfinite(stroke.anchor[1])
                and math.isfinite(stroke.toward[0])
                and math.isfinite(stroke.toward[1])
            ):
                continue

            pts = _valid_polygon(stroke.outline, width, height)
            if pts is None:
                continue
            mask = _rasterize(pts, width, height)
            ys, xs = np.nonzero(mask)
            if len(xs) < 2:
                continue
            size = math.sqrt(float(len(xs)))
            base_scale = safe_strength * float(stroke.gain)

            if stroke.move in _ATTACHED_MOVES:
                piece = _build_attached(
                    index, stroke, mask, xs, ys, size, still, width, height, base_scale
                )
                if piece is not None:
                    attached.append(piece)
                    moving.append(index)
            else:
                if gray is None:
                    gray = photo.mean(axis=-1, dtype=np.float32)
                    paper = _estimate_paper(gray)
                    ink = gray < paper * 0.80
                assert paper is not None and ink is not None
                piece_l = _build_loose(
                    index,
                    stroke,
                    mask,
                    xs,
                    ys,
                    size,
                    photo,
                    gray,
                    paper,
                    ink,
                    still,
                    width,
                    height,
                    base_scale,
                )
                if piece_l is not None:
                    loose.append(piece_l)
                    moving.append(index)

        self.moving: tuple[int, ...] = tuple(moving)
        self._attached: tuple[_AttachedPiece, ...] = tuple(attached)
        self._loose: tuple[_LoosePiece, ...] = tuple(loose)
        self.stretch: float = max((p.stretch for p in attached), default=0.0)

        all_pieces: list[_AttachedPiece | _LoosePiece] = [*attached, *loose]
        if not all_pieces:
            self.box: tuple[int, int, int, int] | None = None
            self._photo: np.ndarray | None = None
            self._orig_patch: Image.Image | None = None
            self._base_u8: np.ndarray | None = None
            self._attached_box: tuple[int, int, int, int] | None = None
            self._attached_slices: tuple[tuple[slice, slice], ...] = ()
            self._loose_slices: tuple[tuple[slice, slice], ...] = ()
            return

        bx0 = min(p.x0 for p in all_pieces)
        by0 = min(p.y0 for p in all_pieces)
        bx1 = max(p.x1 for p in all_pieces)
        by1 = max(p.y1 for p in all_pieces)
        self.box = (bx0, by0, bx1, by1)
        self._orig_patch = rgb.crop(self.box)
        self._base_u8 = np.asarray(self._orig_patch, dtype=np.uint8)
        self._photo = photo if attached else None

        if attached:
            ax0 = min(p.x0 for p in attached)
            ay0 = min(p.y0 for p in attached)
            ax1 = max(p.x1 for p in attached)
            ay1 = max(p.y1 for p in attached)
            self._attached_box = (ax0, ay0, ax1, ay1)
            self._attached_slices = tuple(
                (slice(p.y0 - ay0, p.y1 - ay0), slice(p.x0 - ax0, p.x1 - ax0)) for p in attached
            )
        else:
            self._attached_box = None
            self._attached_slices = ()

        self._loose_slices = tuple(
            (slice(p.y0 - by0, p.y1 - by0), slice(p.x0 - bx0, p.x1 - bx0)) for p in loose
        )

    def patch(
        self,
        second: float,
        *,
        env: float = 1.0,
        beats: Sequence[float] = (),
    ) -> Image.Image:
        """Render the RGB patch for ``self.box`` at ``second``."""
        if self.box is None or self._orig_patch is None or self._base_u8 is None:
            raise ValueError("Motion has no moving strokes (box is None)")
        if env == 0.0:
            return self._orig_patch.copy()

        out_u8 = self._base_u8.copy()
        bx0, by0 = self.box[0], self.box[1]

        if self._attached and self._attached_box is not None:
            assert self._photo is not None
            ax0, ay0, ax1, ay1 = self._attached_box
            dx = np.zeros((ay1 - ay0, ax1 - ax0), dtype=np.float32)
            dy = np.zeros((ay1 - ay0, ax1 - ax0), dtype=np.float32)
            for piece, sl in zip(self._attached, self._attached_slices, strict=True):
                px, py = piece.field(second, env, beats)
                dx[sl] += px
                dy[sl] += py

            moved_y, moved_x = np.nonzero(dx * dx + dy * dy >= _SNAP_PX * _SNAP_PX)
            if len(moved_y) > 0:
                sy = (moved_y + ay0).astype(np.float32) - dy[moved_y, moved_x]
                sx = (moved_x + ax0).astype(np.float32) - dx[moved_y, moved_x]
                sampled = _sample_bilinear(self._photo, sy, sx)
                out_u8[moved_y + (ay0 - by0), moved_x + (ax0 - bx0)] = np.clip(
                    sampled * 255.0 + 0.5, 0.0, 255.0
                ).astype(np.uint8)

        for piece_l, sl in zip(self._loose, self._loose_slices, strict=True):
            piece_l.composite(out_u8[sl], second, env)

        return Image.fromarray(out_u8, mode="RGB")
