"""Discard or permanently delete a draft from the panel.

- ``discard_draft``: any draft whose video never reached a platform (nothing scheduled,
  publishing or published, no ``external_id``) moves to ``rejected``; its open publications
  (pending / manual / failed) are rejected and the draft leaves Today.
- ``delete_draft``: removes the row, its publications, texts, example, events, jobs and media
  folder. Refused once anything was ever published or uploaded, or while a job is running.
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

from sqlalchemy import delete, select, update

from bscode_studio.db.models import (
    Draft,
    Event,
    Example,
    Job,
    PlatformText,
    Publication,
)
from bscode_studio.db.session import record_event
from bscode_studio.domain.enums import DraftState, JobStatus, PubStatus
from bscode_studio.domain.states import InvalidTransition
from bscode_studio.pipeline.batch import set_idea_status
from bscode_studio.pipeline.publishing import is_inflight
from bscode_studio.pipeline.services import Services, claim_draft

log = logging.getLogger(__name__)

ONE_OFF_LINES = ("lyrics", "terminal")
_BUSY_STATES = (DraftState.authoring, DraftState.processing_voice)
_DISCARDABLE_STATES = (
    DraftState.awaiting_voice,
    DraftState.ready_for_review,
    DraftState.approved,
    DraftState.failed,
)
_REJECTABLE_PUBS = (PubStatus.pending, PubStatus.manual, PubStatus.failed)
_LIVE_PUBS = (PubStatus.scheduled, PubStatus.publishing, PubStatus.published)


def _idea_status_after(draft: Draft) -> str:
    # These ideas are one-off requests: never send them back to the nightly queue.
    return "discarded" if draft.content_line in ONE_OFF_LINES else "new"


def discard_blocker(state: DraftState, pubs: list[Publication]) -> str | None:
    """Why the draft cannot be discarded, or None when it can (shared with the views)."""
    if state is DraftState.rejected:
        return "ya está descartado"
    if state in _BUSY_STATES:
        return "hay un trabajo en curso; espera a que termine"
    for p in pubs:
        status = PubStatus(p.status)
        if status in _LIVE_PUBS or p.external_id:
            return f"{p.platform} ya está {status.value}"
    return None


def delete_blocker(
    state: DraftState, pubs: list[Publication], example: Example | None
) -> str | None:
    """Why the draft cannot be deleted for good, or None when it can."""
    if state in _BUSY_STATES:
        return "hay un trabajo en curso; espera a que termine"
    for p in pubs:
        status = PubStatus(p.status)
        if status in _LIVE_PUBS or p.external_id or p.published_at:
            return f"{p.platform} ya se subió o publicó"
    if example is not None and example.commit_sha:
        return "el ejemplo ya se publicó en GitHub"
    return None


def discard_draft(svc: Services, draft_id: str) -> None:
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        if draft is None:
            raise KeyError(draft_id)
        state = DraftState(draft.state)
        pubs = list(session.scalars(select(Publication).where(Publication.draft_id == draft_id)))
        reason = discard_blocker(state, pubs)
        if reason is None and any(is_inflight(p.id) for p in pubs):
            reason = "una publicación se está ejecutando"
        if reason:
            raise InvalidTransition(reason)
        for p in pubs:
            if PubStatus(p.status) is PubStatus.rejected:
                continue
            # guarded: a claim that landed since we read the row must not be overwritten
            res = session.execute(
                update(Publication)
                .where(
                    Publication.id == p.id,
                    Publication.status.in_(_REJECTABLE_PUBS),
                    Publication.external_id.is_(None),
                )
                .values(status=PubStatus.rejected, next_attempt_at=None)
            )
            if res.rowcount != 1:
                session.rollback()
                raise InvalidTransition(f"{p.platform} cambió de estado; recarga la página")
        if not claim_draft(session, draft_id, _DISCARDABLE_STATES, DraftState.rejected):
            session.rollback()
            raise InvalidTransition(f"el borrador está {state.value}")
        record_event(session, draft_id, "draft_rejected", {"by": "panel", "from": state.value})
        set_idea_status(svc, session, draft, _idea_status_after(draft))
        session.commit()


def delete_draft(svc: Services, draft_id: str) -> None:
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        if draft is None:
            raise KeyError(draft_id)
        pubs = list(session.scalars(select(Publication).where(Publication.draft_id == draft_id)))
        example = session.get(Example, draft_id)
        reason = delete_blocker(DraftState(draft.state), pubs, example)
        published_before = session.scalars(
            select(Event.id).where(Event.draft_id == draft_id, Event.type == "published").limit(1)
        ).first()
        if reason is None and published_before is not None:
            reason = "consta una publicación en el historial"
        jobs = list(session.scalars(select(Job).where(Job.draft_id == draft_id)))
        if reason is None and any(
            JobStatus(j.status) in (JobStatus.queued, JobStatus.running) for j in jobs
        ):
            reason = "hay un trabajo en cola o en curso"
        if reason is None and any(is_inflight(p.id) for p in pubs):
            reason = "una publicación se está ejecutando"
        if reason:
            raise InvalidTransition(reason)
        logs = [Path(j.log_path) for j in jobs if j.log_path]
        set_idea_status(svc, session, draft, _idea_status_after(draft))
        for model in (Event, Job, Publication, PlatformText, Example):
            session.execute(delete(model).where(model.draft_id == draft_id))
        session.execute(delete(Draft).where(Draft.id == draft_id))
        session.commit()
    log.info("draft %s deleted from the panel", draft_id)
    mdir = svc.media_dir(draft_id)
    media_root = svc.settings.media_dir.resolve()
    if mdir.resolve().parent == media_root and mdir.exists():
        shutil.rmtree(mdir, ignore_errors=True)
    for path in logs:
        try:
            if path.resolve().is_relative_to(media_root):
                path.unlink(missing_ok=True)
        except OSError:
            log.warning("could not remove job log %s", path)
