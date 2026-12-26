"""Shared author contract, prompt rendering and payload normalization."""

from __future__ import annotations

import json
import re
from importlib import resources
from string import Template
from typing import Any, Protocol

from pydantic import ValidationError

from bscode_studio.ideas.models import Idea
from bscode_studio.storyboard.drawn import pictured_object
from bscode_studio.storyboard.schema import Beat, Storyboard

MAX_HASHTAGS = 5
MAX_ERROR_CHARS = 2000
MAX_ANSWER_CHARS = 12000
DEFAULT_BRAND_COLORS = "background #0D1117, foreground #E6EDF3, accent #58A6FF, highlight #F2CC60"
_RETRY_INSTRUCTION = (
    "Your previous answer is below. Return the whole storyboard again: "
    "correct every problem listed, respect every limit and keep the rest as it is."
)

_FENCE_RE = re.compile(r"^\s*```[a-zA-Z0-9_-]*\s*\n(.*?)\n?```\s*$", re.DOTALL)


class AuthorError(Exception):
    """An author could not produce a usable result."""


class StoryboardRejected(AuthorError):
    """The author answered, but the storyboard breaks the rules. Keeps the answer to correct."""

    def __init__(self, reason: str, answer: dict[str, Any]) -> None:
        super().__init__(reason)
        self.answer = answer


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
    placeholders are left untouched. Use ``$$`` for a literal dollar sign.
    """
    values: dict[str, str] = {}
    idea = fields.pop("idea", None)
    if idea is not None:
        values.update(
            idea_title_hint=idea.title_hint or "",
            idea_keywords=", ".join(str(k) for k in idea.keywords),
            idea_content_line=idea.content_line or "",
            idea_language=idea.language or "es",
            idea_guidance=idea.guidance,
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
    return render_prompt(load_template("storyboard.md"), idea=idea, note=note, error=error)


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


def visuals_prompt(sb: Storyboard, beats: list[Beat], error: str | None) -> str:
    del sb  # only the chosen scenes go into the prompt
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
    return render_prompt(
        load_template("visuals.md"),
        scenes_json=json.dumps(scenes, ensure_ascii=False, indent=2),
        error=f"Your previous answer was rejected: {error}" if error else "",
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


def error_text(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"[:MAX_ERROR_CHARS]


def retry_text(exc: BaseException) -> str:
    """Build the error feedback sent to the author on the next attempt."""
    if not isinstance(exc, StoryboardRejected):
        return error_text(exc)
    reason = str(exc)
    compact = json.dumps(exc.answer, ensure_ascii=False, separators=(",", ":"))
    if len(compact) > MAX_ANSWER_CHARS:
        return reason
    return f"{reason}\n\n{_RETRY_INSTRUCTION}\n{compact}"
