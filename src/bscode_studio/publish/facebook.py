"""Facebook Reels publisher (Graph API video_reels, resumable via checkpoints).

Flow: ``upload_phase=start`` -> checkpoint ``fbv:<id>`` -> rupload -> checkpoint ``fbf:<id>``
-> ``upload_phase=finish`` (this is what publishes) -> poll status.

Assumed shape of ``GET /{video_id}?fields=status,permalink_url`` (UNVERIFIED):
    {"status": {"video_status": "processing|ready|published|error|expired",
                "uploading_phase": {"status": "in_progress|complete|error"},
                "processing_phase": {"status": "not_started|in_progress|complete|error"},
                "publishing_phase": {"status": "not_started|in_progress|complete|error"}},
     "permalink_url": "/reel/<id>/"}
"ready" == done and the treatment of phase "error" statuses (done is always evaluated before
dead, so a published video with a stale phase error is never reported dead) are spike-dependent.
TODO: confirm against the real response in the Task 4 spike; all reads below are defensive.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Literal

from bscode_studio.domain.enums import Platform, PubStatus
from bscode_studio.publish.base import PublishContext, PublishError, PublishResult
from bscode_studio.publish.meta_auth import MetaToken
from bscode_studio.publish.meta_graph import GraphClient, MetaAuthError

RUPLOAD_HOST = "https://rupload.facebook.com"
FACEBOOK_HOST = "https://www.facebook.com"
VIDEO_PREFIX = "fbv:"
FINISH_PREFIX = "fbf:"
RESUME_PREFIXES = (VIDEO_PREFIX, FINISH_PREFIX)
STATUS_FIELDS = "status,permalink_url"
PUBLISHED_MESSAGE = (
    "Facebook: posible publicación ya hecha; verifica en la Página y márcala como publicada"
)
MISSING_OBJECT_SUBCODE = 33
_DONE = ("ready", "published")
_DEAD = ("error", "expired")


def _phase(status: dict, name: str) -> str | None:
    phase = status.get(name)
    value = phase.get("status") if isinstance(phase, dict) else None
    return str(value).lower() if value else None


class _State:
    """Defensive view over the (unverified) Facebook video status payload."""

    def __init__(self, info: dict) -> None:
        raw = info.get("status")
        status = raw if isinstance(raw, dict) else {}
        video = status.get("video_status")
        self.video = str(video).lower() if video else None
        self.upload = _phase(status, "uploading_phase")
        self.processing = _phase(status, "processing_phase")
        self.publishing = _phase(status, "publishing_phase")
        self.permalink = info.get("permalink_url")

    @property
    def dead(self) -> bool:
        return self.video in _DEAD or "error" in (self.upload, self.processing, self.publishing)

    @property
    def done(self) -> bool:
        """Published for sure (usable before the finish POST: "ready" is not enough)."""
        return self.video == "published" or self.publishing == "complete"

    @property
    def done_after_finish(self) -> bool:
        return self.done or self.video in _DONE

    @property
    def upload_complete(self) -> bool:
        return self.upload == "complete"

    @property
    def finish_registered(self) -> bool:
        return self.publishing not in (None, "not_started")


class FacebookReelsPublisher:
    platform = Platform.facebook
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
            return self.submit_with(client, token, ctx)
        finally:
            client.close()

    def submit_with(
        self, client: GraphClient, token: MetaToken, ctx: PublishContext
    ) -> PublishResult:
        page = token.page_id
        resume = ctx.resume_id or ""
        if resume.startswith(FINISH_PREFIX):
            video_id = resume[len(FINISH_PREFIX) :]
            state = self._fetch(client, video_id)
            if state.done:
                return self._result(video_id, state)
            self._raise_if_dead(state)
            if state.finish_registered:
                pass  # finish already reached Meta: just wait, never repeat it
            elif state.upload_complete:
                self._finish(client, page, video_id, ctx)  # crashed before the finish POST
            else:
                raise PublishError(PUBLISHED_MESSAGE, retryable=False)
        elif resume.startswith(VIDEO_PREFIX):
            video_id = resume[len(VIDEO_PREFIX) :]
            state = self._fetch(client, video_id)
            if state.done:
                return self._result(video_id, state)
            self._raise_if_dead(state)
            if not state.upload_complete:
                self._upload(client, video_id, ctx)
            self._finish(client, page, video_id, ctx)
        else:
            started = client.post(f"{page}/video_reels", data={"upload_phase": "start"})
            video_id = str(started["video_id"])
            if ctx.checkpoint is not None:
                ctx.checkpoint(f"{VIDEO_PREFIX}{video_id}")
            self._upload(client, video_id, ctx)
            self._finish(client, page, video_id, ctx)
        state = self._wait_published(client, video_id)
        return self._result(video_id, state)

    @staticmethod
    def _upload(client: GraphClient, video_id: str, ctx: PublishContext) -> None:
        client.rupload(
            f"{RUPLOAD_HOST}/video-upload/{client.version}/{video_id}",
            ctx.video,
            extra_headers={"offset": "0", "file_size": str(ctx.video.stat().st_size)},
        )

    @staticmethod
    def _finish(client: GraphClient, page: str, video_id: str, ctx: PublishContext) -> None:
        if ctx.checkpoint is not None:
            ctx.checkpoint(f"{FINISH_PREFIX}{video_id}")
        data: dict[str, object] = {
            "upload_phase": "finish",
            "video_id": video_id,
            "video_state": "PUBLISHED",
        }
        if ctx.caption_text is not None:
            data["description"] = ctx.caption_text
        # Exactly one POST: GraphClient never auto-retries.
        client.post(f"{page}/video_reels", data=data)

    @staticmethod
    def _fetch(client: GraphClient, video_id: str) -> _State:
        return _State(client.get(video_id, fields=STATUS_FIELDS))

    @staticmethod
    def _raise_if_dead(state: _State) -> None:
        if state.dead:
            raise PublishError(
                f"Facebook rechazó o expiró el vídeo ({state.video}); vuelve a aprobar",
                retryable=False,
                clear_resume=True,
            )

    def _wait_published(self, client: GraphClient, video_id: str) -> _State:
        deadline = self._clock() + self._timeout
        while True:
            state = self._fetch(client, video_id)
            if state.done_after_finish:
                return state
            self._raise_if_dead(state)
            if self._clock() + self._interval > deadline:
                raise PublishError("Facebook sigue procesando el vídeo (timeout)", retryable=True)
            self._sleep(self._interval)

    @staticmethod
    def _result(video_id: str, state: _State) -> PublishResult:
        return PublishResult(
            status=PubStatus.published, external_id=video_id, url=_absolute(state.permalink)
        )

    def check(self, external_id: str) -> PublishResult:
        if self.can_resume(external_id):
            return PublishResult(
                status=PubStatus.pending,
                external_id=external_id,
                warnings=["vídeo sin publicar"],
            )
        client, _ = self._factory()
        try:
            info = client.get(external_id, fields="permalink_url")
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
            status=PubStatus.published,
            external_id=external_id,
            url=_absolute(info.get("permalink_url")),
        )


def _absolute(permalink: object) -> str | None:
    if not permalink:
        return None
    text = str(permalink)
    return text if text.startswith("http") else f"{FACEBOOK_HOST}{text}"
