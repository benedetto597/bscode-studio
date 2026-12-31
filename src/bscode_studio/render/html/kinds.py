"""Beat kind registry for the HTML scene engine."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from bscode_studio.render.html import kinds_a, kinds_b, kinds_c, kinds_d, kinds_e
from bscode_studio.render.html.kind_spec import KindSpec, PlanFn
from bscode_studio.render.html.schedule import StepSpec, schedule
from bscode_studio.storyboard.schema import Beat
from bscode_studio.voice.transcribe import Word

__all__ = ["FALLBACK", "REGISTRY", "KindSpec", "PlanFn", "resolve"]


def plan_fallback(
    beat: Beat,
    start: float,
    duration: float,
    fps: int,
    words: Sequence[Word] | None = None,
) -> dict[str, Any]:
    """Single-step fallback plan: beat.on_screen_text rises in as a giant headline."""
    steps = schedule([StepSpec(weight=1.0, max_anim=0.55)], start, duration, fps, words)
    return {"text": beat.on_screen_text, "steps": steps}


FALLBACK = KindSpec("kinds/_fallback.html.j2", plan_fallback)

REGISTRY: dict[str, KindSpec] = {
    **kinds_a.KINDS,
    **kinds_b.KINDS,
    **kinds_c.KINDS,
    **kinds_d.KINDS,
    **kinds_e.KINDS,
}


def resolve(kind: str) -> KindSpec:
    """Resolve a beat kind to its KindSpec, falling back to FALLBACK."""
    return REGISTRY.get(kind, FALLBACK)
