"""TikTok Content Posting API v2 publisher: inbox upload or Direct Post.

Inbox (default, works for unaudited apps): ``POST /v2/post/publish/inbox/video/init/``.
Direct Post (``TIKTOK_DIRECT_POST=true``, scope ``video.publish``):
``POST /v2/post/publish/video/init/`` with the ``post_info`` the creator chose in the panel
(privacy from ``creator_info/query``, interactions, commercial disclosure). Unaudited apps can
only direct-post as ``SELF_ONLY``.
Both: checkpoint ``ttp:<publish_id>`` -> chunked ``PUT <upload_url>`` -> poll
``POST /v2/post/publish/status/fetch/``. Once ``publish_id`` is checkpointed, resuming only
polls status and never re-inits.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import httpx

from bscode_studio.domain.enums import Platform, PubStatus
from bscode_studio.publish.base import PublishContext, PublishError, PublishResult
from bscode_studio.publish.tiktok_auth import TikTokToken
from bscode_studio.publish.token_store import token_id
from bscode_studio.publish.youtube_auth import AuthMissing

API_HOST = "https://open.tiktokapis.com"
INIT_URL = f"{API_HOST}/v2/post/publish/inbox/video/init/"
DIRECT_INIT_URL = f"{API_HOST}/v2/post/publish/video/init/"
CREATOR_INFO_URL = f"{API_HOST}/v2/post/publish/creator_info/query/"
TITLE_LIMIT = 2200
PRIVACY_LABELS = {
    "PUBLIC_TO_EVERYONE": "Todos",
    "MUTUAL_FOLLOW_FRIENDS": "Amigos (seguidores mutuos)",
    "FOLLOWER_OF_CREATOR": "Seguidores",
    "SELF_ONLY": "Solo yo",
}
STATUS_URL = f"{API_HOST}/v2/post/publish/status/fetch/"
PUBLISH_PREFIX = "ttp:"

MB = 1024 * 1024
MIN_CHUNK_SIZE = 5 * MB
MAX_CHUNK_SIZE = 64 * MB
MAX_FINAL_CHUNK_SIZE = 128 * MB

DEFAULT_TIMEOUT = 60.0
INBOX_WARNING = "En tu bandeja de TikTok: ábrelo y publícalo"
AUTH_MESSAGE = "Reconecta TikTok en el panel (token inválido o caducado)"

_PROCESSING_STATUSES = frozenset(
    {"PROCESSING_UPLOAD", "PROCESSING_DOWNLOAD", "PUBLISH_IN_PROGRESS"}
)
_RETRYABLE_ERROR_CODES = frozenset({"rate_limit_exceeded", "internal_error"})
_ERROR_MESSAGES: dict[str, str] = {
    "access_token_invalid": AUTH_MESSAGE,
    "scope_not_authorized": (
        "TikTok rechazó los permisos (falta scope video.upload); reconecta TikTok en el panel"
    ),
    "spam_risk_too_many_pending_share": (
        "TikTok limitó envíos pendientes en tu bandeja; publica o descarta borradores antes de "
        "reintentar"
    ),
    "spam_risk_user_banned_from_posting": (
        "TikTok bloqueó temporalmente las publicaciones de esta cuenta"
    ),
    "spam_risk_too_many_posts": "TikTok alcanzó el límite diario de publicaciones",
    "url_ownership_unverified": "TikTok requiere verificar el dominio de la URL",
    "unaudited_client_can_only_post_to_private_accounts": (
        "App de TikTok sin auditar: solo puede enviar a borradores o cuentas privadas"
    ),
    "invalid_param": "TikTok rechazó los parámetros del vídeo",
    "rate_limit_exceeded": "TikTok limitó temporalmente las peticiones (rate limit)",
    "internal_error": "Error interno de TikTok; se reintentará",
}


@dataclass(frozen=True)
class CreatorInfo:
    """``creator_info/query``: who will post and what TikTok allows right now."""

    username: str
    nickname: str
    avatar_url: str
    privacy_options: list[str] = field(default_factory=list)
    comment_disabled: bool = False
    duet_disabled: bool = False
    stitch_disabled: bool = False
    max_duration_sec: int | None = None

    @classmethod
    def from_api(cls, data: dict) -> CreatorInfo:
        options = data.get("privacy_level_options") or []
        max_sec = data.get("max_video_post_duration_sec")
        return cls(
            username=str(data.get("creator_username") or ""),
            nickname=str(data.get("creator_nickname") or ""),
            avatar_url=str(data.get("creator_avatar_url") or ""),
            privacy_options=[str(o) for o in options if isinstance(o, str)],
            comment_disabled=bool(data.get("comment_disabled")),
            duet_disabled=bool(data.get("duet_disabled")),
            stitch_disabled=bool(data.get("stitch_disabled")),
            max_duration_sec=int(max_sec) if isinstance(max_sec, int | float) else None,
        )


@dataclass(frozen=True)
class PostSettings:
    """What the creator picked in the panel. Nothing is preselected (TikTok UX guidelines)."""

    privacy_level: str
    allow_comment: bool = False
    allow_duet: bool = False
    allow_stitch: bool = False
    brand_organic: bool = False  # "Tu marca": promotes the creator's own business
    brand_content: bool = False  # "Contenido de marca": paid partnership

    def validate(self, info: CreatorInfo) -> list[str]:
        errors: list[str] = []
        if not self.privacy_level:
            errors.append("Elige quién puede ver el video.")
        elif self.privacy_level not in info.privacy_options:
            errors.append("Esa privacidad no está disponible para tu cuenta de TikTok.")
        if self.brand_content and self.privacy_level == "SELF_ONLY":
            errors.append("El contenido de marca no puede ser privado («Solo yo»).")
        return errors

    def to_dict(self) -> dict:
        return {
            "privacy_level": self.privacy_level,
            "allow_comment": self.allow_comment,
            "allow_duet": self.allow_duet,
            "allow_stitch": self.allow_stitch,
            "brand_organic": self.brand_organic,
            "brand_content": self.brand_content,
        }

    @classmethod
    def from_dict(cls, raw: dict) -> PostSettings:
        return cls(
            privacy_level=str(raw.get("privacy_level") or ""),
            allow_comment=bool(raw.get("allow_comment")),
            allow_duet=bool(raw.get("allow_duet")),
            allow_stitch=bool(raw.get("allow_stitch")),
            brand_organic=bool(raw.get("brand_organic")),
            brand_content=bool(raw.get("brand_content")),
        )

    def post_info(self, title: str) -> dict:
        return {
            "title": title[:TITLE_LIMIT],
            "privacy_level": self.privacy_level,
            "disable_comment": not self.allow_comment,
            "disable_duet": not self.allow_duet,
            "disable_stitch": not self.allow_stitch,
            "brand_organic_toggle": self.brand_organic,
            "brand_content_toggle": self.brand_content,
        }


class TikTokAuthError(PublishError):
    """Token invalid or revoked after refresh attempt; a human must reconnect TikTok.

    ``rejected`` is the ``token_id`` of the refused token (see ``MetaAuthError``).
    """

    def __init__(
        self,
        message: str = AUTH_MESSAGE,
        http_status: int | None = None,
        rejected: str | None = None,
    ) -> None:
        super().__init__(message, retryable=False, http_status=http_status)
        self.rejected = rejected


class _AccessTokenInvalid(Exception):
    """Internal signal to attempt a single token refresh before failing."""

    def __init__(self, http_status: int | None = None) -> None:
        super().__init__("access_token_invalid")
        self.http_status = http_status


def plan_chunks(
    video_size: int, *, max_chunk_size: int = MAX_CHUNK_SIZE
) -> tuple[int, list[tuple[int, int]]]:
    """Compute ``(chunk_size, [(start, end), ...])`` per TikTok Content Posting API v2 rules.

    - Files ``< 5 MB`` (and up to ``max_chunk_size`` = 64 MB) upload as 1 chunk with
      ``chunk_size == video_size``.
    - Files ``> 64 MB`` split into chunks of ``5 MB..64 MB`` where ``total_chunk_count =
      floor(video_size / chunk_size)`` and the final chunk absorbs the remainder (up to 128 MB).
    """
    if video_size <= 0:
        raise PublishError("El archivo de vídeo está vacío", retryable=False)
    if video_size <= max_chunk_size:
        return video_size, [(0, video_size - 1)]
    if video_size < 2 * max_chunk_size:
        chunk_size = video_size // 2
    else:
        chunk_size = max_chunk_size
    total_chunks = video_size // chunk_size
    ranges: list[tuple[int, int]] = []
    for index in range(total_chunks):
        start = index * chunk_size
        end = video_size - 1 if index == total_chunks - 1 else start + chunk_size - 1
        ranges.append((start, end))
    return chunk_size, ranges


def _read_slice(file: Path, start: int, length: int) -> bytes:
    with file.open("rb") as fh:
        fh.seek(start)
        return fh.read(length)


class TikTokInboxPublisher:
    platform = Platform.tiktok
    mode: Literal["api", "manual"] = "api"
    native_schedule = False

    def __init__(
        self,
        token_provider: Callable[[bool, str | None], TikTokToken],
        *,
        http: httpx.Client | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        poll_interval: float = 5,
        poll_timeout: float = 600,
        max_chunk_size: int = MAX_CHUNK_SIZE,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        direct: bool = False,
    ) -> None:
        self.direct = direct
        self._token_provider = token_provider
        self._http = http
        self._timeout = timeout
        self._interval = poll_interval
        self._poll_timeout = poll_timeout
        self._max_chunk_size = max_chunk_size
        self._sleep = sleep
        self._clock = clock

    def can_resume(self, external_id: str) -> bool:
        return external_id.startswith(PUBLISH_PREFIX)

    def submit(self, ctx: PublishContext) -> PublishResult:
        http = self._http or httpx.Client(timeout=self._timeout)
        try:
            return self._submit(http, ctx)
        finally:
            if self._http is None:
                http.close()

    def check(self, external_id: str) -> PublishResult:
        raw_id = (
            external_id[len(PUBLISH_PREFIX) :]
            if external_id.startswith(PUBLISH_PREFIX)
            else external_id
        )
        http = self._http or httpx.Client(timeout=self._timeout)
        try:
            return self._fetch_status(http, raw_id)
        finally:
            if self._http is None:
                http.close()

    def creator_info(self) -> CreatorInfo:
        http = self._http or httpx.Client(timeout=self._timeout)
        try:
            return CreatorInfo.from_api(self._api_post(http, CREATOR_INFO_URL, {}))
        finally:
            if self._http is None:
                http.close()

    def _submit(self, http: httpx.Client, ctx: PublishContext) -> PublishResult:
        resume = ctx.resume_id or ""
        if resume.startswith(PUBLISH_PREFIX):
            publish_id = resume[len(PUBLISH_PREFIX) :]
            return self._wait_status(http, publish_id)

        video_size = ctx.video.stat().st_size
        chunk_size, ranges = plan_chunks(video_size, max_chunk_size=self._max_chunk_size)
        payload: dict = {
            "source_info": {
                "source": "FILE_UPLOAD",
                "video_size": video_size,
                "chunk_size": chunk_size,
                "total_chunk_count": len(ranges),
            }
        }
        url = INIT_URL
        if self.direct:
            if not ctx.tiktok:
                raise PublishError(
                    "Faltan los ajustes de TikTok (privacidad); apruébalo de nuevo en el panel",
                    retryable=False,
                )
            post = PostSettings.from_dict(ctx.tiktok)
            payload["post_info"] = post.post_info(ctx.caption_text or "")
            url = DIRECT_INIT_URL
        data = self._api_post(http, url, payload)
        publish_id = str(data.get("publish_id") or "")
        upload_url = str(data.get("upload_url") or "")
        if not publish_id or not upload_url:
            raise PublishError(
                "TikTok no devolvió publish_id o upload_url al iniciar la subida",
                retryable=False,
            )
        if ctx.checkpoint is not None:
            ctx.checkpoint(f"{PUBLISH_PREFIX}{publish_id}")
        self._upload_chunks(http, upload_url, ctx.video, video_size, ranges)
        return self._wait_status(http, publish_id)

    def _get_token(self, *, force_refresh: bool, stale_access_token: str | None) -> TikTokToken:
        try:
            return self._token_provider(force_refresh, stale_access_token)
        except AuthMissing as exc:
            raise TikTokAuthError(str(exc), rejected=exc.rejected) from exc

    def _api_post(self, http: httpx.Client, url: str, payload: dict) -> dict:
        token = self._get_token(force_refresh=False, stale_access_token=None)
        try:
            return self._post_once(http, url, payload, token.access_token)
        except _AccessTokenInvalid:
            refreshed = self._get_token(force_refresh=True, stale_access_token=token.access_token)
            try:
                return self._post_once(http, url, payload, refreshed.access_token)
            except _AccessTokenInvalid as exc:
                raise TikTokAuthError(
                    AUTH_MESSAGE,
                    http_status=exc.http_status,
                    rejected=token_id(refreshed.access_token),
                ) from None

    def _post_once(self, http: httpx.Client, url: str, payload: dict, access_token: str) -> dict:
        headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
        }
        try:
            resp = http.post(url, json=payload, headers=headers, timeout=self._timeout)
        except httpx.TransportError as exc:
            raise PublishError(
                f"Error de red hablando con TikTok ({type(exc).__name__})", retryable=True
            ) from None
        return self._parse_api_response(resp, access_token)

    @staticmethod
    def _parse_api_response(resp: httpx.Response, access_token: str) -> dict:
        try:
            body = resp.json()
        except ValueError:
            body = None
        error = body.get("error") if isinstance(body, dict) else None
        err_code = str(error.get("code") or "") if isinstance(error, dict) else ""
        if resp.status_code == 401 or err_code == "access_token_invalid":
            raise _AccessTokenInvalid(http_status=resp.status_code)
        if err_code and err_code != "ok":
            retryable = (
                err_code in _RETRYABLE_ERROR_CODES
                or resp.status_code == 429
                or resp.status_code >= 500
            )
            mapped = _ERROR_MESSAGES.get(err_code)
            if mapped:
                message = mapped
            else:
                raw_msg = str(error.get("message") or "error desconocido").replace(
                    access_token, "***"
                )
                message = f"TikTok ({err_code}): {raw_msg[:300]}"
            raise PublishError(message, retryable=retryable, http_status=resp.status_code)
        if resp.status_code == 429 or resp.status_code >= 500:
            raise PublishError(
                f"TikTok respondió HTTP {resp.status_code}",
                retryable=True,
                http_status=resp.status_code,
            )
        if resp.status_code >= 400:
            raise PublishError(
                f"TikTok respondió HTTP {resp.status_code}",
                retryable=False,
                http_status=resp.status_code,
            )
        data = body.get("data") if isinstance(body, dict) else None
        return data if isinstance(data, dict) else {}

    def _upload_chunks(
        self,
        http: httpx.Client,
        upload_url: str,
        video: Path,
        video_size: int,
        ranges: list[tuple[int, int]],
    ) -> None:
        for start, end in ranges:
            length = end - start + 1
            chunk = _read_slice(video, start, length)
            headers = {
                "Content-Type": "video/mp4",
                "Content-Length": str(length),
                "Content-Range": f"bytes {start}-{end}/{video_size}",
            }
            try:
                resp = http.put(upload_url, content=chunk, headers=headers, timeout=self._timeout)
            except httpx.TransportError as exc:
                raise PublishError(
                    f"Error de red subiendo el vídeo a TikTok ({type(exc).__name__})",
                    retryable=True,
                ) from None
            if resp.status_code == 429 or resp.status_code >= 500:
                raise PublishError(
                    f"TikTok respondió HTTP {resp.status_code} al subir el vídeo",
                    retryable=True,
                    http_status=resp.status_code,
                )
            if resp.status_code >= 400:
                raise PublishError(
                    f"TikTok rechazó la subida del vídeo (HTTP {resp.status_code})",
                    retryable=False,
                    http_status=resp.status_code,
                )

    def _fetch_status(self, http: httpx.Client, raw_publish_id: str) -> PublishResult:
        data = self._api_post(http, STATUS_URL, {"publish_id": raw_publish_id})
        status = str(data.get("status") or "").upper()
        prefixed = f"{PUBLISH_PREFIX}{raw_publish_id}"
        if status in _PROCESSING_STATUSES:
            return PublishResult(status=PubStatus.publishing, external_id=prefixed)
        if status == "SEND_TO_USER_INBOX":
            return PublishResult(
                status=PubStatus.manual,
                external_id=prefixed,
                warnings=[INBOX_WARNING],
            )
        if status == "PUBLISH_COMPLETE":
            # TikTok spells it "publicaly"; the id is the live post (no username, so no URL)
            post_ids = data.get("publicaly_available_post_id") or []
            post_id = str(post_ids[0]) if isinstance(post_ids, list) and post_ids else ""
            return PublishResult(status=PubStatus.published, external_id=post_id or raw_publish_id)
        if status == "FAILED":
            reason = str(data.get("fail_reason") or "").strip()
            msg = f"TikTok rechazó el vídeo: {reason}" if reason else "TikTok rechazó el vídeo"
            return PublishResult(status=PubStatus.failed, external_id=prefixed, warnings=[msg])
        raise PublishError(
            f"TikTok devolvió un estado desconocido ({status or 'vacío'})",
            retryable=True,
        )

    def _wait_status(self, http: httpx.Client, publish_id: str) -> PublishResult:
        deadline = self._clock() + self._poll_timeout
        while True:
            result = self._fetch_status(http, publish_id)
            if result.status is PubStatus.failed:
                detail = result.warnings[0] if result.warnings else "TikTok rechazó el vídeo"
                raise PublishError(detail, retryable=False, clear_resume=True)
            if result.status is not PubStatus.publishing:
                return result
            if self._clock() + self._interval > deadline:
                raise PublishError("TikTok sigue procesando el vídeo (timeout)", retryable=True)
            self._sleep(self._interval)
