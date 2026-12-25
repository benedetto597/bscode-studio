"""Publication execution, reconciliation, backoff and recovery (spec section 9).

Rules enforced here:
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
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import case, or_, select, update
from sqlalchemy.orm import Session

from bscode_studio.db.models import Draft, Example, PlatformText, Publication
from bscode_studio.db.session import record_event
from bscode_studio.domain.enums import ExampleValidation, Platform, PubStatus
from bscode_studio.domain.states import InvalidTransition, transition_pub
from bscode_studio.examples.repo import write_example
from bscode_studio.metadata.build import build_caption, build_youtube
from bscode_studio.pipeline.batch import ERR_LIMIT, set_idea_status, short_error
from bscode_studio.pipeline.services import CAPTIONS, FINAL, THUMB, Services, load_storyboard
from bscode_studio.publish.base import PublishContext, Publisher, PublishError, PublishResult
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


def on_published(svc: Services, session: Session, pub: Publication) -> None:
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
            on_published(svc, session, pub)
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
        on_published(svc, session, pub)
    else:
        log.info("publication %s: result of a superseded attempt dropped", pub.id)
        changed = False
    session.commit()
    return changed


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
