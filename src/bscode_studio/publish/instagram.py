"""Instagram Reels publisher (Graph API, resumable upload, resumable via container checkpoint)."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Literal

from bscode_studio.domain.enums import Platform, PubStatus
from bscode_studio.publish.base import PublishContext, PublishError, PublishResult
from bscode_studio.publish.meta_auth import MetaToken
from bscode_studio.publish.meta_graph import GraphClient, MetaAuthError, UploadProcessingFailed

log = logging.getLogger(__name__)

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
STALL_WARNING = (
    "Instagram: el contenedor {old} no avanzó (sin vídeo); se creó uno nuevo y el anterior "
    "se descartó sin publicar"
)
SOFT_UPLOAD_WARNING = (
    "Instagram: Meta respondió ProcessingFailedError al subir el vídeo, pero el contenedor "
    "terminó de procesarse y se publicó"
)
SOFT_UPLOAD_STALLED = (
    "Instagram: Meta respondió ProcessingFailedError al subir el vídeo y el contenedor no "
    "avanzó; se reintentará con un contenedor nuevo"
)


class StillProcessing(PublishError):
    """The container is still IN_PROGRESS when the poll window ends (retryable)."""

    def __init__(self) -> None:
        super().__init__("Instagram sigue procesando el vídeo (timeout)", retryable=True)


class InstagramReelsPublisher:
    platform = Platform.instagram
    mode: Literal["api", "manual"] = "api"
    native_schedule = False

    def __init__(
        self,
        client_factory: Callable[[], tuple[GraphClient, MetaToken]],
        poll_interval: float = 5,
        poll_timeout: float = 600,
        resume_stall_timeout: float = 120,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._factory = client_factory
        self._interval = poll_interval
        self._timeout = poll_timeout
        self._stall = resume_stall_timeout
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
        warnings: list[str] = []
        if resume.startswith(PUBLISH_PREFIX):
            # media_publish may already have reached Meta: never blindly repeat it.
            container = resume[len(PUBLISH_PREFIX) :]
            self._wait_finished(client, container)
        elif resume.startswith(CONTAINER_PREFIX):
            container = resume[len(CONTAINER_PREFIX) :]
            container = self._resume_container(client, ig, container, ctx, warnings)
        else:
            container, confirmed = self._create_and_upload(client, ig, ctx)
            self._wait_after_upload(client, container, confirmed, warnings)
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
                warnings=[*warnings, "Instagram: publicado, pero no se pudo obtener el enlace"],
            )
        return PublishResult(
            status=PubStatus.published,
            external_id=media_id,
            url=info.get("permalink"),
            warnings=warnings,
        )

    def _create_and_upload(
        self, client: GraphClient, ig: str, ctx: PublishContext
    ) -> tuple[str, bool]:
        """Create a container and upload; returns ``(container, upload_confirmed)``."""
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
        return container, self._upload(client, container, ctx)

    @staticmethod
    def _upload(client: GraphClient, container: str, ctx: PublishContext) -> bool:
        """Send the video; False when Meta answered the intermittent ProcessingFailedError.

        That answer does not mean the bytes were lost (seen live: the container still
        reached FINISHED), so the caller checks the container instead of failing.
        """
        try:
            client.rupload(
                f"{RUPLOAD_HOST}/ig-api-upload/{client.version}/{container}",
                ctx.video,
                extra_headers={"offset": "0", "file_size": str(ctx.video.stat().st_size)},
            )
        except UploadProcessingFailed:
            log.warning("Instagram rupload ProcessingFailedError for container %s", container)
            return False
        return True

    def _wait_after_upload(
        self, client: GraphClient, container: str, confirmed: bool, warnings: list[str]
    ) -> None:
        """Wait for an uploaded container; an unconfirmed upload only gets the stall window."""
        if confirmed:
            self._wait_finished(client, container)
            return
        try:
            self._wait_finished(client, container, timeout=self._stall)
        except StillProcessing:
            # Keep the igc: checkpoint: the next attempt sees it stalled and recreates it.
            raise PublishError(SOFT_UPLOAD_STALLED, retryable=True) from None
        warnings.append(SOFT_UPLOAD_WARNING)

    def _resume_container(
        self,
        client: GraphClient,
        ig: str,
        container: str,
        ctx: PublishContext,
        warnings: list[str],
    ) -> str:
        """Resume an ``igc:`` container; returns the container id to publish.

        ``igc:`` means media_publish was never sent for this container, so abandoning it
        cannot duplicate a post. A container whose bytes never arrived stays IN_PROGRESS
        forever: if it does not finish within the stall window, create a fresh one.
        """
        info = client.get(container, fields="status_code,status")
        code = info.get("status_code")
        if code == "IN_PROGRESS":
            try:
                self._wait_finished(client, container, first=info, timeout=self._stall)
                return container
            except StillProcessing:
                log.warning("Instagram container %s stalled IN_PROGRESS; recreating", container)
                warnings.append(STALL_WARNING.format(old=container))
                fresh, confirmed = self._create_and_upload(client, ig, ctx)
                self._wait_after_upload(client, fresh, confirmed, warnings)
                return fresh
        if code in ("FINISHED", "PUBLISHED", "EXPIRED"):
            self._wait_finished(client, container, first=info)
            return container
        # ERROR or no/unknown status: the upload most likely never completed.
        confirmed = self._upload(client, container, ctx)
        self._wait_after_upload(client, container, confirmed, warnings)
        return container

    def _wait_finished(
        self,
        client: GraphClient,
        container: str,
        first: dict | None = None,
        timeout: float | None = None,
    ) -> None:
        deadline = self._clock() + (self._timeout if timeout is None else timeout)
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
                raise StillProcessing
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
