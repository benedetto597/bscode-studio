"""Resolve ``custom`` beats: author code, guard it, test-render it, else fall back."""

from __future__ import annotations

import logging
from collections.abc import Callable

from bscode_studio.authoring.base import Author
from bscode_studio.storyboard.guard import check_custom_scene
from bscode_studio.storyboard.schema import Beat, Storyboard

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 2
MAX_LOG_CHARS = 1500
MAX_BOX_CHARS = 18  # ConceptFlowParams box label limit


def _fallback_beat(beat: Beat) -> Beat:
    label = beat.on_screen_text
    if len(label) > MAX_BOX_CHARS:
        label = label[: MAX_BOX_CHARS - 1] + "…"
    return Beat(
        id=beat.id,
        kind="concept_flow",
        params={"boxes": [label]},
        narration_es=beat.narration_es,
        narration_en=beat.narration_en,
        on_screen_text=beat.on_screen_text,
        est_seconds=beat.est_seconds,
    )


def _author_code(author: Author, beat: Beat, test_render: Callable[[str], None]) -> str | None:
    error: str | None = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            code = author.write_custom_scene(beat, error)
            violations = check_custom_scene(code)
            if violations:
                error = "guard violations: " + "; ".join(violations)
            else:
                test_render(code)
                return code
        except Exception as exc:  # AuthorError, RenderError, anything the test render raises
            error = f"{type(exc).__name__}: {exc}"
            tail = getattr(exc, "log_tail", "")
            if tail:
                error += "\nrender log (tail):\n" + tail[-MAX_LOG_CHARS:]
        log.info("custom scene %s attempt %d failed: %s", beat.id, attempt, error)
    return None


def resolve_custom_scenes(
    sb: Storyboard, author: Author, test_render: Callable[[str], None]
) -> tuple[Storyboard, dict[str, str]]:
    """Return the storyboard with failed custom beats replaced by ``concept_flow``, and
    a map of beat id to accepted code. Two attempts per beat, the error fed back."""
    codes: dict[str, str] = {}
    beats: list[Beat] = []
    for beat in sb.beats:
        if beat.kind != "custom":
            beats.append(beat)
            continue
        code = _author_code(author, beat, test_render)
        if code is None:
            beats.append(_fallback_beat(beat))
        else:
            codes[beat.id] = code
            beats.append(beat)
    return sb.model_copy(update={"beats": beats}), codes
