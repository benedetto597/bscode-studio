"""Stand-in beat for a ``custom`` beat whose fragment was refused or never written."""

from __future__ import annotations

import re

from bscode_studio.storyboard.schema import Beat

MAX_WORD = 14  # KeywordParams.word
MAX_CHIP = 24  # KeywordParams.chips item


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def keyword_fallback(beat: Beat) -> Beat:
    """A ``keyword`` beat from ``on_screen_text``: its longest word big, the full text as
    a chip. Narration, id and timing are kept, so captions and alignment do not change."""
    text = " ".join(beat.on_screen_text.split()) or "BSCode"
    words = [w for w in re.findall(r"[\w#+.-]+", text) if w.strip(".-")] or [text]
    word = _clip(max(words, key=len), MAX_WORD)
    chips = [_clip(text, MAX_CHIP)] if text.casefold() != word.casefold() else []
    return Beat(
        id=beat.id,
        kind="keyword",
        params={"word": word, "chips": chips},
        narration_es=beat.narration_es,
        narration_en=beat.narration_en,
        on_screen_text=beat.on_screen_text,
        est_seconds=beat.est_seconds,
        section=beat.section,
    )
