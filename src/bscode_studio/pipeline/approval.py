"""Per-platform approval and publication execution (spec sections 6 and 9).

Rules enforced here:
- R10: a Publication row exists only once Edgar decided on that platform.
- R20: ``submit()`` is never called for a publication that already has an ``external_id``;
  those are reconciled with ``check()``. A guarded UPDATE claims ``pending -> publishing`` so
  concurrent approvals/ticks never submit the same publication twice.
- The example repo folder is pushed once, on the first approval, before any submit.
"""

from __future__ import annotations

import json
import logging
import threading
from collections import Counter
from collections.abc import Sequence
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import case, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from bscode_studio.db.models import Draft, Example, PlatformText, Publication
from bscode_studio.db.session import record_event
from bscode_studio.domain.enums import DraftState, ExampleValidation, Platform, PubStatus
from bscode_studio.domain.states import (
    InvalidTransition,
    resolve_draft_after_platform_decision,
    transition_pub,
)
from bscode_studio.examples.repo import write_example
from bscode_studio.metadata.build import build_caption, build_youtube
from bscode_studio.pipeline.batch import ERR_LIMIT, set_idea_status, short_error
from bscode_studio.pipeline.platforms import active_platforms, paused_platforms
from bscode_studio.pipeline.services import (
    CAPTIONS,
    FINAL,
    THUMB,
    Services,
    claim_draft,
    load_storyboard,
    write_json,
)
from bscode_studio.publish.base import (
    TOO_CLOSE,
    TOO_CLOSE_ES,
    PublishContext,
    Publisher,
    PublishError,
    PublishResult,
    youtube_too_close,
)
from bscode_studio.publish.manual import ManualPublisher
from bscode_studio.publish.meta_auth import mark_meta_revoked
from bscode_studio.publish.meta_graph import MetaAuthError
from bscode_studio.publish.tiktok import TikTokAuthError
from bscode_studio.publish.tiktok_auth import mark_tiktok_revoked
from bscode_studio.storyboard.schema import PlatformTextDraft

log = logging.getLogger(__name__)

BACKOFF_SECONDS = (60, 600, 3600)
LOCKED_PRIVATE = "Locked private: needs API audit (flip visibility in YouTube Studio)"
_EXAMPLE_LOCK = threading.Lock()  # one example push at a time, across platforms
_INFLIGHT: Counter[str] = Counter()  # publications executing in THIS process right now
_INFLIGHT_LOCK = threading.Lock()


def is_inflight(pub_id: str) -> bool:
    """True while a thread of this process is inside ``execute_publication`` for the row."""
    with _INFLIGHT_LOCK:
        return _INFLIGHT[pub_id] > 0


class ExampleBlocked(Exception):
    """The example could not be published; the publication must fail with this message."""


def _check_message(platform: Platform) -> str:
    where = "YouTube Studio" if platform is Platform.youtube else platform.value
    return f"Interrupted while publishing; check {where} before retrying"


# --- approve / reject / reschedule -------------------------------------------


# Lyrics videos, and terminal art made without sound, get their song in the app, so IG/FB never
# go through the API (TikTok's inbox upload already lands in its editor, where it is added).
_SOUND_IN_APP = frozenset({Platform.instagram, Platform.facebook})


def sound_in_app(draft: Draft) -> bool:
    return draft.content_line == "lyrics" or (
        draft.content_line == "terminal" and draft.audio_rights == "library_only"
    )


def publisher_for(svc: Services, draft: Draft, platform: Platform) -> Publisher:
    publisher = svc.publishers[platform]
    if sound_in_app(draft) and platform in _SOUND_IN_APP and publisher.mode == "api":
        return ManualPublisher(platform)
    return publisher


def _publication(session: Session, draft_id: str, platform: Platform) -> Publication | None:
    return session.scalars(
        select(Publication).where(
            Publication.draft_id == draft_id, Publication.platform == platform
        )
    ).first()


TIKTOK_POST = "tiktok_post.json"  # Direct Post choices (privacy, interactions, disclosure)


def _read_tiktok_post(mdir: Path) -> dict | None:
    path = mdir / TIKTOK_POST
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log.warning("unreadable %s", path)
        return None
    return raw if isinstance(raw, dict) else None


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


def mark_manual_published(svc: Services, publication_id: str, url: str | None) -> None:
    """Edgar posted a manual package by hand and pastes the resulting URL."""
    now = svc.clock()
    with svc.session_factory() as session:
        pub = session.get(Publication, publication_id)
        if pub is None:
            raise KeyError(publication_id)
        transition_pub(pub, PubStatus.published)
        pub.url, pub.published_at, pub.last_error = url, now, None
        _on_published(svc, session, pub)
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


def _on_published(svc: Services, session: Session, pub: Publication) -> None:
    draft = session.get(Draft, pub.draft_id)
    if draft is not None:
        set_idea_status(svc, session, draft, "used")
    record_event(
        session,
        pub.draft_id,
        "published",
        {"platform": Platform(pub.platform).value, "url": pub.url},
    )


# --- publication execution ---------------------------------------------------


def claim_publication(svc: Services, pub_id: str, now: datetime) -> int:
    """Atomic ``pending -> publishing``. Returns the new ``claim_token`` (>= 1) for the single
    caller that won the row, else 0. The token fences superseded attempts."""
    with svc.session_factory() as session:
        res = session.execute(
            update(Publication)
            .where(
                Publication.id == pub_id,
                Publication.status == PubStatus.pending,
                or_(Publication.next_attempt_at.is_(None), Publication.next_attempt_at <= now),
            )
            .values(
                status=PubStatus.publishing,
                attempts=Publication.attempts + 1,
                claim_token=Publication.claim_token + 1,
                next_attempt_at=None,
                updated_at=now,
            )
        )
        if res.rowcount != 1:
            session.commit()
            return 0
        token = session.scalar(select(Publication.claim_token).where(Publication.id == pub_id))
        session.commit()
        return int(token or 0)


def _ensure_example(svc: Services, draft_id: str, now: datetime) -> None:
    """Push the example once (first approval) and set ``repo_url``; raises ExampleBlocked."""
    with _EXAMPLE_LOCK, svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        assert draft is not None
        if draft.repo_url:
            return
        example = session.get(Example, draft_id)
        if example is None or ExampleValidation(example.validation) is ExampleValidation.skipped:
            draft.repo_url = svc.settings.default_repo_url
            session.commit()
            return
        if ExampleValidation(example.validation) is ExampleValidation.failed:
            raise ExampleBlocked(
                "example push failed: validation failed; skip the example or regenerate"
            )
        if example.commit_sha and example.url:
            draft.repo_url = example.url
            session.commit()
            return
        block = load_storyboard(draft.storyboard_json).example
        if block is None:
            draft.repo_url = svc.settings.default_repo_url
            session.commit()
            return
        try:
            svc.examples.ensure()
            folder = write_example(block, svc.examples.clone_dir, now.year)
            sha, url = svc.examples.publish(folder, f"add {block.slug}")
        except Exception as exc:
            try:  # app-owned clone: drop leftovers by resetting, never rmtree
                svc.examples.reset_to_upstream()
            except Exception:
                pass
            raise ExampleBlocked(f"example push failed: {short_error(exc)}") from exc
        example.commit_sha, example.url, draft.repo_url = sha, url, url
        record_event(session, draft_id, "example_published", {"url": url})
        session.commit()


def _build_ctx(svc: Services, session: Session, draft: Draft, pub: Publication) -> PublishContext:
    platform = Platform(pub.platform)
    row = session.get(PlatformText, (draft.id, platform))  # composite PK
    if row is None:
        raise ValueError(f"no texts for {platform.value}")
    texts = PlatformTextDraft(
        title_es=row.title_es or "",
        title_en=row.title_en or "",
        body_es=row.body_es or "",
        body_en=row.body_en or "",
        hashtags=list(row.hashtags or []),
    )
    sb = load_storyboard(draft.storyboard_json)
    repo = draft.repo_url or svc.settings.default_repo_url
    handle = svc.settings.handle
    mdir = svc.media_dir(draft.id)
    video = mdir / FINAL
    if not video.is_file():
        raise ValueError("final video is missing")
    thumb = mdir / THUMB
    captions = {
        lang: mdir / names[0] for lang, names in CAPTIONS.items() if (mdir / names[0]).is_file()
    }
    assert pub.scheduled_at is not None
    return PublishContext(
        draft_id=draft.id,
        video=video,
        thumbnail=thumb if thumb.is_file() else None,
        captions=captions,
        youtube=build_youtube(texts, repo, handle, draft.synthetic_voice, sb.keywords)
        if platform is Platform.youtube
        else None,
        caption_text=None
        if platform is Platform.youtube
        else build_caption(platform, texts, repo, handle, draft.synthetic_voice),
        scheduled_at=pub.scheduled_at,
        synthetic=draft.synthetic_voice,
        tiktok=_read_tiktok_post(mdir) if platform is Platform.tiktok else None,
    )


def execute_publication(
    svc: Services, pub_id: str, now: datetime | None = None, token: int | None = None
) -> None:
    """Run a claimed (``publishing``) publication: example -> metadata -> submit/reconcile.
    ``token`` is the claim token this attempt owns; every write below is fenced by it."""
    with _INFLIGHT_LOCK:
        _INFLIGHT[pub_id] += 1
    try:
        _execute(svc, pub_id, now or svc.clock(), token)
    finally:
        with _INFLIGHT_LOCK:
            _INFLIGHT[pub_id] -= 1
            if _INFLIGHT[pub_id] <= 0:
                del _INFLIGHT[pub_id]


def _execute(svc: Services, pub_id: str, now: datetime, token: int | None) -> None:
    with svc.session_factory() as session:
        pub = session.get(Publication, pub_id)
        assert pub is not None
        if token is None:
            token = pub.claim_token
        draft = session.get(Draft, pub.draft_id)
        assert draft is not None
        platform = Platform(pub.platform)
        external_id = pub.external_id
        record_event(
            session,
            draft.id,
            "publish_attempt",
            {"platform": platform.value, "attempt": pub.attempts},
        )
        session.commit()
    publisher = publisher_for(svc, draft, platform)

    resume_id = external_id if external_id and publisher.can_resume(external_id) else None
    if external_id and resume_id is None:  # R20: already uploaded; reconcile, never resubmit
        _settle(svc, pub_id, lambda: publisher.check(external_id), now, token)
        return
    try:
        _ensure_example(svc, draft.id, now)
    except ExampleBlocked as exc:
        _fail(svc, pub_id, str(exc), retryable=False, now=now, token=token)
        return
    except Exception as exc:
        _fail(
            svc,
            pub_id,
            f"example push failed: {short_error(exc)}",
            retryable=False,
            now=now,
            token=token,
        )
        return

    try:
        with svc.session_factory() as session:
            pub = session.get(Publication, pub_id)
            draft = session.get(Draft, draft.id)
            assert pub is not None and draft is not None
            ctx = _build_ctx(svc, session, draft, pub)
    except Exception as exc:
        _fail(
            svc,
            pub_id,
            f"could not build publish context: {short_error(exc)}",
            False,
            now,
            token=token,
        )
        return
    ctx.resume_id = resume_id
    ctx.checkpoint = _make_checkpoint(svc, pub_id, token)
    _settle(svc, pub_id, lambda: publisher.submit(ctx), now, token)


def _make_checkpoint(svc: Services, pub_id: str, token: int):  # noqa: ANN202
    """Persist a resumable id the moment the platform hands one out (own short session).
    Raises when the row is no longer ours so the publisher aborts before uploading more."""

    def checkpoint(external_id: str) -> None:
        with svc.session_factory() as session:
            res = session.execute(
                update(Publication)
                .where(
                    Publication.id == pub_id,
                    Publication.status == PubStatus.publishing,
                    Publication.claim_token == token,
                )
                .values(external_id=external_id, updated_at=svc.clock())
            )
            session.commit()
            if res.rowcount != 1:
                raise RuntimeError(
                    "checkpoint not stored: this attempt no longer owns the publication"
                )

    return checkpoint


def _settle(svc: Services, pub_id: str, call, now: datetime, token: int) -> None:  # noqa: ANN001
    try:
        result = call()
    except PublishError as exc:
        if isinstance(exc, MetaAuthError):
            _record_meta_revoked(svc, exc.rejected)
        elif isinstance(exc, TikTokAuthError):
            _record_tiktok_revoked(svc, exc.rejected)
        if exc.clear_resume:  # the stored resume id is dead: drop it, a retry starts fresh
            _fail(svc, pub_id, str(exc), False, now, clear_external=True, token=token)
        else:
            _fail(svc, pub_id, str(exc), exc.retryable, now, token=token)
        return
    except Exception as exc:  # unknown outcome: do not risk a duplicate upload by retrying
        _fail(
            svc,
            pub_id,
            f"unexpected publisher error: {type(exc).__name__}",
            False,
            now,
            token=token,
        )
        return
    apply_result(svc, pub_id, result, now, token=token)


def _record_meta_revoked(svc: Services, rejected: str | None) -> None:
    """Persist that Meta rejected the token so the panel/doctor stop saying "conectado"."""
    try:
        mark_meta_revoked(svc.settings.secrets_dir, rejected=rejected)
    except OSError:
        log.warning("Meta: no se pudo marcar el token como revocado")  # never log the token


def _record_tiktok_revoked(svc: Services, rejected: str | None) -> None:
    """Persist that TikTok rejected the token so the panel/doctor stop saying "conectado"."""
    try:
        mark_tiktok_revoked(svc.settings.secrets_dir, rejected=rejected)
    except OSError:
        log.warning("TikTok: no se pudo marcar el token como revocado")  # never log the token


def apply_result(
    svc: Services, pub_id: str, res: PublishResult, now: datetime, token: int | None = None
) -> bool:
    """Store a publisher result. Returns True when something changed (events only then).
    With a ``token`` the result of a superseded attempt is dropped, except that a published
    result is never lost (a live post exists)."""
    with svc.session_factory() as session:
        pub = session.get(Publication, pub_id)
        assert pub is not None
        new = PubStatus(res.status)
        current = PubStatus(pub.status)
        if token is not None and pub.claim_token != token:
            return _apply_superseded(svc, session, pub, res, now)
        if res.external_id:
            pub.external_id = res.external_id  # never lose an uploaded id, whatever happens next
        if res.url:
            pub.url = res.url
        last_error = LOCKED_PRIVATE if res.locked_private else None
        if new is current and pub.last_error == last_error:
            session.commit()
            return False
        if new is not current:
            try:
                transition_pub(pub, new)
            except InvalidTransition:
                pub.last_error = f"publisher returned unexpected status {new.value}"[:ERR_LIMIT]
                record_event(session, pub.draft_id, "publish_unexpected", {"status": new.value})
                session.commit()
                return True
        pub.next_attempt_at = None
        pub.last_error = last_error
        platform = Platform(pub.platform)
        record_event(
            session,
            pub.draft_id,
            "publish_result",
            {
                "platform": platform.value,
                "status": new.value,
                "external_id": res.external_id,
                "quota_units": res.quota_units,
                "locked_private": res.locked_private,
            },
        )
        if res.warnings:
            record_event(
                session,
                pub.draft_id,
                "publish_warnings",
                {"platform": platform.value, "warnings": [w[:300] for w in res.warnings]},
            )
        if new is PubStatus.published:
            pub.published_at = now
            _on_published(svc, session, pub)
        session.commit()
        return True


def _apply_superseded(
    svc: Services, session: Session, pub: Publication, res: PublishResult, now: datetime
) -> bool:
    """A newer attempt owns the row. Drop the result, but never lose a published post."""
    live = PubStatus(res.status) is PubStatus.published
    record_event(
        session,
        pub.draft_id,
        "publish_superseded",
        {
            "platform": Platform(pub.platform).value,
            "status": PubStatus(res.status).value,
            "external_id": res.external_id,
            "url": res.url,
        },
    )
    changed = True
    if live and PubStatus(pub.status) is not PubStatus.published:
        pub.status = PubStatus.published  # a live post exists: record it whatever the row says
        pub.external_id = res.external_id or pub.external_id
        pub.url = res.url or pub.url
        pub.published_at, pub.next_attempt_at, pub.last_error = now, None, None
        _on_published(svc, session, pub)
    else:
        log.info("publication %s: result of a superseded attempt dropped", pub.id)
        changed = False
    session.commit()
    return changed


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


def _fail(
    svc: Services,
    pub_id: str,
    message: str,
    retryable: bool,
    now: datetime,
    clear_external: bool = False,
    token: int | None = None,
) -> None:
    """Non-retryable -> failed; retryable -> back to pending at +60/600/3600 s, then failed.
    ``clear_external`` drops a dead resume id (never combined with a retry)."""
    message = message[:ERR_LIMIT]
    with svc.session_factory() as session:
        pub = session.get(Publication, pub_id)
        assert pub is not None
        if PubStatus(pub.status) is not PubStatus.publishing or (
            token is not None and pub.claim_token != token
        ):
            log.info("publication %s is %s; late failure ignored", pub_id, pub.status)
            return  # e.g. fail_stuck settled it, or a newer attempt owns the row
        transition_pub(pub, PubStatus.failed)
        if clear_external:
            pub.external_id = None
        retry = retryable and pub.attempts <= len(BACKOFF_SECONDS)
        if retry:
            transition_pub(pub, PubStatus.pending)  # failed -> pending: waits for next_attempt_at
            pub.next_attempt_at = now + timedelta(seconds=BACKOFF_SECONDS[pub.attempts - 1])
        pub.last_error = message
        record_event(
            session,
            pub.draft_id,
            "publish_failed",
            {
                "platform": Platform(pub.platform).value,
                "error": message[:500],
                "attempt": pub.attempts,
                "retry_at": pub.next_attempt_at.isoformat()
                if retry and pub.next_attempt_at
                else None,
            },
        )
        session.commit()


def fail_stuck(svc: Services, pub: Publication, now: datetime, cutoff: datetime | None) -> bool:
    """Guarded ``publishing -> failed`` for an interrupted submit; True if this call did it."""
    cond = [Publication.id == pub.id, Publication.status == PubStatus.publishing]
    if cutoff is not None:
        cond.append(Publication.updated_at <= cutoff)
    message = _check_message(Platform(pub.platform))
    with svc.session_factory() as session:
        res = session.execute(
            update(Publication)
            .where(*cond)
            .values(status=PubStatus.failed, last_error=message, updated_at=now)
        )
        if res.rowcount == 1:
            record_event(
                session,
                pub.draft_id,
                "publish_failed",
                {"platform": Platform(pub.platform).value, "error": message, "interrupted": True},
            )
        session.commit()
        return res.rowcount == 1


def requeue_resumable(
    svc: Services, pub: Publication, now: datetime, cutoff: datetime | None
) -> bool:
    """Guarded ``publishing -> pending`` (attempt on the next tick) for an interrupted submit
    whose external_id is resumable; True if this call did it."""
    cond = [Publication.id == pub.id, Publication.status == PubStatus.publishing]
    if cutoff is not None:
        cond.append(Publication.updated_at <= cutoff)
    with svc.session_factory() as session:
        res = session.execute(
            update(Publication)
            .where(*cond)
            .values(
                status=PubStatus.pending,
                # the dead attempt must not eat the retry budget: the next claim re-adds it
                attempts=case((Publication.attempts > 0, Publication.attempts - 1), else_=0),
                next_attempt_at=now,
                last_error="Interrupted while publishing; resuming",
                updated_at=now,
            )
        )
        if res.rowcount == 1:
            record_event(
                session,
                pub.draft_id,
                "publish_resume_queued",
                {"platform": Platform(pub.platform).value, "external_id": pub.external_id},
            )
        session.commit()
        return res.rowcount == 1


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
