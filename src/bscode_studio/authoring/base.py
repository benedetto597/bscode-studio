"""Shared author contract, prompt rendering and payload normalization."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from importlib import resources
from string import Template
from typing import Any, Protocol

from pydantic import ValidationError

from bscode_studio.ideas.models import Idea
from bscode_studio.storyboard import patterns
from bscode_studio.storyboard.art import FILLABLE, catalog
from bscode_studio.storyboard.drawn import pictured_object
from bscode_studio.storyboard.schema import Beat, Storyboard
from bscode_studio.visuals.direct import CATALOG, THREE_D, TWO_D
from bscode_studio.visuals.recipes import CLIPS, PICTURES
from bscode_studio.visuals.spec import Engine
from bscode_studio.visuals.styles import style
from bscode_studio.world.canvas import SPACE, Canvas, canvas_of
from bscode_studio.world.kit import load_kit
from bscode_studio.world.schema import Scenery

MAX_HASHTAGS = 5
MAX_ERROR_CHARS = 2000
MAX_ANSWER_CHARS = 12000
DEFAULT_BRAND_COLORS = "background #0D1117, foreground #E6EDF3, accent #58A6FF, highlight #F2CC60"
_RETRY_INSTRUCTION = (
    "Your previous answer is below. Return the whole answer again: "
    "correct every problem listed, respect every limit and keep the rest as it is."
)

_FENCE_RE = re.compile(r"^\s*```[a-zA-Z0-9_-]*\s*\n(.*?)\n?```\s*$", re.DOTALL)


class AuthorError(Exception):
    """An author could not produce a usable result."""


class AnswerRejected(AuthorError):
    """The author answered, but the answer breaks the rules. Keeps it to be corrected."""

    def __init__(self, reason: str, answer: dict[str, Any]) -> None:
        super().__init__(reason)
        self.answer = answer


class StoryboardRejected(AnswerRejected):
    """A storyboard that breaks the rules."""


class WorldRejected(AnswerRejected):
    """A 3D world that cannot be drawn."""


class Author(Protocol):
    name: str

    def write_storyboard(
        self, idea: Idea, note: str | None = None, error: str | None = None
    ) -> Storyboard: ...

    def write_custom_scene(self, beat: Beat, error: str | None = None) -> str: ...


def load_template(name: str) -> str:
    return (
        resources.files("bscode_studio.authoring")
        .joinpath("prompts", name)
        .read_text(encoding="utf-8")
    )


def render_prompt(template: str, **fields: Any) -> str:
    """Fill ``$name`` placeholders (string.Template).

    An ``idea`` field expands to ``$idea_*`` placeholders and a ``beat`` field to
    ``$beat_json``/``$beat_seconds``. None renders as empty text; unknown
    placeholders are left untouched. The drawings and patterns an author may use are always there.
    Use ``$$`` for a literal dollar sign.
    """
    values = {
        "art_catalog": catalog(),
        "art_fillable": ", ".join(FILLABLE),
        "pattern_catalog": patterns.catalog(),
    }
    idea = fields.pop("idea", None)
    if idea is not None:
        values.update(
            idea_title_hint=idea.title_hint or "",
            idea_keywords=", ".join(str(k) for k in idea.keywords),
            idea_content_line=idea.content_line or "",
            idea_language=idea.language or "es",
            idea_guidance=idea.guidance,
            art_recent=(
                "     Seen a lot in the last videos, so use others unless the idea is about them: "
                f"{', '.join(idea.seen_art)}."
                if idea.seen_art
                else ""
            ),
            pattern_choice=(
                f"Edgar asked for `{idea.pattern}`: use that one."
                if idea.pattern
                else "Choose the one that fits the idea best, not the first that works."
                + (
                    f" The last videos used {', '.join(f'`{p}`' for p in idea.seen_patterns)}:"
                    " prefer another one when two fit as well."
                    if idea.seen_patterns
                    else ""
                )
            ),
        )
    beat = fields.pop("beat", None)
    if beat is not None:
        values.update(
            beat_json=json.dumps(beat.model_dump(mode="json"), ensure_ascii=False, indent=2),
            beat_seconds=f"{beat.est_seconds:g}",
        )
    for key, val in fields.items():
        values[key] = "" if val is None else str(val)
    return Template(template).safe_substitute(values)


def storyboard_prompt(idea: Idea, note: str | None, error: str | None) -> str:
    return render_prompt(
        load_template("storyboard.md"),
        idea=idea,
        note=note,
        error=error,
    )


def scene_prompt(beat: Beat, error: str | None, brand_colors: str = DEFAULT_BRAND_COLORS) -> str:
    return render_prompt(
        load_template("custom_scene.md"), beat=beat, error=error, brand_colors=brand_colors
    )


def terminal_art_prompt(hint: str, error: str | None) -> str:
    hint = " ".join(hint.split())[:120]
    return render_prompt(
        load_template("terminal_art.md"),
        hint_line=f"The user describes it as: {json.dumps(hint, ensure_ascii=False)}"
        if hint
        else "",
        error=f"Your previous answer was rejected: {error}" if error else "",
    )


def _recipe_rules(keys: Sequence[str], recipes: Mapping[str, Any]) -> str:
    if len(keys) == 1:
        return recipes[keys[0]].think
    lines = "\n".join(f"- `{key}`: {recipes[key].think}" for key in keys)
    return f"Choose the one that explains this video best:\n{lines}"


def visuals_prompt(
    sb: Storyboard,
    beats: list[Beat],
    error: str | None,
    styles: Sequence[str] = ("objeto_3d",),
    moves: Sequence[str] = ("accion",),
    hints: str = "",
) -> str:
    scenes = [
        {
            "id": beat.id,
            "kind": beat.kind,
            "on_screen_text": beat.on_screen_text,
            "narration_es": beat.narration_es,
        }
        | ({"object": pictured} if (pictured := pictured_object(beat)) else {})
        for beat in beats
    ]
    choices: list[str] = []
    if len(styles) > 1:
        choices.append("- style: the key of the look you chose, one for the whole video.")
    if len(moves) > 1:
        choices.append("- move: the key of the movement you chose, one for the whole video.")
    return render_prompt(
        load_template("visuals.md"),
        story=json.dumps(" ".join(b.narration_es for b in sb.beats), ensure_ascii=False),
        scenes_json=json.dumps(scenes, ensure_ascii=False, indent=2),
        style_rules=_recipe_rules(styles, PICTURES),
        move_rules=_recipe_rules(moves, CLIPS),
        choices="\n".join(choices),
        hints=hints,
        error=f"Your previous answer was rejected: {error}" if error else "",
    )


_LOOKS = {
    THREE_D: "one 3D world on a table that the camera travels through; the same things stay in it",
    TWO_D: "a flat illustration with pieces drawn for this video",
    CATALOG: "the scene the studio already has for its kind: a diagram with ready-made drawings, "
    "a comparison, a list, a big figure",
}


def direction_prompt(
    sb: Storyboard,
    beats: list[Beat],
    styles: Sequence[str],
    looks: Sequence[str],
    error: str | None,
    hints: str = "",
) -> str:
    chosen = {b.id for b in beats}
    scenes = [
        {
            "id": beat.id,
            "kind": beat.kind,
            "headline": beat.on_screen_text,
            "narration_es": beat.narration_es,
        }
        for beat in sb.beats
        if beat.id in chosen
    ]
    return render_prompt(
        load_template("direction.md"),
        styles="\n".join(f"- `{s}`: {style(Engine.claude, s).fits}." for s in styles),
        looks="\n".join(f"   - `{look}`: {_LOOKS[look]}." for look in looks),
        hints=hints,
        scenes_json=json.dumps(scenes, ensure_ascii=False, indent=1),
        error=f"Your previous answer was rejected: {error}" if error else "",
    )


_CLIP_REVIEW_RULE = (
    'Compare the moments with the first one. It is "bad" when at any moment something appears, '
    "disappears or multiplies, when there are see-through copies or a blurred double, or when "
    "the object turns into another one."
)


def picture_review_prompt(
    subject: str,
    motion: str,
    narration: str,
    clip: bool,
    look: str = "objeto_3d",
    move: str = "accion",
) -> str:
    what = (
        "The image has five moments of one short clip, from left to right, from its start to its "
        "end."
        if clip
        else "The image is one picture."
    )
    expect = (
        " ".join(filter(None, (PICTURES[look].expect, CLIPS[move].expect)))
        if clip
        else PICTURES[look].expect
    )
    return render_prompt(
        load_template("picture_review.md"),
        what=what,
        subject=json.dumps(subject),
        motion_line=f"And this should happen: {json.dumps(motion)}" if clip else "",
        narration=json.dumps(narration, ensure_ascii=False),
        expect=f"The style is right when: {expect}",
        clip_rule=_CLIP_REVIEW_RULE if clip else "",
    )


def _world_scenes(sb: Storyboard, beats: list[Beat]) -> str:
    """The scenes that need a shot, and the others so the story is not lost."""
    chosen = {b.id for b in beats}
    scenes = []
    for beat in sb.beats:
        scene = {"id": beat.id, "seconds": beat.est_seconds, "narration_es": beat.narration_es}
        if beat.id in chosen:
            scene["headline"] = beat.on_screen_text
            if pictured := pictured_object(beat):
                scene["object"] = pictured
        else:
            scene["no_shot"] = f"drawn by the studio as {beat.kind}; the world waits behind"
        scenes.append(scene)
    return json.dumps(scenes, ensure_ascii=False, indent=1)


def _kit_lines() -> str:
    lines = []
    for name, model in load_kit().items():
        roles = sorted(model.roles() - {"spin"})
        extra = f" [has {', '.join(roles)}]" if roles else ""
        lines.append(f"- {name}: {model.about}{extra}")
    return "\n".join(lines)


def _kit_fields(template: str) -> dict[str, Any]:
    if "$kit" not in template:
        return {}
    return {"kit": _kit_lines(), "kit_size": len(load_kit())}


def world_prompt(
    sb: Storyboard, beats: list[Beat], error: str | None, canvas: Canvas = SPACE
) -> str:
    template = load_template(canvas.template)
    return render_prompt(
        template,
        scenes_json=_world_scenes(sb, beats),
        error=f"Your previous answer was rejected: {error}" if error else "",
        **_kit_fields(template),
    )


def world_review_prompt(
    sb: Storyboard,
    beats: list[Beat],
    world: Scenery,
    problems: list[str],
    request: str | None,
    error: str | None,
) -> str:
    """``request``: what Edgar wants changed; then the answer must be a corrected world."""
    canvas = canvas_of(world)
    notes = []
    if problems:
        notes.append("Measured on the frames:\n" + "\n".join(f"- {p}" for p in problems))
    if request:
        notes.append(
            f"The owner of the channel asks for a change, so good must be false: {request}"
        )
    if error:
        notes.append(f"Your previous answer was rejected: {error}")
    shown = [s.beat_id for s in world.shots]
    section = load_template(canvas.template).split(canvas.format, 1)[1].split("Small example", 1)[0]
    rules = render_prompt(section, **_kit_fields(section))
    raw = world.model_dump(mode="json", exclude_none=True, exclude_defaults=True)
    return render_prompt(
        load_template("world_review.md"),
        medium=canvas.noun,
        order=", ".join(f"{b} (2)" for b in shown),
        scenes_json=_world_scenes(sb, beats),
        world_json=json.dumps(raw, ensure_ascii=False, separators=(",", ":")),
        problems="\n\n".join(notes),
        rules=f"The format, for reference.\n\n{canvas.format}{rules}",
    )


def lyrics_prompt(
    artist: str, title: str, lines: list[str], languages: tuple[str, ...], error: str | None
) -> str:
    numbered = "\n".join(f"[{i}] {text}" for i, text in enumerate(lines))
    hint = " or ".join(lang.upper() if lang == "sql" else lang.capitalize() for lang in languages)
    return render_prompt(
        load_template("lyrics_code.md"),
        artist=artist,
        title=title,
        lines=numbered,
        language_hint=hint,
        languages=", ".join(languages),
        error=f"Your previous answer was rejected: {error}. Fix it." if error else None,
    )


def strip_code_fences(text: str) -> str:
    m = _FENCE_RE.match(text)
    return m.group(1).strip() if m else text.strip()


def _normalize_hashtags(tags: Any) -> Any:
    if not isinstance(tags, list):
        return tags
    seen: set[str] = set()
    out: list[Any] = []
    for tag in tags:
        if not isinstance(tag, str):
            out.append(tag)
            continue
        body = tag.strip().lstrip("#").strip()
        if not body:
            continue
        cleaned = "#" + body
        if cleaned.lower() in seen:
            continue
        seen.add(cleaned.lower())
        out.append(cleaned)
    return out[:MAX_HASHTAGS]


def normalize_payload(raw: dict) -> dict:
    """Clean platform hashtags before validation (R14). Returns a modified copy."""
    data = dict(raw)
    texts = data.get("platform_texts")
    if isinstance(texts, dict):
        fixed: dict[Any, Any] = {}
        for platform, text in texts.items():
            if isinstance(text, dict) and "hashtags" in text:
                text = {**text, "hashtags": _normalize_hashtags(text["hashtags"])}
            fixed[platform] = text
        data["platform_texts"] = fixed
    return data


def parse_storyboard(raw: Any) -> Storyboard:
    """Normalize then validate. Raises AuthorError (not an object) or StoryboardRejected."""
    if not isinstance(raw, dict):
        raise AuthorError(f"storyboard payload is {type(raw).__name__}, expected an object")
    data = normalize_payload(raw)
    try:
        return Storyboard.model_validate(data)
    except ValidationError as exc:
        raise StoryboardRejected(error_text(exc), data) from exc


def parse_world(
    raw: Any,
    check: Callable[[Scenery], list[str]],
    sb: Storyboard,
    beats: list[Beat],
    canvas: Canvas = SPACE,
) -> Scenery:
    """Validate a world or mural; ``check`` lists what else is wrong. Raises WorldRejected.

    A shot for a scene of ``sb`` that is not drawn here (code, the farewell) is left out."""
    if not isinstance(raw, dict):
        raise AuthorError(f"world payload is {type(raw).__name__}, expected an object")
    spare = {b.id for b in sb.beats} - {b.id for b in beats}
    if isinstance(raw.get("shots"), list):
        shots = [
            s for s in raw["shots"] if not isinstance(s, dict) or s.get("beat_id") not in spare
        ]
        raw = raw | {"shots": shots}
    try:
        world = canvas.model.model_validate(raw)
    except ValidationError as exc:
        problems = [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:10]]
        raise WorldRejected("; ".join(problems)[:MAX_ERROR_CHARS], raw) from exc
    if problems := check(world):
        raise WorldRejected("; ".join(problems)[:MAX_ERROR_CHARS], raw)
    return world


def error_text(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"[:MAX_ERROR_CHARS]


def retry_text(exc: BaseException) -> str:
    """Build the error feedback sent to the author on the next attempt."""
    if not isinstance(exc, AnswerRejected):
        return error_text(exc)
    reason = str(exc)
    compact = json.dumps(exc.answer, ensure_ascii=False, separators=(",", ":"))
    if len(compact) > MAX_ANSWER_CHARS:
        return reason
    return f"{reason}\n\n{_RETRY_INSTRUCTION}\n{compact}"
