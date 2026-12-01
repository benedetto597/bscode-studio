"""Instagram Reels publisher (Graph API, resumable upload, resumable via container checkpoint)."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Literal

from bscode_studio.domain.enums import Platform, PubStatus
from bscode_studio.publish.base import PublishContext, PublishError, PublishResult
from bscode_studio.publish.meta_auth import MetaToken
from bscode_studio.publish.meta_graph import GraphClient

RUPLOAD_HOST = "https://rupload.facebook.com"
THUMB_OFFSET_MS = 1000
CONTAINER_PREFIX = "igc:"
FAILED_STATES = {"ERROR", "EXPIRED"}
_NOT_FOUND = ("código 100", "HTTP 404")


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
        return external_id.startswith(CONTAINER_PREFIX)

    def submit(self, ctx: PublishContext) -> PublishResult:
        client, token = self._factory()
        ig = token.ig_user_id
        if not ig:
            raise PublishError("No hay cuenta de Instagram conectada", retryable=False)
        if ctx.resume_id and ctx.resume_id.startswith(CONTAINER_PREFIX):
            container = ctx.resume_id[len(CONTAINER_PREFIX) :]
        else:
            container = self._create_and_upload(client, ig, ctx)
        self._wait_finished(client, container)
        media = client.post(f"{ig}/media_publish", data={"creation_id": container})
        media_id = str(media["id"])
        info = client.get(media_id, fields="permalink")
        return PublishResult(
            status=PubStatus.published, external_id=media_id, url=info.get("permalink")
        )

    def _create_and_upload(self, client: GraphClient, ig: str, ctx: PublishContext) -> str:
        created = client.post(
            f"{ig}/media",
            data={
                "media_type": "REELS",
                "upload_type": "resumable",
                "caption": ctx.caption_text,
                "share_to_feed": "true",
                "thumb_offset": THUMB_OFFSET_MS,
            },
        )
        container = str(created["id"])
        if ctx.checkpoint is not None:
            ctx.checkpoint(f"{CONTAINER_PREFIX}{container}")
        client.rupload(
            f"{RUPLOAD_HOST}/ig-api-upload/{client.version}/{container}",
            ctx.video,
            extra_headers={"offset": "0", "file_size": str(ctx.video.stat().st_size)},
        )
        return container

    def _wait_finished(self, client: GraphClient, container: str) -> None:
        deadline = self._clock() + self._timeout
        while True:
            info = client.get(container, fields="status_code,status")
            code = info.get("status_code")
            if code == "FINISHED":
                return
            if code in FAILED_STATES:
                detail = info.get("status") or code
                raise PublishError(
                    f"Instagram rechazó el vídeo ({code}): {detail}", retryable=False
                )
            if self._clock() + self._interval > deadline:
                raise PublishError("Instagram sigue procesando el vídeo (timeout)", retryable=True)
            self._sleep(self._interval)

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
        except PublishError as exc:
            if not exc.retryable and any(m in str(exc) for m in _NOT_FOUND):
                return PublishResult(status=PubStatus.failed, external_id=external_id)
            raise
        return PublishResult(
            status=PubStatus.published, external_id=external_id, url=info.get("permalink")
        )
