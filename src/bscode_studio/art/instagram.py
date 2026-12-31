"""Art publisher for Instagram (photos, carousels, and reels) with idempotent recovery."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import datetime, timedelta

from bscode_studio.art.meta import (
    ArtFile,
    ArtJob,
    hide_photo,
    parse_timestamp,
    photo_link,
    same_post,
)
from bscode_studio.domain.enums import PubStatus
from bscode_studio.publish.base import PublishError, PublishResult
from bscode_studio.publish.instagram import MISSING_OBJECT_SUBCODE, RUPLOAD_HOST
from bscode_studio.publish.meta_auth import MetaToken
from bscode_studio.publish.meta_graph import GraphClient, MetaAuthError, UploadProcessingFailed

log = logging.getLogger(__name__)

POLL_INTERVAL = 5
POLL_TIMEOUT = 300
RETRY_PUBLISH_AFTER = timedelta(seconds=120)
COPYRIGHT_WARNING = "Instagram detectó música con derechos en este reel"
PERMALINK_WARNING = "Instagram: publicado, pero no se pudo obtener el enlace"
UNLISTED_WARNING = "Instagram: publicado, pero no apareció en la lista reciente"


def publish_instagram(
    client: GraphClient,
    token: MetaToken,
    job: ArtJob,
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> PublishResult:
    """Publish one art job (photo, reel, or carousel) to Instagram without duplicating."""
    ig = token.ig_user_id
    if not ig:
        raise PublishError("No hay cuenta de Instagram conectada", retryable=False)
    if not job.files:
        raise PublishError("No hay archivos para publicar en Instagram", retryable=False)

    if job.state.get("sent_at"):
        return _recover_sent(client, ig, job)

    container, already_published = _ensure_container(client, token, ig, job, sleep)
    if already_published:
        return _find_published(client, ig, container, job, job.now())
    return _publish_container(client, ig, container, job)


def _is_reel(job: ArtJob) -> bool:
    return len(job.files) == 1 and job.files[0].kind == "video"


def _reset_state(job: ArtJob) -> None:
    job.state.clear()
    job.save(job.state)


def _drop_container(job: ArtJob) -> None:
    job.state.pop("container", None)
    job.state.pop("sent_at", None)
    job.save(job.state)


def _drop_child(job: ArtJob, asset_id: str) -> None:
    children = job.state.get("children")
    if isinstance(children, dict):
        children.pop(asset_id, None)
    job.save(job.state)


def _is_missing_object(exc: PublishError) -> bool:
    return exc.http_status == 404 or (exc.code == 100 and exc.subcode == MISSING_OBJECT_SUBCODE)


def _reason_error(code: str, detail: str | None) -> PublishError:
    reason = detail if detail and detail != code else None
    suffix = f" ({reason})" if reason else ""
    if code == "EXPIRED":
        msg = f"Instagram: el contenedor expiró{suffix}; se volverá a intentar"
    elif code == "MISSING":
        msg = "Instagram: el contenedor ya no existe; se volverá a intentar"
    elif code == "TIMEOUT":
        msg = "Instagram tardó demasiado en procesar el contenido; se volverá a intentar"
    else:
        msg = f"Instagram rechazó el contenido{suffix}; se volverá a intentar"
    return PublishError(msg, retryable=True)


def _wait_container(
    client: GraphClient,
    container: str,
    job: ArtJob,
    sleep: Callable[[float], None],
) -> tuple[str, str | None]:
    deadline = job.now() + timedelta(seconds=POLL_TIMEOUT)
    while True:
        try:
            info = client.get(container, fields="status_code,status")
        except MetaAuthError:
            raise
        except PublishError as exc:
            if _is_missing_object(exc):
                return "MISSING", None
            raise
        code = str(info.get("status_code") or "")
        detail = str(info["status"]) if info.get("status") else None
        if code in ("FINISHED", "PUBLISHED", "ERROR", "EXPIRED"):
            return code, detail
        if job.now() + timedelta(seconds=POLL_INTERVAL) > deadline:
            return "TIMEOUT", detail
        sleep(POLL_INTERVAL)


def _upload_video(client: GraphClient, container: str, file: ArtFile) -> None:
    try:
        client.rupload(f"{RUPLOAD_HOST}/ig-api-upload/{client.version}/{container}", file.path)
    except UploadProcessingFailed:
        # Meta often reports this even when the bytes landed; container status decides.
        log.warning("Instagram rupload ProcessingFailedError for container %s", container)


def _create_media_container(
    client: GraphClient,
    token: MetaToken,
    ig: str,
    file: ArtFile,
    *,
    caption: str | None,
    carousel_item: bool,
    cover_second: float,
) -> str:
    if file.kind == "photo":
        photo_id = hide_photo(client, token, file.path)
        data: dict[str, object] = {"image_url": photo_link(client, photo_id)}
        if file.alt_text:
            data["alt_text"] = file.alt_text
        if carousel_item:
            data["is_carousel_item"] = "true"
        elif caption is not None:
            data["caption"] = caption
        return str(client.post(f"{ig}/media", data=data)["id"])

    if carousel_item:
        data = {
            "media_type": "VIDEO",
            "upload_type": "resumable",
            "is_carousel_item": "true",
        }
    else:
        data = {
            "media_type": "REELS",
            "upload_type": "resumable",
            "share_to_feed": "true",
            "thumb_offset": round(cover_second * 1000),
        }
        if caption is not None:
            data["caption"] = caption
    container = str(client.post(f"{ig}/media", data=data)["id"])
    _upload_video(client, container, file)
    return container


def _ensure_child(
    client: GraphClient,
    token: MetaToken,
    ig: str,
    file: ArtFile,
    job: ArtJob,
    sleep: Callable[[float], None],
) -> str:
    children = job.state.get("children")
    container = children.get(file.asset_id) if isinstance(children, dict) else None
    if not isinstance(container, str) or not container:
        container = _create_media_container(
            client,
            token,
            ig,
            file,
            caption=None,
            carousel_item=True,
            cover_second=0.0,
        )
        job.state.setdefault("children", {})[file.asset_id] = container
        job.save(job.state)

    code, detail = _wait_container(client, container, job, sleep)
    if code == "FINISHED":
        return container
    if code == "EXPIRED":
        _reset_state(job)
    else:
        _drop_child(job, file.asset_id)
    raise _reason_error(code, detail)


def _ensure_container(
    client: GraphClient,
    token: MetaToken,
    ig: str,
    job: ArtJob,
    sleep: Callable[[float], None],
) -> tuple[str, bool]:
    container = job.state.get("container")
    if not isinstance(container, str) or not container:
        if len(job.files) == 1:
            container = _create_media_container(
                client,
                token,
                ig,
                job.files[0],
                caption=job.caption,
                carousel_item=False,
                cover_second=job.cover_second,
            )
        else:
            child_ids = [_ensure_child(client, token, ig, file, job, sleep) for file in job.files]
            created = client.post(
                f"{ig}/media",
                data={
                    "media_type": "CAROUSEL",
                    "children": ",".join(child_ids),
                    "caption": job.caption,
                },
            )
            container = str(created["id"])
        job.state["container"] = container
        job.save(job.state)

    code, detail = _wait_container(client, container, job, sleep)
    if code == "FINISHED":
        return container, False
    if code == "PUBLISHED":
        return container, True
    if code == "EXPIRED":
        _reset_state(job)
    else:
        _drop_container(job)
    raise _reason_error(code, detail)


def _copyright_warnings(
    client: GraphClient, container: str, job: ArtJob, *, after_publish: bool = False
) -> list[str]:
    if not _is_reel(job):
        return []
    try:
        info = client.get(container, fields="copyright_check_status")
    except MetaAuthError:
        if not after_publish:
            raise
        return []
    except PublishError:
        return []
    check = info.get("copyright_check_status")
    if isinstance(check, dict) and check.get("matches_found") is True:
        return [COPYRIGHT_WARNING]
    return []


def _publish_container(client: GraphClient, ig: str, container: str, job: ArtJob) -> PublishResult:
    warnings = _copyright_warnings(client, container, job)
    job.state["sent_at"] = job.now().isoformat()
    job.save(job.state)
    media = client.post(f"{ig}/media_publish", data={"creation_id": container})
    media_id = str(media["id"]) if media.get("id") else None
    url: str | None = None
    if media_id:
        try:
            info = client.get(media_id, fields="permalink")
            url = str(info["permalink"]) if info.get("permalink") else None
        except PublishError:
            url = None
    if not url:
        warnings.append(PERMALINK_WARNING)
    return PublishResult(
        status=PubStatus.published,
        external_id=media_id,
        url=url,
        warnings=warnings,
    )


def _lookup_media(client: GraphClient, ig: str, caption: str, sent_at: datetime) -> dict | None:
    listing = client.get(f"{ig}/media", fields="id,caption,timestamp,permalink")
    items = listing.get("data") if isinstance(listing, dict) else None
    return same_post(
        items if isinstance(items, list) else [],
        "caption",
        "timestamp",
        caption,
        sent_at,
    )


def _result_from_media(match: dict, warnings: list[str]) -> PublishResult:
    url = str(match["permalink"]) if match.get("permalink") else None
    if not url:
        warnings.append(PERMALINK_WARNING)
    return PublishResult(
        status=PubStatus.published,
        external_id=str(match["id"]) if match.get("id") else None,
        url=url,
        warnings=warnings,
    )


def _recover_uncertain(
    client: GraphClient,
    ig: str,
    container: str,
    job: ArtJob,
    sent_at: datetime,
    code: str,
    detail: str | None,
) -> PublishResult:
    try:
        match = _lookup_media(client, ig, job.caption, sent_at)
    except MetaAuthError:
        raise
    except PublishError as exc:
        if exc.retryable:
            raise
        raise PublishError(str(exc), retryable=True) from exc
    if match is not None:
        warnings = (
            []
            if code == "MISSING"
            else _copyright_warnings(client, container, job, after_publish=True)
        )
        return _result_from_media(match, warnings)
    _reset_state(job)
    raise _reason_error(code, detail)


def _recover_sent(client: GraphClient, ig: str, job: ArtJob) -> PublishResult:
    container = job.state.get("container")
    sent_at = parse_timestamp(job.state.get("sent_at"))
    if not isinstance(container, str) or not container or sent_at is None:
        _reset_state(job)
        raise PublishError("Instagram: estado incompleto; se volverá a intentar", retryable=True)

    try:
        info = client.get(container, fields="status_code,status")
    except MetaAuthError:
        raise
    except PublishError as exc:
        if _is_missing_object(exc):
            return _recover_uncertain(client, ig, container, job, sent_at, "MISSING", None)
        raise

    code = str(info.get("status_code") or "")
    detail = str(info["status"]) if info.get("status") else None

    if code == "PUBLISHED":
        return _find_published(client, ig, container, job, sent_at)
    if code == "FINISHED":
        if job.now() - sent_at < RETRY_PUBLISH_AFTER:
            raise PublishError(
                "Instagram aún puede estar procesando la publicación; se reintentará",
                retryable=True,
            )
        return _publish_container(client, ig, container, job)
    if code in ("EXPIRED", "ERROR"):
        return _recover_uncertain(client, ig, container, job, sent_at, code, detail)
    raise PublishError("Instagram sigue procesando la publicación; se reintentará", retryable=True)


def _find_published(
    client: GraphClient, ig: str, container: str, job: ArtJob, sent_at: datetime
) -> PublishResult:
    warnings = _copyright_warnings(client, container, job, after_publish=True)
    try:
        match = _lookup_media(client, ig, job.caption, sent_at)
    except PublishError:
        match = None
    if match is None:
        return PublishResult(
            status=PubStatus.published,
            external_id=None,
            url=None,
            warnings=[*warnings, UNLISTED_WARNING],
        )
    return _result_from_media(match, warnings)
