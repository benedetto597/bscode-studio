"""Resolve ``custom`` beats: the author writes an HTML fragment, it is sanitized and
test-rendered (content-zone check), else the beat falls back to a ``keyword`` beat."""

from __future__ import annotations

import logging
from collections.abc import Callable

from bscode_studio.authoring.base import Author
from bscode_studio.render.html.document import custom_fragment
from bscode_studio.render.html.sanitize import sanitize_fragment
from bscode_studio.storyboard.fallback import keyword_fallback
from bscode_studio.storyboard.schema import Beat, Storyboard

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 2
MAX_LOG_CHARS = 1500

TestRender = Callable[[Beat, str], None]


def _fallback_beat(beat: Beat) -> Beat:
    return keyword_fallback(beat)


def _author_code(author: Author, beat: Beat, test_render: TestRender) -> str | None:
    error: str | None = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            code = author.write_custom_scene(beat, error)
            sanitize_fragment(code)  # UnsafeFragment explains what to remove
            test_render(beat, code)
            return code
        except Exception as exc:  # AuthorError, UnsafeFragment, anything the probe raises
            error = f"{type(exc).__name__}: {exc}"
            tail = getattr(exc, "log_tail", "")
            if tail:
                error += "\nrender log (tail):\n" + tail[-MAX_LOG_CHARS:]
        log.info("custom scene %s attempt %d failed: %s", beat.id, attempt, error)
    return None


def refused_scenes(sb: Storyboard, codes: dict[str, str]) -> list[str]:
    """Ids of the custom beats the renderer draws as their ``keyword`` card: it refuses their
    cached code (written for an older engine or older rules), or there is none."""
    return [
        b.id
        for b in sb.beats
        if b.kind == "custom" and custom_fragment(codes.get(b.id), 0.0) is None
    ]


def resolve_custom_scenes(
    sb: Storyboard, author: Author, test_render: TestRender
) -> tuple[Storyboard, dict[str, str]]:
    """Return the storyboard with failed custom beats replaced by ``keyword`` beats, and
    a map of beat id to accepted fragment. Two attempts per beat, the error fed back."""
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
