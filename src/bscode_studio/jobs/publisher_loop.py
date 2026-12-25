"""Publisher loop: retries, due checks and recovery of interrupted publications."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import or_, select

from bscode_studio.db.models import Publication
from bscode_studio.db.session import record_event
from bscode_studio.domain.enums import Platform, PubStatus
from bscode_studio.pipeline.approval import resolve_draft
from bscode_studio.pipeline.publishing import (
    apply_result,
    claim_publication,
    execute_publication,
    fail_stuck,
    is_inflight,
    requeue_resumable,
)
from bscode_studio.pipeline.services import Services
from bscode_studio.publish.base import PublishError
from bscode_studio.publish.tiktok import PUBLISH_PREFIX as TIKTOK_PREFIX

log = logging.getLogger(__name__)

STUCK_AFTER = timedelta(minutes=30)


def _recover(svc: Services, now: datetime, older_than: timedelta | None) -> int:
    """Publications stuck in ``publishing``: a resumable external id goes back to ``pending``
    (resumed on the next tick); any other external id is reconciled with check() (R20);
    without one they fail so a human verifies the platform. Never blindly resubmitted."""
    cutoff = None if older_than is None else now - older_than
    with svc.session_factory() as session:
        stmt = select(Publication).where(Publication.status == PubStatus.publishing)
        if cutoff is not None:
            stmt = stmt.where(Publication.updated_at <= cutoff)
        stuck = list(session.scalars(stmt))
    count = 0
    for pub in stuck:
        if is_inflight(pub.id):  # a live thread of this process still owns it
            continue
        publisher = svc.publishers.get(Platform(pub.platform))
        if pub.external_id and publisher is not None and publisher.can_resume(pub.external_id):
            if requeue_resumable(svc, pub, now, cutoff):
                count += 1
            continue
        if pub.external_id:
            try:
                result = svc.publishers[Platform(pub.platform)].check(pub.external_id)
            except Exception as exc:
                log.warning("check failed for stuck publication %s: %s", pub.id, type(exc).__name__)
            else:
                apply_result(svc, pub.id, result, now)
                count += 1
                continue
        if fail_stuck(svc, pub, now, cutoff):
            count += 1
    return count


def recover_publications(svc: Services) -> int:
    """Startup recovery: every ``publishing`` row belongs to a dead process."""
    return _recover(svc, svc.clock(), None)


def publisher_tick(svc: Services, now: datetime) -> None:
    _recover(svc, now, STUCK_AFTER)
    _run_due_attempts(svc, now)
    _check_scheduled(svc, now)
    _check_tiktok_inbox(svc, now)


def _run_due_attempts(svc: Services, now: datetime) -> None:
    """Pending publications whose backoff elapsed (or that never got claimed)."""
    with svc.session_factory() as session:
        due = list(
            session.execute(
                select(Publication.id, Publication.draft_id).where(
                    Publication.status == PubStatus.pending,
                    or_(Publication.next_attempt_at.is_(None), Publication.next_attempt_at <= now),
                )
            )
        )
    for pub_id, draft_id in due:
        try:
            token = claim_publication(svc, pub_id, now)
            if token:
                execute_publication(svc, pub_id, now, token=token)
            resolve_draft(svc, draft_id)
        except Exception:
            log.exception("publisher tick: attempt for %s failed", pub_id)


def _delay(pub: Publication, now: datetime) -> timedelta:
    """Re-check spacing for scheduled items that did not change: 10 min, then 1 h, then 6 h."""
    due = pub.scheduled_at or now
    age = now - due
    if age < timedelta(hours=1):
        return timedelta(minutes=10)
    if age < timedelta(hours=6):
        return timedelta(hours=1)
    return timedelta(hours=6)


def _defer(svc: Services, pub: Publication, now: datetime, error: str | None = None) -> None:
    with svc.session_factory() as session:
        row = session.get(Publication, pub.id)
        if row is None or PubStatus(row.status) is not PubStatus.scheduled:
            return
        row.next_attempt_at = now + _delay(pub, now)
        if error is not None and row.last_error != error:
            row.last_error = error
            record_event(session, row.draft_id, "publish_check_failed", {"error": error})
            log.warning("publication %s: %s", row.id, error)
        session.commit()


def _check_scheduled(svc: Services, now: datetime) -> None:
    with svc.session_factory() as session:
        rows = list(
            session.scalars(
                select(Publication).where(
                    Publication.status == PubStatus.scheduled,
                    Publication.external_id.is_not(None),
                    or_(Publication.scheduled_at.is_(None), Publication.scheduled_at <= now),
                    or_(Publication.next_attempt_at.is_(None), Publication.next_attempt_at <= now),
                )
            )
        )
    for pub in rows:
        publisher = svc.publishers.get(Platform(pub.platform))
        if publisher is None or not pub.external_id:
            continue
        try:
            result = publisher.check(pub.external_id)
        except PublishError as exc:
            _defer(svc, pub, now, f"check failed: {exc}"[:300])
            continue
        except Exception as exc:
            _defer(svc, pub, now, f"check failed: {type(exc).__name__}")
            continue
        try:
            apply_result(svc, pub.id, result, now)
            _defer(svc, pub, now)  # no-op unless still scheduled
        except Exception:
            log.exception("publisher tick: applying check for %s failed", pub.id)


def _check_tiktok_inbox(svc: Services, now: datetime) -> None:
    """Videos sent to the TikTok inbox stay ``manual`` until the creator posts them; poll
    ``status/fetch`` (spaced like scheduled checks) and record the post once it is live."""
    publisher = svc.publishers.get(Platform.tiktok)
    if publisher is None or publisher.mode != "api":
        return
    with svc.session_factory() as session:
        rows = list(
            session.scalars(
                select(Publication).where(
                    Publication.platform == Platform.tiktok,
                    Publication.status == PubStatus.manual,
                    Publication.external_id.like(f"{TIKTOK_PREFIX}%"),
                    or_(Publication.next_attempt_at.is_(None), Publication.next_attempt_at <= now),
                )
            )
        )
    for pub in rows:
        assert pub.external_id is not None
        try:
            result = publisher.check(pub.external_id)
        except Exception as exc:
            log.warning("tiktok inbox check for %s failed: %s", pub.id, type(exc).__name__)
            result = None
        if result is not None and PubStatus(result.status) is PubStatus.published:
            try:
                apply_result(svc, pub.id, result, now)
            except Exception:
                log.exception("publisher tick: applying tiktok check for %s failed", pub.id)
            continue
        with svc.session_factory() as session:
            row = session.get(Publication, pub.id)
            if row is not None and PubStatus(row.status) is PubStatus.manual:
                row.next_attempt_at = now + _delay(row, now)
                session.commit()
