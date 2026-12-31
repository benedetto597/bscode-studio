"""Art publisher for Facebook Pages (photos, albums, and reels) with idempotent recovery."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from datetime import datetime, timedelta

from bscode_studio.art.meta import ArtFile, ArtJob, hide_photo, parse_timestamp, same_post
from bscode_studio.domain.enums import PubStatus
from bscode_studio.publish.base import PublishContext, PublishError, PublishResult
from bscode_studio.publish.facebook import (
    PUBLISHED_MESSAGE,
    FacebookReelsPublisher,
    _absolute,
)
from bscode_studio.publish.meta_auth import MetaToken
from bscode_studio.publish.meta_graph import GraphClient, MetaAuthError

HIDDEN_MAX_AGE = timedelta(hours=20)
RETRY_FEED_AFTER = timedelta(minutes=10)
COPYRIGHT_WARNING = "Facebook detectó música con derechos en este reel"
PERMALINK_WARNING = "Facebook: publicado, pero no se pudo obtener el enlace"


def publish_facebook(
    client: GraphClient,
    token: MetaToken,
    job: ArtJob,
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> PublishResult:
    """Publish one art job (photos/album or single reel) to a Facebook Page."""
    if not job.files:
        raise PublishError("No hay archivos para publicar en Facebook", retryable=False)
    if len(job.files) == 1 and job.files[0].kind == "video":
        return _publish_reel(client, token, job.files[0], job, sleep)
    return _publish_photos(client, token, job)


def _fresh_hidden_id(entry: object, now: datetime) -> str | None:
    if not isinstance(entry, dict):
        return None
    photo_id = entry.get("id")
    created_at = parse_timestamp(entry.get("at"))
    if not photo_id or created_at is None:
        return None
    if now - created_at < HIDDEN_MAX_AGE:
        return str(photo_id)
    return None


def _check_sent_feed(client: GraphClient, token: MetaToken, job: ArtJob) -> PublishResult | None:
    sent_at = parse_timestamp(job.state.get("sent_at"))
    if sent_at is None:
        return None
    listing = client.get(
        f"{token.page_id}/feed",
        fields="id,message,created_time,permalink_url",
    )
    raw = listing.get("data") if isinstance(listing, dict) else None
    items = [
        item
        for item in (raw if isinstance(raw, list) else [])
        if isinstance(item, dict) and "/reel/" not in str(item.get("permalink_url") or "")
    ]
    match = same_post(items, "message", "created_time", job.caption, sent_at)
    if match is not None:
        url = _absolute(match.get("permalink_url"))
        warnings = [] if url else [PERMALINK_WARNING]
        return PublishResult(
            status=PubStatus.published,
            external_id=str(match["id"]) if match.get("id") else None,
            url=url,
            warnings=warnings,
        )
    if job.now() - sent_at < RETRY_FEED_AFTER:
        raise PublishError(
            "Facebook aún puede estar publicando las fotos; se reintentará",
            retryable=True,
        )
    return None


def _ensure_hidden_photos(client: GraphClient, token: MetaToken, job: ArtJob) -> list[str]:
    photo_ids: list[str] = []
    for file in job.files:
        hidden = job.state.get("hidden")
        entry = hidden.get(file.asset_id) if isinstance(hidden, dict) else None
        photo_id = _fresh_hidden_id(entry, job.now())
        if photo_id is None:
            photo_id = hide_photo(client, token, file.path)
            job.state.setdefault("hidden", {})[file.asset_id] = {
                "id": photo_id,
                "at": job.now().isoformat(),
            }
            job.save(job.state)
        photo_ids.append(photo_id)
    return photo_ids


def _publish_photos(client: GraphClient, token: MetaToken, job: ArtJob) -> PublishResult:
    if job.state.get("sent_at"):
        found = _check_sent_feed(client, token, job)
        if found is not None:
            return found

    photo_ids = _ensure_hidden_photos(client, token, job)
    data: dict[str, str] = {"message": job.caption}
    for index, photo_id in enumerate(photo_ids):
        data[f"attached_media[{index}]"] = json.dumps({"media_fbid": photo_id})

    job.state["sent_at"] = job.now().isoformat()
    job.save(job.state)
    try:
        posted = client.post(f"{token.page_id}/feed", data=data)
    except MetaAuthError:
        raise
    except PublishError as exc:
        if not exc.retryable:
            job.state.pop("hidden", None)
            job.save(job.state)
        raise
    post_id = str(posted["id"]) if posted.get("id") else None
    url: str | None = None
    if post_id:
        try:
            info = client.get(post_id, fields="permalink_url")
            url = _absolute(info.get("permalink_url"))
        except PublishError:
            url = None
    warnings = [] if url else [PERMALINK_WARNING]
    return PublishResult(
        status=PubStatus.published,
        external_id=post_id,
        url=url,
        warnings=warnings,
    )


def _has_copyright_match(info: object) -> bool:
    if not isinstance(info, dict):
        return False
    check = info.get("copyright_check_information")
    status = check.get("status") if isinstance(check, dict) else None
    return isinstance(status, dict) and status.get("matches_found") is True


def _publish_reel(
    client: GraphClient,
    token: MetaToken,
    file: ArtFile,
    job: ArtJob,
    sleep: Callable[[float], None],
) -> PublishResult:
    def checkpoint(value: str) -> None:
        job.state["reel"] = value
        job.save(job.state)

    resume = job.state.get("reel")
    ctx = PublishContext(
        draft_id=file.asset_id,
        video=file.path,
        thumbnail=None,
        captions={},
        youtube=None,
        caption_text=job.caption,
        scheduled_at=job.now(),
        synthetic=False,
        checkpoint=checkpoint,
        resume_id=resume if isinstance(resume, str) else None,
    )
    publisher = FacebookReelsPublisher(
        lambda: (client, token),
        sleep=sleep,
        clock=lambda: job.now().timestamp(),
    )
    try:
        result = publisher.submit_with(client, token, ctx)
    except MetaAuthError:
        raise
    except PublishError as exc:
        if exc.clear_resume or str(exc) == PUBLISHED_MESSAGE:
            job.state.pop("reel", None)
            job.save(job.state)
            raise PublishError(
                "Facebook no pudo completar el reel anterior; se volverá a subir",
                retryable=True,
            ) from None
        raise

    if result.external_id:
        try:
            info = client.get(result.external_id, fields="copyright_check_information")
        except PublishError:
            info = None
        if _has_copyright_match(info):
            result.warnings.append(COPYRIGHT_WARNING)
    return result
