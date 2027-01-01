"""Publishes approved art posts: on time, once, and without asking the user for anything."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, select, update

from bscode_studio.art.accounts import ArtNotConnected, art_client, mark_art_revoked
from bscode_studio.art.build import (
    copy_name,
    cover_at,
    format_of,
    load_pieces,
    needs_song,
    post_dir,
)
from bscode_studio.art.calendar import LATE_AFTER, is_late, load_rhythm, next_free
from bscode_studio.art.facebook import publish_facebook
from bscode_studio.art.instagram import publish_instagram
from bscode_studio.art.meta import ArtFile, ArtJob
from bscode_studio.art.posts import full_text, taken_days
from bscode_studio.db.models import ArtAsset, ArtPlan, ArtPost, ArtPostItem, ArtPublication
from bscode_studio.domain.enums import ArtState, PlanState, Platform, PubStatus
from bscode_studio.pipeline.services import Services
from bscode_studio.publish.base import PublishError
from bscode_studio.publish.meta_auth import MetaToken
from bscode_studio.publish.meta_graph import GraphClient, MetaAuthError

log = logging.getLogger(__name__)

BACKOFF_SECONDS = (60, 600, 3600, 10800, 21600, 43200)
REFUSED_ATTEMPTS = 3
PERMISSION_WAIT = timedelta(minutes=15)
MISSING_COPY = "Falta una copia preparada: abre la publicación y vuelve a prepararla"
UNEXPECTED = "Error inesperado al publicar"

Connect = Callable[..., tuple[GraphClient, MetaToken]]
_PUBLISH = {Platform.instagram: publish_instagram, Platform.facebook: publish_facebook}


class _NotOurs(Exception):
    """The approval was taken away, or another run has the row: nothing more to do here."""


@dataclass(frozen=True)
class _Claim:
    """A publication that only this run may touch, as it was when it was taken."""

    id: str
    post_id: str
    network: Platform
    part: str
    token: int
    attempts: int
    checkpoint: dict


@dataclass(frozen=True)
class _Material:
    account_key: str
    files: list[ArtFile]
    caption: str
    cover_second: float


def art_tick(
    svc: Services, connect: Connect = art_client, sleep: Callable[[float], None] = time.sleep
) -> None:
    """Move what is too late to its next day and publish what is due."""
    now = svc.clock()
    for post_id in _late_posts(svc, now):
        with _keep_going(post_id):
            _move(svc, post_id, now)
    for publication_id in _due(svc, now):
        with _keep_going(publication_id):
            claim = _claim(svc, publication_id)
            if claim is not None:
                _attempt(svc, claim, connect, sleep)


@contextmanager
def _keep_going(row_id: str) -> Iterator[None]:
    """One row never stops the others."""
    try:
        yield
    except Exception as exc:
        log.warning("art %s: %s", row_id, type(exc).__name__)


def recover_art(svc: Services) -> list[str]:
    """Startup: free what a dead process was publishing; returns the posts left to prepare."""
    now = svc.clock()
    with svc.session_factory() as session:
        session.execute(
            update(ArtPublication)
            .where(ArtPublication.status == PubStatus.publishing)
            .values(
                status=PubStatus.pending,
                claim_token=ArtPublication.claim_token + 1,
                next_attempt_at=now,
                updated_at=now,
            )
        )
        session.execute(delete(ArtPlan).where(ArtPlan.state == PlanState.thinking))
        pending = session.scalars(
            select(ArtPost)
            .where(ArtPost.state.in_((ArtState.draft, ArtState.preparing)))
            .order_by(ArtPost.created_at)
        )
        unfinished = [post.id for post in pending if not needs_song(post)]
        session.commit()
    return unfinished


def retry_art(svc: Services, publication_id: str) -> None:
    """Put a failed publication back in line for now. LookupError if it did not fail."""
    now = svc.clock()
    with svc.session_factory() as session:
        changed = session.execute(
            update(ArtPublication)
            .where(ArtPublication.id == publication_id, ArtPublication.status == PubStatus.failed)
            .values(
                status=PubStatus.pending,
                attempts=0,
                scheduled_at=now,
                next_attempt_at=None,
                last_error=None,
                updated_at=now,
            )
        ).rowcount
        session.commit()
    if not changed:
        raise LookupError(publication_id)


# --- late posts --------------------------------------------------------------------------


def _late_posts(svc: Services, now: datetime) -> list[str]:
    first = func.min(ArtPublication.scheduled_at)
    with svc.session_factory() as session:
        return list(
            session.scalars(
                select(ArtPublication.post_id)
                .join(ArtPost, ArtPost.id == ArtPublication.post_id)
                .where(
                    ArtPost.state == ArtState.approved,
                    ArtPublication.status == PubStatus.pending,
                    ArtPublication.scheduled_at < now - LATE_AFTER,
                )
                .group_by(ArtPublication.post_id)
                .order_by(first, ArtPublication.post_id)
            )
        )


def _untouched(row: ArtPublication) -> bool:
    return row.status is PubStatus.pending and not row.attempts and not row.checkpoint


def _move(svc: Services, post_id: str, now: datetime) -> None:
    """Give a late post its next free day, unless some part of it already started to go out."""
    with svc.session_factory() as session:
        post = session.get(ArtPost, post_id)
        rows = session.scalars(
            select(ArtPublication).where(ArtPublication.post_id == post_id)
        ).all()
        if post is None or not rows or not all(_untouched(r) for r in rows):
            return
        planned = min(r.scheduled_at for r in rows)
        if not is_late(planned, now):
            return
        when = next_free(
            now,
            taken_days(svc, post.account_key, without=post_id),
            load_rhythm(svc.settings.data_dir, post.account_key),
            ZoneInfo(svc.settings.timezone),
        )
        moved = session.execute(
            update(ArtPublication)
            .where(
                ArtPublication.post_id == post_id,
                ArtPublication.status == PubStatus.pending,
                ArtPublication.attempts == 0,
            )
            .values(scheduled_at=when, next_attempt_at=None, updated_at=now)
        ).rowcount
        if moved != len(rows):  # another run took one meanwhile
            session.rollback()
            return
        session.execute(
            update(ArtPost)
            .where(ArtPost.id == post_id)
            .values(moved_from=post.moved_from or planned, updated_at=now)
        )
        session.commit()
    log.info("art post %s was late: moved to %s", post_id, when.isoformat())


# --- one publication ---------------------------------------------------------------------


def _due(svc: Services, now: datetime) -> list[str]:
    with svc.session_factory() as session:
        return list(
            session.scalars(
                select(ArtPublication.id)
                .join(ArtPost, ArtPost.id == ArtPublication.post_id)
                .where(
                    ArtPost.state == ArtState.approved,
                    ArtPublication.status == PubStatus.pending,
                    func.coalesce(ArtPublication.next_attempt_at, ArtPublication.scheduled_at)
                    <= now,
                )
                .order_by(
                    ArtPublication.scheduled_at,
                    ArtPublication.network.desc(),  # Instagram first
                    ArtPublication.part,
                )
            )
        )


def _claim(svc: Services, publication_id: str) -> _Claim | None:
    """Take the row for this run; None when another one was faster or it is gone."""
    with svc.session_factory() as session:
        row = session.get(ArtPublication, publication_id)
        if row is None:
            return None
        claim = _Claim(
            id=row.id,
            post_id=row.post_id,
            network=Platform(row.network),
            part=row.part,
            token=row.claim_token + 1,
            attempts=row.attempts,
            checkpoint=dict(row.checkpoint or {}),
        )
        taken = session.execute(
            update(ArtPublication)
            .where(
                ArtPublication.id == claim.id,
                ArtPublication.status == PubStatus.pending,
                ArtPublication.claim_token == row.claim_token,
            )
            .values(status=PubStatus.publishing, claim_token=claim.token, updated_at=svc.clock())
        ).rowcount
        session.commit()
    return claim if taken else None


def _write(svc: Services, claim: _Claim, **values: object) -> None:
    """Change the row while it is still ours."""
    with svc.session_factory() as session:
        changed = session.execute(
            update(ArtPublication)
            .where(
                ArtPublication.id == claim.id,
                ArtPublication.status == PubStatus.publishing,
                ArtPublication.claim_token == claim.token,
            )
            .values(updated_at=svc.clock(), **values)
        ).rowcount
        session.commit()
    if not changed:
        raise _NotOurs


def _attempt(
    svc: Services, claim: _Claim, connect: Connect, sleep: Callable[[float], None]
) -> None:
    key = ""
    try:
        material = _material(svc, claim)
        key = material.account_key
        client, token = connect(svc.settings, key)
        try:
            _write(svc, claim)  # still approved? nothing has been sent yet
            job = ArtJob(
                files=material.files,
                caption=material.caption,
                cover_second=material.cover_second,
                state=claim.checkpoint,
                save=lambda state: _write(svc, claim, checkpoint=dict(state)),
                now=svc.clock,
            )
            result = _PUBLISH[claim.network](client, token, job, sleep=sleep)
        finally:
            client.close()
        _write(
            svc,
            claim,
            status=PubStatus.published,
            external_id=result.external_id,
            url=result.url,
            published_at=svc.clock(),
            next_attempt_at=None,
            last_error=None,
            notice="; ".join(result.warnings) or None,
        )
    except _NotOurs:
        log.info("art publication %s is no longer ours", claim.id)
    except (ArtNotConnected, MetaAuthError) as exc:
        if isinstance(exc, MetaAuthError):
            mark_art_revoked(svc.settings.secrets_dir, key, svc.clock(), rejected=exc.rejected)
        _write(
            svc,
            claim,
            status=PubStatus.pending,
            next_attempt_at=svc.clock() + PERMISSION_WAIT,
            last_error=str(exc),
        )
    except PublishError as exc:
        _postpone(svc, claim, str(exc), retryable=exc.retryable)
    except Exception as exc:  # its text could carry a token
        log.warning("art publication %s: unexpected %s", claim.id, type(exc).__name__)
        _postpone(svc, claim, UNEXPECTED, retryable=True)


def _postpone(svc: Services, claim: _Claim, message: str, *, retryable: bool) -> None:
    """Wait longer each time, and give up sooner on what Meta refuses."""
    attempts = claim.attempts + 1
    failed = attempts >= (len(BACKOFF_SECONDS) + 1 if retryable else REFUSED_ATTEMPTS)
    wait = None if failed else timedelta(seconds=BACKOFF_SECONDS[attempts - 1])
    _write(
        svc,
        claim,
        status=PubStatus.failed if failed else PubStatus.pending,
        attempts=attempts,
        next_attempt_at=None if wait is None else svc.clock() + wait,
        last_error=message,
    )


def _material(svc: Services, claim: _Claim) -> _Material:
    """What has to be sent, checked on disk before talking to Meta."""
    with svc.session_factory() as session:
        post = session.get(ArtPost, claim.post_id)
        if post is None:
            raise _NotOurs
        pieces = load_pieces(session, post.id)
    files = _files(post, pieces, claim, post_dir(svc, post)) if pieces else []
    if not files or not all(f.path.is_file() for f in files):
        raise PublishError(MISSING_COPY, retryable=False)
    return _Material(post.account_key, files, full_text(post), cover_at(post))


def _files(
    post: ArtPost, pieces: list[tuple[ArtPostItem, ArtAsset]], claim: _Claim, folder: Path
) -> list[ArtFile]:
    """Instagram takes everything; the Facebook album, the photos; a part, its own reel."""
    if format_of(post, pieces) == "reel":
        item, asset = pieces[0]
        return [ArtFile(asset.id, "video", folder / "final.mp4", item.alt_text)]
    files = []
    for position, (item, asset) in enumerate(pieces):
        if claim.part != "main":
            if asset.id != claim.part:
                continue
            name = copy_name(position, asset.kind, reel=True)
        elif claim.network is Platform.facebook and asset.kind != "photo":
            continue
        else:
            name = copy_name(position, asset.kind)
        files.append(ArtFile(asset.id, asset.kind, folder / name, item.alt_text))
    return files
