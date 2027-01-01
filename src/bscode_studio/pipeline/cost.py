"""What each AI draft cost, saved with it: when it was made and every time a scene changed."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import select

from bscode_studio.db.models import Event
from bscode_studio.db.session import record_event
from bscode_studio.pipeline.choice import choice_of
from bscode_studio.pipeline.services import Services
from bscode_studio.visuals.meter import Cost, metered

COST_EVENT = "ai_cost"


@contextmanager
def billed(svc: Services, draft_id: str, what: str) -> Iterator[None]:
    """``what``: "draft", "style" or "scene". An ordinary draft is not measured."""
    if not choice_of(svc, draft_id).engines:
        yield
        return
    cost = Cost()
    try:
        with metered() as cost:
            yield
    finally:
        with svc.session_factory() as session:
            record_event(session, draft_id, COST_EVENT, {"what": what} | cost.payload())
            session.commit()


def costs_of(svc: Services, draft_id: str) -> list[dict]:
    """Every payment of the draft, oldest first."""
    with svc.session_factory() as session:
        events = session.scalars(
            select(Event)
            .where(Event.draft_id == draft_id, Event.type == COST_EVENT)
            .order_by(Event.id)
        )
        return [e.payload for e in events]
