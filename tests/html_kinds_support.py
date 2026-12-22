"""Shared harness for HTML kind tests: render one beat in Chromium, measure its last frame.

Thin wrapper over :mod:`bscode_studio.render.html.probe` (content zone, measuring rules):
decorative layers carry ``aria-hidden="true"`` and are left out; everything else visible
on the last frame must fit the zone and must not clip its own text.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from bscode_studio.brand import DEFAULT_BRAND_DIR
from bscode_studio.render.html.probe import ZONE, measure_beat, zone_violations
from bscode_studio.storyboard.schema import Beat
from bscode_studio.voice.transcribe import Word

__all__ = ["ZONE", "Box", "assert_in_zone", "one_beat", "render_last_frame", "texts"]


@dataclass(frozen=True)
class Box:
    tag: str
    cls: str
    x: float
    y: float
    w: float
    h: float
    text: str
    clipped: bool
    fs: float = 16.0  # painted font size, CSS px


def one_beat(
    kind: str,
    params: dict[str, Any],
    *,
    on_screen_text: str = "Texto en pantalla",
    section: str | None = None,
    est_seconds: float = 4.0,
) -> Beat:
    return Beat.model_validate(
        {
            "id": "b1",
            "kind": kind,
            "params": params,
            "narration_es": "uno dos tres",
            "narration_en": "one two three",
            "on_screen_text": on_screen_text,
            "est_seconds": est_seconds,
            "section": section,
        }
    )


def render_last_frame(
    beat: Beat,
    *,
    duration: float = 4.0,
    fps: int = 30,
    words: list[Word] | None = None,
    accent: str = "blue",
    at: float | None = None,
    shot: Path | None = None,
    custom_html: dict[str, str] | None = None,
) -> list[Box]:
    """Boxes of the visible elements on the last frame (or at ``at``); ``shot`` saves a JPEG."""
    raw = measure_beat(
        beat,
        DEFAULT_BRAND_DIR,
        duration=duration,
        fps=fps,
        words=words,
        accent=accent,
        custom_html=custom_html,
        at=at,
        shot=shot,
    )
    return [Box(**b) for b in raw]


def assert_in_zone(boxes: list[Box]) -> None:
    """Every measured element sits in the content zone and none clips its own text."""
    problems = zone_violations([b.__dict__ for b in boxes])
    assert not problems, "\n".join(problems)


def texts(boxes: list[Box]) -> list[str]:
    return [b.text for b in boxes if b.text]
