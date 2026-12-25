"""Per-platform approval decisions and draft resolution (spec section 6).

Rules enforced here:
- R10: a Publication row exists only once Edgar decided on that platform.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from bscode_studio.db.models import Draft, Example, Publication
from bscode_studio.db.session import record_event
from bscode_studio.domain.enums import DraftState, ExampleValidation, Platform, PubStatus
from bscode_studio.domain.states import (
    InvalidTransition,
    resolve_draft_after_platform_decision,
    transition_pub,
)
from bscode_studio.pipeline.batch import set_idea_status
from bscode_studio.pipeline.platforms import active_platforms, paused_platforms
from bscode_studio.pipeline.publishing import (
    TIKTOK_POST,
    execute_publication,
    on_published,
)

# Re-exported for existing tests and web/routes/drafts.py.
from bscode_studio.pipeline.publishing import _fail as _fail
from bscode_studio.pipeline.publishing import apply_result as apply_result
from bscode_studio.pipeline.publishing import claim_publication as claim_publication
from bscode_studio.pipeline.publishing import publisher_for as publisher_for
from bscode_studio.pipeline.services import Services, claim_draft, write_json
from bscode_studio.publish.base import TOO_CLOSE, TOO_CLOSE_ES, youtube_too_close

# --- approve / reject / reschedule -------------------------------------------


def _publication(session: Session, draft_id: str, platform: Platform) -> Publication | None:
    return session.scalars(
        select(Publication).where(
            Publication.draft_id == draft_id, Publication.platform == platform
        )
    ).first()


APPROVABLE_STATES = frozenset({DraftState.ready_for_review, DraftState.approved})
_APPROVABLE_STATES = APPROVABLE_STATES
_PLATFORM_NAMES: dict[Platform, str] = {
    Platform.youtube: "YouTube",
    Platform.instagram: "Instagram",
    Platform.facebook: "Facebook",
    Platform.tiktok: "TikTok",
}


def approve(
    svc: Services,
    draft_id: str,
    platform: Platform,
    scheduled_at: datetime,
    tiktok: dict | None = None,
) -> Publication:
    """Approve one platform. Idempotent: a second call returns the same publication.
    ``tiktok`` holds the Direct Post choices made in the panel; they are stored next to the
    media and read again when the publisher loop submits."""
    if scheduled_at.tzinfo is None or scheduled_at.utcoffset() is None:
        raise ValueError("scheduled_at must be timezone-aware")
    if platform not in svc.publishers:
        raise ValueError(f"platform {platform.value} is not enabled")
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        if draft is None:
            raise KeyError(draft_id)
        publisher = publisher_for(svc, draft, platform)
        existing = _publication(session, draft_id, platform)
        if existing is not None and PubStatus(existing.status) is not PubStatus.rejected:
            return existing
        if platform in paused_platforms(svc):
            raise InvalidTransition(
                f"{_PLATFORM_NAMES[platform]} está en pausa: actívala para publicar ahí"
            )
        if platform is Platform.youtube and youtube_too_close(scheduled_at, svc.clock()):
            raise InvalidTransition(TOO_CLOSE_ES)
        if DraftState(draft.state) not in _APPROVABLE_STATES:
            raise InvalidTransition(
                f"draft is {DraftState(draft.state).value}, not ready_for_review"
            )
        if platform is Platform.tiktok and tiktok is not None:
            write_json(svc.media_dir(draft_id) / TIKTOK_POST, tiktok)
        if existing is not None:  # R21: changed his mind; reopen unless it ever uploaded
            if existing.external_id:
                raise InvalidTransition(f"{platform.value} already uploaded; cannot reopen")
            reopened = session.execute(
                update(Publication)
                .where(Publication.id == existing.id, Publication.status == PubStatus.rejected)
                .values(
                    status=PubStatus.pending,
                    scheduled_at=scheduled_at,
                    adapter=publisher.mode,
                    next_attempt_at=None if publisher.native_schedule else scheduled_at,
                    last_error=None,
                )
            )
            record_event(
                session, draft_id, "approved", {"platform": platform.value, "reopened": True}
            )
            session.commit()
            if reopened.rowcount != 1:
                return existing
            pub_id = existing.id
        else:
            pub = Publication(
                draft_id=draft_id,
                platform=platform,
                status=PubStatus.pending,
                scheduled_at=scheduled_at,
                adapter=publisher.mode,
                # loop-scheduled platforms (no native schedule) wait for the publisher loop
                next_attempt_at=None if publisher.native_schedule else scheduled_at,
            )
            session.add(pub)
            record_event(
                session,
                draft_id,
                "approved",
                {"platform": platform.value, "at": scheduled_at.isoformat()},
            )
            try:
                session.commit()
            except IntegrityError:  # double tap lost the race: the winner owns the work
                session.rollback()
                winner = _publication(session, draft_id, platform)
                assert winner is not None
                return winner
            pub_id = pub.id

    token = claim_publication(svc, pub_id, svc.clock()) if publisher.native_schedule else 0
    if token:
        execute_publication(svc, pub_id, token=token)
    resolve_draft(svc, draft_id)
    with svc.session_factory() as session:
        result = session.get(Publication, pub_id)
        assert result is not None
        return result


def approve_many(
    svc: Services,
    draft_id: str,
    items: Sequence[tuple[Platform, datetime]],
    tiktok: dict | None = None,
) -> None:
    """Approve several platforms in order; a failure in one does not stop the rest."""
    first_error: Exception | None = None
    for platform, scheduled_at in items:
        try:
            approve(
                svc,
                draft_id,
                platform,
                scheduled_at,
                tiktok=tiktok if platform == Platform.tiktok else None,
            )
        except Exception as exc:
            if first_error is None:
                first_error = exc
    if first_error is not None:
        raise first_error


def reject_platform(svc: Services, draft_id: str, platform: Platform) -> None:
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        if draft is None:
            raise KeyError(draft_id)
        pub = _publication(session, draft_id, platform)
        if pub is None:
            if DraftState(draft.state) not in _APPROVABLE_STATES:
                raise InvalidTransition(f"draft is {DraftState(draft.state).value}")
            session.add(
                Publication(draft_id=draft_id, platform=platform, status=PubStatus.rejected)
            )
            try:
                session.commit()
            except IntegrityError:  # concurrent decision for the same platform
                session.rollback()
                pub = _publication(session, draft_id, platform)
        if pub is not None:
            status = PubStatus(pub.status)
            if pub.external_id:
                raise InvalidTransition(f"{platform.value} already uploaded; cannot reject")
            if status is not PubStatus.rejected:
                # guarded: a claim that landed since we read the row must not be overwritten
                res = session.execute(
                    update(Publication)
                    .where(
                        Publication.id == pub.id,
                        Publication.status.in_(
                            [PubStatus.pending, PubStatus.manual, PubStatus.failed]
                        ),
                        Publication.external_id.is_(None),
                    )
                    .values(status=PubStatus.rejected, next_attempt_at=None)
                )
                if res.rowcount != 1:
                    session.rollback()
                    raise InvalidTransition(f"{platform.value} is already {status.value}")
        record_event(session, draft_id, "rejected_platform", {"platform": platform.value})
        session.commit()
    resolve_draft(svc, draft_id)


def reschedule(svc: Services, publication_id: str, scheduled_at: datetime) -> None:
    if scheduled_at.tzinfo is None or scheduled_at.utcoffset() is None:
        raise ValueError("scheduled_at must be timezone-aware")
    with svc.session_factory() as session:
        pub = session.get(Publication, publication_id)
        if pub is None:
            raise KeyError(publication_id)
        status = PubStatus(pub.status)
        if status is PubStatus.scheduled and pub.external_id:
            raise InvalidTransition(
                "already uploaded with a publish date; change it in the platform's own studio"
            )
        publisher = svc.publishers.get(Platform(pub.platform))
        loop_scheduled = publisher is not None and not publisher.native_schedule
        reopen = status is PubStatus.failed and (
            not pub.external_id or (publisher is not None and publisher.can_resume(pub.external_id))
        )
        if not reopen and status not in (PubStatus.pending, PubStatus.manual, PubStatus.scheduled):
            raise InvalidTransition(f"cannot reschedule a {status.value} publication")
        if pub.platform == Platform.youtube and youtube_too_close(scheduled_at, svc.clock()):
            raise InvalidTransition(TOO_CLOSE_ES)
        if reopen:  # nothing uploaded: the slot passed, so reopen as pending (guarded)
            res = session.execute(
                update(Publication)
                .where(Publication.id == pub.id, Publication.status == PubStatus.failed)
                .values(
                    status=PubStatus.pending,
                    scheduled_at=scheduled_at,
                    next_attempt_at=scheduled_at if loop_scheduled else None,
                    last_error=None,
                )
            )
            if res.rowcount != 1:
                raise InvalidTransition("publication is no longer failed")
        else:
            pub.scheduled_at = scheduled_at
            if loop_scheduled and status is PubStatus.pending and not pub.external_id:
                pub.next_attempt_at = scheduled_at
        record_event(
            session,
            pub.draft_id,
            "rescheduled",
            {"platform": Platform(pub.platform).value, "at": scheduled_at.isoformat()},
        )
        session.commit()


def retry_publication(svc: Services, publication_id: str, now: datetime) -> Publication:
    """failed -> pending (guarded), then run it. With an external_id the run reconciles via
    check() (R20) instead of submitting again."""
    with svc.session_factory() as session:
        cur = session.get(Publication, publication_id)
        if (
            cur is not None
            and cur.platform == Platform.youtube
            and PubStatus(cur.status) is PubStatus.failed
            and not cur.external_id
            and cur.scheduled_at is not None
            and youtube_too_close(cur.scheduled_at, now)
        ):  # nothing uploaded yet and the slot is gone: Edgar must reschedule first
            cur.last_error = TOO_CLOSE
            session.commit()
            session.refresh(cur)
            session.expunge(cur)
            return cur
        next_at = None
        publisher = svc.publishers.get(Platform(cur.platform)) if cur is not None else None
        if (
            cur is not None
            and publisher is not None
            and not publisher.native_schedule
            and cur.scheduled_at is not None
            and (not cur.external_id or publisher.can_resume(cur.external_id))
        ):  # loop-scheduled and about to (re)submit: never earlier than the chosen slot
            next_at = cur.scheduled_at
        res = session.execute(
            update(Publication)
            .where(Publication.id == publication_id, Publication.status == PubStatus.failed)
            .values(status=PubStatus.pending, next_attempt_at=next_at, last_error=None)
        )
        session.commit()
        pub = session.get(Publication, publication_id)
        if pub is None:
            raise KeyError(publication_id)
        draft_id = pub.draft_id
        won = res.rowcount == 1
    token = claim_publication(svc, publication_id, now) if won else 0
    if token:
        execute_publication(svc, publication_id, now, token=token)
        resolve_draft(svc, draft_id)
    with svc.session_factory() as session:
        out = session.get(Publication, publication_id)
        assert out is not None
        return out


def mark_manual_published(svc: Services, publication_id: str, url: str | None) -> None:
    """Edgar posted a manual package by hand and pastes the resulting URL."""
    now = svc.clock()
    with svc.session_factory() as session:
        pub = session.get(Publication, publication_id)
        if pub is None:
            raise KeyError(publication_id)
        transition_pub(pub, PubStatus.published)
        pub.url, pub.published_at, pub.last_error = url, now, None
        on_published(svc, session, pub)
        session.commit()


# --- draft resolution --------------------------------------------------------


def resolve_draft(svc: Services, draft_id: str, *, allow_reject: bool = True) -> None:
    """approved when every active/decided platform is decided (>= 1 approved); rejected if all."""
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        if draft is None or DraftState(draft.state) is not DraftState.ready_for_review:
            return
        pubs = {
            Platform(p.platform): PubStatus(p.status)
            for p in session.scalars(select(Publication).where(Publication.draft_id == draft_id))
        }
        required = set(active_platforms(svc)) | set(pubs)
        outcome = resolve_draft_after_platform_decision(pubs, required)
        if outcome is None or (outcome is DraftState.rejected and not allow_reject):
            return
        if not claim_draft(session, draft_id, [DraftState.ready_for_review], outcome):
            return
        record_event(session, draft_id, f"draft_{outcome.value}", {})
        if outcome is DraftState.rejected:
            set_idea_status(svc, session, draft, "new")
        session.commit()


# --- draft-level decisions (panel) -------------------------------------------


def skip_example(svc: Services, draft_id: str) -> None:
    """Publish without the example repo folder (links go to the default repo URL)."""
    with svc.session_factory() as session:
        example = session.get(Example, draft_id)
        if example is None:
            raise KeyError(draft_id)
        if example.commit_sha:
            raise InvalidTransition("example already published")
        example.validation = ExampleValidation.skipped
        record_event(session, draft_id, "example_skipped", {})
        session.commit()
