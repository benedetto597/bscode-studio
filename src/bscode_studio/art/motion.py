"""Move the strokes of a drawing: only what the artist drew, and only the pieces marked."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Move = Literal["sway", "pulse", "twinkle", "fall", "rise", "turn"]
Point = tuple[float, float]  # shares of the photo, 0..1 from its top left corner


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
