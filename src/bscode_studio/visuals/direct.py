"""Claude as a director: which style a script asks for and, in a mixed one, how each scene is shown.

The rules of a mixed video are kept here, so an odd answer (or none) still gives a good one."""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel

from bscode_studio.storyboard.schema import Beat, Storyboard

log = logging.getLogger(__name__)

THREE_D, TWO_D, CATALOG = "3d", "2d", "catalog"
MIXED = "mixto"
MIN_MIXED = 3  # scenes a script needs to be mixed at all
# Without an answer: these say more as the diagram they already are.
_DIAGRAMS = ("compare", "versus", "list", "timeline", "cycle", "layers", "concept_flow", "stat")


class SceneLook(BaseModel):
    beat_id: str
    look: str


class Direction(BaseModel):
    style: str
    scenes: list[SceneLook] = []


def direction_schema(styles: Sequence[str], looks: Sequence[str]) -> dict[str, Any]:
    scene = {
        "type": "object",
        "properties": {
            "beat_id": {"type": "string"},
            "look": {"type": "string", "enum": list(looks)},
        },
        "required": ["beat_id", "look"],
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {
            "style": {"type": "string", "enum": list(styles)},
            "scenes": {"type": "array", "items": scene},
        },
        "required": ["style", "scenes"],
        "additionalProperties": False,
    }


def direct(
    author: Any,
    sb: Storyboard,
    beats: list[Beat],
    styles: Sequence[str],
    looks: Sequence[str],
    hints: str = "",
) -> tuple[str, dict[str, str]]:
    """The style, one of ``styles``, and the look of every beat of ``beats`` when it is mixed.
    ``hints``: what the published videos say about the styles.
    Never raises: without an answer, the first style that suits the script."""
    if len(beats) < MIN_MIXED:
        styles = [s for s in styles if s != MIXED] or list(styles)
    said: dict[str, str] = {}
    chosen = styles[0]
    choose = getattr(author, "choose_look", None)
    if callable(choose) and (len(styles) > 1 or chosen == MIXED):
        try:
            answer: Direction = choose(sb, beats, styles, looks, hints=hints)
        except Exception as exc:
            log.warning("nobody chose the style: %s", type(exc).__name__)
        else:
            chosen = answer.style if answer.style in styles else chosen
            said = {s.beat_id: s.look for s in answer.scenes if s.look in looks}
    return chosen, mix(beats, said, looks) if chosen == MIXED else {}


def mix(beats: list[Beat], said: Mapping[str, str], looks: Sequence[str]) -> dict[str, str]:
    """A look for every beat: it opens and closes in 3D, with at least two scenes in 3D and one
    that is not."""
    other = [look for look in looks if look != THREE_D][-1]
    result = {b.id: said.get(b.id) or (other if b.kind in _DIAGRAMS else THREE_D) for b in beats}
    for beat in (beats[0], beats[-1]):
        result[beat.id] = THREE_D
    middle = beats[1:-1]
    if middle and all(result[b.id] == THREE_D for b in middle):
        flat = next((b for b in middle if b.kind in _DIAGRAMS), middle[len(middle) // 2])
        result[flat.id] = other
    return result
