"""Beat kind registry for the HTML scene engine."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from bscode_studio.render.html.schedule import StepSpec, schedule
from bscode_studio.storyboard.schema import Beat
from bscode_studio.voice.transcribe import Word

PlanFn = Callable[[Beat, float, float, int, Sequence[Word] | None], dict[str, Any]]


@dataclass(frozen=True)
class KindSpec:
    template: str
    plan: PlanFn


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

# Populated by kind modules in subsequent tasks.
REGISTRY: dict[str, KindSpec] = {}


def resolve(kind: str) -> KindSpec:
    """Resolve a beat kind to its KindSpec, falling back to FALLBACK."""
    if kind == "custom":
        return FALLBACK
    return REGISTRY.get(kind, FALLBACK)
