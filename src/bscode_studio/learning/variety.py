"""What the last videos already showed, so that the next script looks different."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from bscode_studio.db.models import Draft
from bscode_studio.learning.store import NOT_TRIED, scripted_storyboard
from bscode_studio.storyboard.schema import Storyboard

LAST_VIDEOS = 8
MAX_ART, MAX_PATTERNS = 14, 4


def pieces_of(sb: Storyboard) -> set[str]:
    """Names of the drawings a script uses."""

    def walk(value: Any) -> Iterator[str]:
        if isinstance(value, dict):
            if isinstance(value.get("art"), str):
                yield value["art"]
            for inner in value.values():
                yield from walk(inner)
        elif isinstance(value, list):
            for inner in value:
                yield from walk(inner)

    return {name for beat in sb.beats for name in walk(beat.params)}


def seen_lately(session: Session, draft_id: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Drawings that at least two of the last scripts share, most repeated first, and the patterns
    of the last ones, newest first. The draft being written does not count."""
    last: list[Storyboard] = []
    drafts = session.scalars(
        select(Draft)
        .where(Draft.state.not_in(NOT_TRIED), Draft.id != draft_id)
        .order_by(Draft.created_at.desc())
        .limit(LAST_VIDEOS * 3)  # songs and terminal art have no script
    )
    for draft in drafts:
        if (sb := scripted_storyboard(draft)) is not None:
            last.append(sb)
        if len(last) == LAST_VIDEOS:
            break
    used = Counter(name for sb in last for name in sorted(pieces_of(sb)))
    art = tuple(name for name, times in used.most_common() if times > 1)[:MAX_ART]
    patterns = tuple(dict.fromkeys(sb.pattern for sb in last if sb.pattern))[:MAX_PATTERNS]
    return art, patterns
