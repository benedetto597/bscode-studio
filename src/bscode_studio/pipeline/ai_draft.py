"""Draft with AI visuals from a saved idea, without waiting for the nightly batch.

Only the start is here: :func:`batch.author_existing` builds it like any other draft."""

from __future__ import annotations

from collections.abc import Mapping

from bscode_studio.ideas.models import Idea
from bscode_studio.ideas.select import rank_ideas
from bscode_studio.pipeline.batch import (
    IdeaTaken,
    candidate_ideas,
    open_draft,
    recent_keywords,
)
from bscode_studio.pipeline.choice import Choice
from bscode_studio.pipeline.services import Services
from bscode_studio.visuals.spec import Engine
from bscode_studio.visuals.styles import parse_styles

__all__ = ["IdeaTaken", "create_ai_draft", "usable_ideas"]


def usable_ideas(svc: Services, limit: int = 20) -> list[Idea]:
    """Saved ideas without a draft: Edgar's first, then the best of the radar."""
    with svc.session_factory() as session:
        candidates = candidate_ideas(svc, session)
        return rank_ideas(candidates, recent_keywords(session, svc.clock()))[:limit]


def create_ai_draft(
    svc: Services,
    idea_id: str,
    source: str,
    engines: frozenset[Engine],
    styles: Mapping[str, str] | None = None,
) -> str:
    """Take the idea and leave its draft in ``authoring``; raises :class:`IdeaTaken`. ``styles``:
    one per engine name, automatic when it is missing; ValueError if it is unknown."""
    if not engines:
        raise ValueError("choose at least one engine")
    choice = Choice(engines, parse_styles(engines, styles or {}))
    with svc.session_factory() as session:
        candidates = candidate_ideas(svc, session)
    idea = next((i for i in candidates if (i.id, i.source) == (idea_id, source)), None)
    if idea is None:
        raise IdeaTaken(idea_id)
    return open_draft(svc, idea, choice)
