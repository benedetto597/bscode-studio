"""Frame-exact timing for scene kinds (pure Python).

A builder splits its beat into steps. Each step plays one animation and then
pauses; a final hold keeps the finished frame on screen. Everything is counted
in whole frames so a beat renders exactly ``round(duration * fps)`` frames,
which keeps the video in sync with the narration across many beats.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

# Kept from the Manim engine, which played ``len(np.arange(0, run_time, 1 / fps))``
# frames for an animation and froze ``int(run_time * fps)`` frames for a static wait.
# Nudging the seconds by far less than a frame keeps both counts exact despite float
# error; the HTML engine reads the same frame plan.
EPS = 1e-4


@dataclass(frozen=True)
class Step:
    anim: int  # animation frames; 0 means "apply instantly" (beat too short)
    pause: int  # frozen frames after the animation


@dataclass(frozen=True)
class Plan:
    steps: tuple[Step, ...]
    hold: int  # frozen frames after the last step


def anim_seconds(frames: int, fps: float) -> float:
    return frames / fps - EPS


def wait_seconds(frames: int, fps: float) -> float:
    return frames / fps + EPS


def _split(total: int, weights: Sequence[float]) -> list[int]:
    """Largest-remainder split of ``total`` frames; every slot gets one if possible."""
    w_sum = sum(weights)
    ideal = [total * w / w_sum for w in weights]
    slots = [math.floor(x) for x in ideal]
    order = sorted(range(len(weights)), key=lambda i: ideal[i] - slots[i], reverse=True)
    for i in order[: total - sum(slots)]:
        slots[i] += 1
    # Steal from the biggest slot so no step is instant while frames remain.
    for i in range(len(slots)):
        if slots[i] == 0:
            donor = max(range(len(slots)), key=lambda j: slots[j])
            if slots[donor] <= 1:
                break
            slots[donor] -= 1
            slots[i] = 1
    return slots


def plan_steps(
    duration: float,
    fps: float,
    weights: Sequence[float],
    *,
    max_anim: float | Sequence[float] = 0.8,
    tail: float = 0.2,
) -> Plan:
    """Share ``duration`` among steps in proportion to ``weights``.

    ``tail`` is the fraction of the beat kept as a final hold. Each step's
    animation lasts at most ``max_anim`` seconds (a float or one per step); the
    rest of its slot is a pause, so reveals stay spread across the narration
    while motion stays brisk. If the beat is too short, steps take the hold's
    frames first, then shrink to one frame, then become instant (0 frames).
    The total is never more or less than ``round(duration * fps)`` frames.
    """
    if duration <= 0:
        raise ValueError(f"duration must be positive, got {duration}")
    if fps <= 0:
        raise ValueError(f"fps must be positive, got {fps}")
    if any(w <= 0 for w in weights):
        raise ValueError("step weights must be positive")
    total = max(1, round(duration * fps))
    n = len(weights)
    if n == 0:
        return Plan(steps=(), hold=total)
    caps = [max_anim] * n if isinstance(max_anim, int | float) else list(max_anim)
    if len(caps) != n:
        raise ValueError("max_anim needs one value per step")

    hold = math.floor(total * min(max(tail, 0.0), 1.0))
    body = total - hold
    if body < n:  # give every step a frame before the hold keeps any
        body = min(total, n)
        hold = total - body

    if body >= n:
        slots = _split(body, weights)
    else:  # fewer frames than steps: the first ones get a frame, the rest are instant
        slots = [1] * body + [0] * (n - body)

    steps = []
    for slot, cap in zip(slots, caps, strict=True):
        anim = min(slot, max(1, round(cap * fps))) if slot else 0
        steps.append(Step(anim=anim, pause=slot - anim))
    return Plan(steps=tuple(steps), hold=hold)
