"""Instagram Reels publisher (Graph API, resumable upload, resumable via container checkpoint)."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Literal

from bscode_studio.domain.enums import Platform, PubStatus
from bscode_studio.publish.base import PublishContext, PublishError, PublishResult
from bscode_studio.publish.meta_auth import MetaToken
from bscode_studio.publish.meta_graph import GraphClient, MetaAuthError

RUPLOAD_HOST = "https://rupload.facebook.com"
THUMB_OFFSET_MS = 1000
CONTAINER_PREFIX = "igc:"
PUBLISH_PREFIX = "igp:"
RESUME_PREFIXES = (CONTAINER_PREFIX, PUBLISH_PREFIX)
PUBLISHED_MESSAGE = (
    "Instagram: posible publicación ya hecha; verifica en la app y márcala como publicada"
)
EXPIRED_MESSAGE = "Instagram: el contenedor expiró; vuelve a aprobar la publicación"
MISSING_OBJECT_SUBCODE = 33


class InstagramReelsPublisher:
    platform = Platform.instagram
    mode: Literal["api", "manual"] = "api"
    native_schedule = False

    def __init__(
        self,
        client_factory: Callable[[], tuple[GraphClient, MetaToken]],
        poll_interval: float = 5,
        poll_timeout: float = 600,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._factory = client_factory
        self._interval = poll_interval
        self._timeout = poll_timeout
        self._sleep = sleep
        self._clock = clock

    def can_resume(self, external_id: str) -> bool:
        return external_id.startswith(RESUME_PREFIXES)

    def submit(self, ctx: PublishContext) -> PublishResult:
        client, token = self._factory()
        try:
            return self._submit(client, token, ctx)
        finally:
            client.close()

    def _submit(self, client: GraphClient, token: MetaToken, ctx: PublishContext) -> PublishResult:
        ig = token.ig_user_id
        if not ig:
            raise PublishError("No hay cuenta de Instagram conectada", retryable=False)
        resume = ctx.resume_id or ""
        if resume.startswith(PUBLISH_PREFIX):
            # media_publish may already have reached Meta: never blindly repeat it.
            container = resume[len(PUBLISH_PREFIX) :]
            self._wait_finished(client, container)
        elif resume.startswith(CONTAINER_PREFIX):
            container = resume[len(CONTAINER_PREFIX) :]
            self._resume_container(client, container, ctx)
        else:
            container = self._create_and_upload(client, ig, ctx)
            self._wait_finished(client, container)
        if ctx.checkpoint is not None:
            ctx.checkpoint(f"{PUBLISH_PREFIX}{container}")
        # Exactly one POST: GraphClient never auto-retries.
        media = client.post(f"{ig}/media_publish", data={"creation_id": container})
        media_id = str(media["id"])
        try:
            info = client.get(media_id, fields="permalink")
        except PublishError:
            # The Reel is live: a failed permalink lookup must never make this retryable.
            return PublishResult(
                status=PubStatus.published,
                external_id=media_id,
                url=None,
                warnings=["Instagram: publicado, pero no se pudo obtener el enlace"],
            )
        return PublishResult(
            status=PubStatus.published, external_id=media_id, url=info.get("permalink")
        )

    def _create_and_upload(self, client: GraphClient, ig: str, ctx: PublishContext) -> str:
        data: dict[str, object] = {
            "media_type": "REELS",
            "upload_type": "resumable",
            "share_to_feed": "true",
            "thumb_offset": THUMB_OFFSET_MS,
        }
        if ctx.caption_text is not None:
            data["caption"] = ctx.caption_text
        created = client.post(f"{ig}/media", data=data)
        container = str(created["id"])
        if ctx.checkpoint is not None:
            ctx.checkpoint(f"{CONTAINER_PREFIX}{container}")
        self._upload(client, container, ctx)
        return container

    @staticmethod
    def _upload(client: GraphClient, container: str, ctx: PublishContext) -> None:
        client.rupload(
            f"{RUPLOAD_HOST}/ig-api-upload/{client.version}/{container}",
            ctx.video,
            extra_headers={"offset": "0", "file_size": str(ctx.video.stat().st_size)},
        )

    def _resume_container(self, client: GraphClient, container: str, ctx: PublishContext) -> None:
        info = client.get(container, fields="status_code,status")
        code = info.get("status_code")
        if code in ("FINISHED", "IN_PROGRESS", "PUBLISHED", "EXPIRED"):
            self._wait_finished(client, container, first=info)
            return
        # ERROR or no/unknown status: the upload most likely never completed.
        self._upload(client, container, ctx)
        self._wait_finished(client, container)

    def _wait_finished(
        self, client: GraphClient, container: str, first: dict | None = None
    ) -> None:
        deadline = self._clock() + self._timeout
        info = first
        while True:
            if info is None:
                info = client.get(container, fields="status_code,status")
            code = info.get("status_code")
            if code == "FINISHED":
                return
            if code == "PUBLISHED":
                raise PublishError(PUBLISHED_MESSAGE, retryable=False)
            if code == "EXPIRED":
                raise PublishError(EXPIRED_MESSAGE, retryable=False, clear_resume=True)
            if code == "ERROR":
                detail = info.get("status") or code
                raise PublishError(
                    f"Instagram rechazó el vídeo ({code}): {detail}",
                    retryable=False,
                    clear_resume=True,
                )
            if self._clock() + self._interval > deadline:
                raise PublishError("Instagram sigue procesando el vídeo (timeout)", retryable=True)
            self._sleep(self._interval)
            info = None

    def check(self, external_id: str) -> PublishResult:
        if self.can_resume(external_id):
            return PublishResult(
                status=PubStatus.pending,
                external_id=external_id,
                warnings=["contenedor sin publicar"],
            )
        client, _ = self._factory()
        try:
            info = client.get(external_id, fields="permalink")
        except MetaAuthError:
            raise
        except PublishError as exc:
            if exc.http_status == 404 or (
                exc.code == 100 and exc.subcode == MISSING_OBJECT_SUBCODE
            ):
                return PublishResult(status=PubStatus.failed, external_id=external_id)
            if exc.retryable:
                raise
            raise PublishError(str(exc), retryable=True) from exc
        finally:
            client.close()
        return PublishResult(
            status=PubStatus.published, external_id=external_id, url=info.get("permalink")
        )
