"""When each step of a beat animates: the frame plan, nudged onto spoken words.

``plan_steps`` spreads a beat's steps over its narration. With the word alignment of
a final render, a step may name an ``anchor`` word: it then starts 0.15 s before
that word is spoken, provided that keeps the steps in order and lets the step end
by the beat's last frame. Every time sits on the frame grid.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

from bscode_studio.render.kinds._timing import plan_steps
from bscode_studio.voice.transcribe import Word

LEAD = 0.15  # seconds a step starts before its anchor word


@dataclass(frozen=True)
class StepSpec:
    weight: float = 1.0
    max_anim: float = 0.6
    anchor: str | None = None


@dataclass(frozen=True)
class Timed:
    start: float  # absolute seconds in the video
    dur: float  # animation seconds; 0 means "apply at start"


def _norm(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text.casefold())
    return re.sub(r"[^0-9a-z]", "", "".join(c for c in folded if not unicodedata.combining(c)))


def _first_token(anchor: str) -> str:
    parts = [_norm(p) for p in anchor.split()]
    return next((p for p in parts if p), "")


def schedule(
    specs: Sequence[StepSpec],
    beat_start: float,
    duration: float,
    fps: int,
    words: Sequence[Word] | None = None,
) -> list[Timed]:
    if not specs:
        return []
    plan = plan_steps(
        duration, fps, [s.weight for s in specs], max_anim=[s.max_anim for s in specs]
    )
    total = max(1, round(duration * fps))
    last = total - 1  # frame index of the beat's last frame
    beat_end = beat_start + duration
    spoken = [(_norm(w.text), w.start) for w in (words or ()) if beat_start <= w.start < beat_end]

    out: list[Timed] = []
    cursor = 0
    prev = 0  # start frame of the previous step
    for spec, step in zip(specs, plan.steps, strict=True):
        start = cursor
        cursor += step.anim + step.pause
        if spec.anchor and spoken:
            token = _first_token(spec.anchor)
            for text, t in spoken:
                frame = round((t - LEAD - beat_start) * fps)
                if text == token and frame >= prev:
                    start = frame
                    break
        start = max(start, prev)
        anim = step.anim
        if start + anim > last:  # keep the final state on the last frame
            start = max(prev, last - anim)
            anim = max(0, min(anim, last - start))
        prev = start
        out.append(Timed(start=beat_start + start / fps, dur=anim / fps))
    return out
