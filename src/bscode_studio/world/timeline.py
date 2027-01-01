"""Absolute times for a world: what the runtime in the browser needs to draw any second."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from bscode_studio.brand import Brand
from bscode_studio.brand_tokens import tint
from bscode_studio.render.html.schedule import StepSpec, schedule
from bscode_studio.storyboard.schema import Storyboard
from bscode_studio.voice.transcribe import Word
from bscode_studio.world.kit import parts_of
from bscode_studio.world.schema import Scenery

# How long each action takes when the scene has room for it, in seconds.
SECONDS = {
    "drop": 0.75, "rise": 0.8, "grow": 0.6, "leave": 0.5, "go": 0.9, "stack": 0.9, "open": 0.9,
    "close": 0.7, "explode": 1.0, "join": 0.8, "link": 0.7, "flow": 0.6, "multiply": 1.3,
    "fill": 1.2, "shake": 0.7, "break": 1.1, "glow": 0.9, "paint": 0.5, "spin": 1.2, "hop": 0.7,
    "ghost": 0.6, "solid": 0.5, "scan": 1.3, "say": 0.4, "count": 1.2,
    "draw": 1.2,
}  # fmt: skip


def tones(brand: Brand) -> dict[str, str]:
    """The only colours of a world. Orange means wrong or slow, green means it works."""
    return {
        "white": tint(brand.fg, brand.accent, 0.04),
        "blue": brand.accent,
        "tint": tint(brand.accent, brand.fg, 0.55),
        "slate": tint(brand.bg, brand.accent, 0.34),
        "deep": tint(brand.bg, brand.accent, 0.08),
        "green": brand.accent2,
        "warn": brand.warn,
        "metal": tint(brand.fg, brand.accent, 0.18),
        "table": tint(brand.bg, brand.accent, 0.21),
        "sky": tint(brand.bg, brand.accent, 0.05),
    }


def plan_world(
    world: Scenery,
    sb: Storyboard,
    durations: Sequence[float],
    brand: Brand,
    *,
    fps: int,
    words: Sequence[Word] | None = None,
) -> dict[str, Any]:
    """Beats without a shot keep the camera of the previous one."""
    shots_by_beat = {s.beat_id: s for s in world.shots}
    shots: list[dict[str, Any]] = []
    cursor = 0.0
    for beat, dur in zip(sb.beats, durations, strict=True):
        shot = shots_by_beat.get(beat.id)
        if shot is not None:
            # The first step leaves the camera time to arrive.
            specs = [StepSpec(weight=0.35, max_anim=0.2)]
            specs += [
                StepSpec(weight=1.0, max_anim=SECONDS[a.do], anchor=a.word) for a in shot.actions
            ]
            timed = schedule(specs, cursor, float(dur), fps, words)[1:]
            shots.append(
                shot.model_dump(exclude={"actions"})
                | {
                    "t0": round(cursor, 4),
                    "t1": round(cursor + float(dur), 4),
                    "actions": [
                        a.model_dump(exclude={"word"}, exclude_none=True)
                        | {"t": round(t.start, 4), "d": round(max(t.dur, 1 / fps), 4)}
                        for a, t in zip(shot.actions, timed, strict=True)
                    ],
                }
            )
        cursor += float(dur)
    things = [
        t.model_dump(exclude={"model", "parts"}, exclude_none=True)
        | {"parts": [p.model_dump(exclude_none=True, exclude_defaults=True) for p in parts_of(t)]}
        for t in world.things
    ]
    return {"tones": tones(brand), "things": things, "shots": shots, "end": round(cursor, 4)}
