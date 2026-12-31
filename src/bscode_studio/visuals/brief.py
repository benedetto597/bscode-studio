"""Choose scenes for AI backdrops, build safe prompts and ask the author to describe them."""

from __future__ import annotations

import logging
import re
import unicodedata
from typing import Any, Literal

from pydantic import BaseModel

from bscode_studio.brand import Brand
from bscode_studio.storyboard.drawn import pictured_object
from bscode_studio.storyboard.schema import Beat, Storyboard
from bscode_studio.visuals.spec import BACKDROP_KINDS, VisualBrief
from bscode_studio.visuals.store import valid_beat_id

log = logging.getLogger(__name__)

SUBJECT_CHARS = 320
_DISALLOWED = re.compile(r"[`<>]")
_WHITESPACE = re.compile(r"\s+")
_FALLBACK_MOTION = "gentle floating motion with a soft pulsing glow"
# What engines and authors draw when they have nothing to say.
_WILDCARD = re.compile(
    r"\b(cubes?|spheres?|orbs?|particles?|holograms?|holographic|circuit patterns?|"
    r"abstract|glowing networks?|data streams?|geometric shapes?)\b",
    re.IGNORECASE,
)
_NAMED = {"cube": "cubo", "sphere": "esfera", "particle": "partícula", "hologram": "holograma"}


class VisualScene(BaseModel):
    beat_id: str
    subject: str
    motion: str


class VisualPlan(BaseModel):
    scenes: list[VisualScene]


class PictureReview(BaseModel):
    """What Claude says after looking at a finished picture or at three moments of a clip."""

    verdict: Literal["good", "weak", "bad"]
    problem: str = ""  # Spanish
    subject: str = ""  # a better description


def picture_review_schema() -> dict[str, Any]:
    text = {"type": "string"}
    verdict = {"type": "string", "enum": ["good", "weak", "bad"]}
    return {
        "type": "object",
        "properties": {"verdict": verdict, "problem": text, "subject": text},
        "required": ["verdict", "problem", "subject"],
        "additionalProperties": False,
    }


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
    """For Gemini, which follows whole sentences and what must not appear. The look is the one
    of the 3D worlds: a toy miniature in a dark studio."""
    subject = clean(brief.subject, SUBJECT_CHARS)
    return (
        f"A studio photograph of one toy-like miniature 3D model: {subject}. It is made of smooth "
        f"matte plastic: its main parts are vivid blue ({brand.accent}), the others white or light "
        f"blue, and only one small detail is orange ({brand.warn}). Vertical 9:16 frame. The model "
        "is large, whole and centered in the upper half, seen slightly from above at a "
        "three-quarter angle, with soft light from the upper left and a gentle shadow. The lower "
        f"half and everything around it are the same empty dark background ({brand.bg}). Simple "
        "thick shapes that are recognized at a glance on a phone. Every surface is blank: no text, "
        "no letters, no numbers, no logos, no watermarks, no people, no hands."
    )


def flux_prompt(brief: VisualBrief) -> str:
    """For FLUX, which follows keywords, ignores color codes and tends to draw what it is told to
    leave out: nothing here is said in the negative."""
    subject = clean(brief.subject, SUBJECT_CHARS)
    return (
        f"{subject}, toy-like miniature 3D model, smooth matte plastic, vivid royal blue and white "
        "parts, blank unmarked surfaces, single object, whole object in frame, three-quarter view "
        "from slightly above, centered in the upper half, soft studio light from upper left, "
        "gentle shadow, empty near-black navy background, dark empty lower half, thick simple "
        "shapes, clean minimal product render, octane render, sharp focus"
    )


def motion_prompt(brief: VisualBrief) -> str:
    """For the video engine: one change, a camera that holds still and a steady background."""
    motion = clean(brief.motion)
    return (
        f"Static camera, one continuous shot. {motion}. The movement is slow, smooth and clearly "
        "visible, the object keeps its shape, materials and colors, the dark background stays "
        "still and empty. Miniature 3D plastic model, soft studio light, no text, no cuts."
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


def wildcards(scenes: list[VisualScene], beats: list[Beat]) -> list[str]:
    """What is wrong with these descriptions: things that would fit any video, or repeated."""
    said = {b.id: f"{b.narration_en} {b.narration_es} {b.on_screen_text}".lower() for b in beats}
    problems, seen = [], {}
    for scene in scenes:
        if scene.beat_id not in said:
            continue
        for word in dict.fromkeys(w.lower() for w in _WILDCARD.findall(scene.subject)):
            root = word.removesuffix("s")
            if (
                root not in said[scene.beat_id]
                and _NAMED.get(root, root) not in said[scene.beat_id]
            ):
                problems.append(f"{scene.beat_id} uses the wildcard '{word}': pick a real object")
        head = " ".join(re.findall(r"[a-z]+", scene.subject.lower())[:4])
        if head in seen:
            problems.append(f"{scene.beat_id} repeats the object of {seen[head]}")
        seen.setdefault(head, scene.beat_id)
    return problems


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
            scenes = list(describe(sb, beats, error=error).scenes)
            if problems := wildcards(scenes, beats):
                again = "; ".join(filter(None, [error, *problems]))
                try:
                    scenes = list(describe(sb, beats, error=again).scenes) or scenes
                except Exception as exc:  # the first ones can still be drawn
                    log.warning("describe_visuals failed: %s", type(exc).__name__)
        except Exception as exc:
            log.warning("describe_visuals failed: %s", type(exc).__name__)
        else:
            for scene in scenes:
                if scene.beat_id and scene.beat_id not in described:
                    described[scene.beat_id] = scene
    briefs: list[VisualBrief] = []
    for beat in beats:
        fb = _fallback_brief(beat)
        scene = described.get(beat.id)
        if scene is None:
            briefs.append(fb)
            continue
        subject = clean(scene.subject, SUBJECT_CHARS) or fb.subject
        motion = clean(scene.motion) or fb.motion
        briefs.append(VisualBrief(beat_id=beat.id, subject=subject, motion=motion))
    return briefs
