"""Choose scenes for AI backdrops, build safe prompts and ask the author to describe them."""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import replace
from typing import Any, Literal

from pydantic import BaseModel

from bscode_studio.brand import Brand
from bscode_studio.storyboard.drawn import pictured_object
from bscode_studio.storyboard.schema import Beat, Storyboard
from bscode_studio.visuals.recipes import CLIPS, PICTURES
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
    style: str = ""
    move: str = ""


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


def visual_plan_schema(
    styles: Sequence[str] = ("objeto_3d",), moves: Sequence[str] = ("accion",)
) -> dict[str, Any]:
    fields = list(VisualScene.model_fields)
    properties: dict[str, Any] = {
        "scenes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {name: {"type": "string"} for name in fields},
                "required": fields,
                "additionalProperties": False,
            },
        }
    }
    required = ["scenes"]
    if len(styles) > 1:
        properties["style"] = {"type": "string", "enum": list(styles)}
        required.append("style")
    if len(moves) > 1:
        properties["move"] = {"type": "string", "enum": list(moves)}
        required.append("move")
    return {
        "type": "object",
        "properties": properties,
        "required": required,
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
    """For Gemini, which follows whole sentences and what must not appear."""
    subject = clean(brief.subject, SUBJECT_CHARS)
    return PICTURES[brief.style].gemini.format(
        subject=subject, accent=brand.accent, warn=brand.warn, bg=brand.bg
    )


def flux_prompt(brief: VisualBrief) -> str:
    """For FLUX, which follows keywords, ignores color codes and tends to draw what it is told to
    leave out: nothing here is said in the negative."""
    return PICTURES[brief.style].flux.format(subject=clean(brief.subject, SUBJECT_CHARS))


def motion_prompt(brief: VisualBrief) -> str:
    """For the video engine: one continuous shot in the movement style of ``brief``."""
    return CLIPS[brief.move].prompt.format(motion=clean(brief.motion))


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
    author: Any,
    sb: Storyboard,
    beats: list[Beat],
    error: str | None = None,
    styles: Sequence[str] = ("objeto_3d",),
    moves: Sequence[str] = ("accion",),
    hints: str = "",
) -> list[VisualBrief]:
    """Ask ``author`` for one brief per beat; fall back per scene so this never raises.
    ``error`` says what was wrong with the previous picture; ``hints``, what the published videos
    say about the styles."""
    if not beats:
        return []
    offered_styles, offered_moves = tuple(styles), tuple(moves)
    offer = {"styles": offered_styles, "moves": offered_moves, "hints": hints}
    plan: VisualPlan | None = None
    described: dict[str, VisualScene] = {}
    describe = getattr(author, "describe_visuals", None)
    if callable(describe):
        try:
            plan = describe(sb, beats, error=error, **offer)
            if problems := wildcards(list(plan.scenes), beats):
                again = "; ".join(filter(None, [error, *problems]))
                try:
                    retry = describe(sb, beats, error=again, **offer)
                    if retry.scenes:
                        plan = retry
                except Exception as exc:  # the first ones can still be drawn
                    log.warning("describe_visuals failed: %s", type(exc).__name__)
        except Exception as exc:
            log.warning("describe_visuals failed: %s", type(exc).__name__)
        else:
            for scene in plan.scenes:
                if scene.beat_id and scene.beat_id not in described:
                    described[scene.beat_id] = scene
    style = plan.style if plan and plan.style in offered_styles else offered_styles[0]
    move = plan.move if plan and plan.move in offered_moves else offered_moves[0]
    briefs: list[VisualBrief] = []
    for beat in beats:
        fb = _fallback_brief(beat)
        scene = described.get(beat.id)
        if scene is None:
            briefs.append(replace(fb, style=style, move=move))
            continue
        subject = clean(scene.subject, SUBJECT_CHARS) or fb.subject
        motion = clean(scene.motion) or fb.motion
        briefs.append(
            VisualBrief(beat_id=beat.id, subject=subject, motion=motion, style=style, move=move)
        )
    return briefs
