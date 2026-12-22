"""Turn a stretch of frames into a loop whose last frame flows into the first one."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from bscode_studio.terminal_art.spec import (
    FADE_SECONDS,
    FPS,
    MAX_SECONDS,
    MIN_SECONDS,
    STEP,
    TerminalArtError,
)

MIN_CLIP_FRAMES = 6
NATURAL = 1.8  # a wrap step this close to an ordinary step needs no crossfade


@dataclass(frozen=True)
class LoopPlan:
    start: int  # first frame
    length: int  # frames of one turn
    fade: int  # frames blended at the head with what follows the tail
    repeats: int  # whole turns in the final video

    @property
    def seconds(self) -> float:
        return round(self.length * self.repeats / FPS, 1)


def _thumbs(frames: np.ndarray) -> np.ndarray:
    n, h, w, _ = frames.shape
    ky, kx = max(1, h // 20), max(1, w // 24)
    small = frames[:, : h // ky * ky, : w // kx * kx].astype(np.float32).mean(axis=3)
    small = small.reshape(n, h // ky, ky, w // kx, kx).mean(axis=(2, 4))
    return small.reshape(n, -1)


def _down(value: float) -> int:
    return int(value) // STEP * STEP


def find_loop(frames: np.ndarray, *, max_shift: float | None = None) -> LoopPlan:
    """Best loop inside ``frames``. ``max_shift`` limits how many seconds after the first frame
    it may begin (used when Edgar chose the second). Clips under 8 s repeat whole turns."""
    n = len(frames)
    if n < MIN_CLIP_FRAMES:
        raise TerminalArtError("El video es demasiado corto para hacer un bucle")
    t = _thumbs(frames)
    steps = np.abs(np.diff(t, axis=0)).mean(axis=1)
    lo, hi = _down(MIN_SECONDS * FPS), _down(MAX_SECONDS * FPS)
    fade = round(FADE_SECONDS * FPS)

    if n < lo + fade:
        wrap = float(np.abs(t[-1] - t[0]).mean())
        whole = _down(n)
        natural = wrap <= NATURAL * float(np.percentile(steps, 75)) + 0.5
        if not natural:
            fade = min(fade, n // 4)
            whole = _down(n - fade)
        length = max(whole, STEP)
        repeats = max(1, math.ceil(lo / length))
        return LoopPlan(0, length, 0 if natural else fade, repeats)

    last_start = n - lo - fade
    if max_shift is not None:
        last_start = min(last_start, round(max_shift * FPS))
    best: tuple[float, int, int] | None = None
    probe = np.array([0, fade // 2, fade - 1])
    ordinary = float(np.median(steps)) + 0.25
    for start in range(0, last_start + 1, STEP):
        lengths = np.arange(lo, min(hi, n - fade - start) + 1, STEP)
        ends = start + lengths[:, None] + probe[None, :]
        cost = np.abs(t[ends] - t[start + probe][None]).mean(axis=(1, 2))
        cost = cost + ordinary * 0.4 * (hi - lengths) / (hi - lo)  # ties go to the longer loop
        k = int(np.argmin(cost))
        if best is None or cost[k] < best[0]:
            best = (float(cost[k]), start, int(lengths[k]))
    assert best is not None
    return LoopPlan(best[1], best[2], fade, 1)


def close_loop(frames: np.ndarray, plan: LoopPlan) -> np.ndarray:
    """One turn of the loop: the head is blended with the frames that follow the tail."""
    out = frames[plan.start : plan.start + plan.length].copy()
    if plan.fade:
        x = (np.arange(plan.fade) + 1) / (plan.fade + 1)
        weight = (x * x * (3 - 2 * x))[:, None, None, None].astype(np.float32)
        after = plan.start + plan.length
        tail = frames[after : after + plan.fade].astype(np.float32)
        head = out[: plan.fade].astype(np.float32)
        out[: plan.fade] = np.round(tail * (1 - weight) + head * weight).astype(np.uint8)
    return out
