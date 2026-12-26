"""Choose scenes for AI backdrops, build safe prompts and ask the author to describe them."""

from __future__ import annotations

import logging
import re
import unicodedata
from typing import Any

from pydantic import BaseModel

from bscode_studio.brand import Brand
from bscode_studio.storyboard.drawn import pictured_object
from bscode_studio.storyboard.schema import Beat, Storyboard
from bscode_studio.visuals.spec import BACKDROP_KINDS, VisualBrief
from bscode_studio.visuals.store import valid_beat_id

log = logging.getLogger(__name__)

_DISALLOWED = re.compile(r"[`<>]")
_WHITESPACE = re.compile(r"\s+")
_FALLBACK_MOTION = "gentle floating motion with a soft pulsing glow"


class VisualScene(BaseModel):
    beat_id: str
    subject: str
    motion: str


class VisualPlan(BaseModel):
    scenes: list[VisualScene]


def visual_plan_schema() -> dict[str, Any]:
    fields = list(VisualScene.model_fields)
    return {
        "type": "object",
        "properties": {
            "scenes": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {name: {"type": "string"} for name in fields},
                    "required": fields,
                    "additionalProperties": False,
                },
            }
        },
        "required": ["scenes"],
        "additionalProperties": False,
    }


def pick_beats(sb: Storyboard, limit: int) -> list[Beat]:
    """Beats that can carry a backdrop, in storyboard order, up to ``limit``."""
    if limit <= 0:
        return []
    return [b for b in sb.beats if b.kind in BACKDROP_KINDS and valid_beat_id(b.id)][:limit]


def clean(text: str, limit: int = 240) -> str:
    """Make ``text`` a single plain line safe for an image engine, cut at a word boundary."""
    if limit <= 0 or not text:
        return ""
    out = _WHITESPACE.sub(" ", text).replace('"', "'")
    out = _DISALLOWED.sub("", out)
    out = "".join(ch for ch in out if unicodedata.category(ch) != "Cc")
    out = _WHITESPACE.sub(" ", out).strip()
    if len(out) > limit:
        head = out[: limit + 1]
        out = head.rsplit(" ", 1)[0] if " " in head else out[:limit]
    return out


def image_prompt(brief: VisualBrief, brand: Brand) -> str:
    """One-line prompt combining the subject with the fixed BSCode backdrop style."""
    subject = clean(brief.subject)
    return (
        f"{subject}. Flat vector illustration, vertical 9:16, background almost black in "
        f"{brand.bg}, main shapes glowing in {brand.accent}, small details in {brand.warn}, "
        "subject in the upper half, lower half empty and dark, soft glow, minimal, thick clean "
        "shapes, no text, no letters, no numbers, no logos, no watermarks."
    )


def motion_prompt(brief: VisualBrief) -> str:
    """One-line animation prompt keeping the dark flat-vector backdrop steady."""
    motion = clean(brief.motion)
    return (
        f"{motion}, slow and smooth, the background stays dark and still, "
        "flat vector style, no text, no cuts."
    )


def _fallback_brief(beat: Beat) -> VisualBrief:
    topic = clean(beat.on_screen_text or "", limit=120)
    pictured = pictured_object(beat)
    subject = (
        clean(f"a single {pictured}, alone and centered")
        if pictured
        else clean(f"a simple symbolic illustration of the programming idea '{topic}'")
        if topic
        else "a simple symbolic illustration of a programming concept"
    )
    return VisualBrief(beat_id=beat.id, subject=subject, motion=_FALLBACK_MOTION)


def briefs_for(
    author: Any, sb: Storyboard, beats: list[Beat], error: str | None = None
) -> list[VisualBrief]:
    """Ask ``author`` for one brief per beat; fall back per scene so this never raises.
    ``error`` says what was wrong with the previous picture."""
    if not beats:
        return []
    described: dict[str, VisualScene] = {}
    describe = getattr(author, "describe_visuals", None)
    if callable(describe):
        try:
            plan = describe(sb, beats, error=error)
        except Exception as exc:
            log.warning("describe_visuals failed: %s", type(exc).__name__)
        else:
            for scene in getattr(plan, "scenes", ()):
                if scene.beat_id and scene.beat_id not in described:
                    described[scene.beat_id] = scene
    briefs: list[VisualBrief] = []
    for beat in beats:
        fb = _fallback_brief(beat)
        scene = described.get(beat.id)
        if scene is None:
            briefs.append(fb)
            continue
        subject = clean(scene.subject) or fb.subject
        motion = clean(scene.motion) or fb.motion
        briefs.append(VisualBrief(beat_id=beat.id, subject=subject, motion=motion))
    return briefs
