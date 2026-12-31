"""Manual ideas stored in the studio's own `local_ideas` table."""

from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from bscode_studio.db.models import LocalIdea, utcnow
from bscode_studio.ideas.models import Idea, parse_json_list
from bscode_studio.ideas.radar import STATUSES


def _to_idea(row: LocalIdea) -> Idea:
    return Idea(
        id=row.id,
        created_at=row.created_at.isoformat().replace("+00:00", "Z"),
        platform=row.platform,
        content_line=row.content_line,
        language=row.language,
        title_hint=row.title_hint,
        keywords=[str(k) for k in parse_json_list(row.keywords)],
        evidence=parse_json_list(row.evidence),
        score=float(row.score or 0.0),
        status=row.status,
        source="manual",
    )


def add_local_idea(
    session: Session,
    title_hint: str,
    keywords: list[str],
    content_line: str = "educacion",
    language: str = "es",
    pattern: str | None = None,
) -> Idea:
    row = LocalIdea(
        created_at=utcnow(),
        platform="youtube",
        content_line=content_line,
        language=language,
        title_hint=title_hint,
        keywords=json.dumps(keywords),
        evidence=json.dumps([{"type": "pattern", "value": pattern}] if pattern else []),
        score=0.0,
        status="new",
        source="manual",
    )
    session.add(row)
    session.commit()
    return _to_idea(row)


def fetch_local_new(session: Session, lines: list[str]) -> list[Idea]:
    if not lines:
        return []
    stmt = select(LocalIdea).where(LocalIdea.status == "new", LocalIdea.content_line.in_(lines))
    return [_to_idea(r) for r in session.scalars(stmt)]


def set_local_status(session: Session, idea_id: str, status: str) -> None:
    if status not in STATUSES:
        raise ValueError(f"invalid idea status: {status!r}")
    row = session.get(LocalIdea, idea_id)
    if row is None:
        raise KeyError(idea_id)
    row.status = status
    session.commit()
