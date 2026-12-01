"""YouTube publisher: private upload + ``publishAt`` so YouTube itself schedules the Short."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Literal

import httplib2
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

from bscode_studio.domain.enums import Platform, PubStatus
from bscode_studio.publish.base import (
    TOO_CLOSE,
    PublishContext,
    PublishError,
    PublishResult,
    youtube_too_close,
)
from bscode_studio.publish.youtube_auth import AuthMissing

log = logging.getLogger(__name__)

QUOTA = {"videos.insert": 1600, "captions.insert": 400, "thumbnails.set": 50, "videos.list": 1}
TRANSIENT_STATUS = {500, 502, 503, 504}
MAX_RETRIES = 5
CAPTION_NAMES = {"es": "Español", "en": "English"}


def _reason(exc: HttpError) -> str:
    try:
        data = json.loads(exc.content.decode("utf-8"))
        return str(data["error"]["errors"][0]["reason"])
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return ""


def _brief(exc: Exception) -> str:
    """Status/reason only: HttpError strings embed the resumable-session URI."""
    if isinstance(exc, HttpError):
        return f"HTTP {_status_code(exc)} {_reason(exc)}".strip()
    return type(exc).__name__


def _status_code(exc: HttpError) -> int:
    return int(getattr(exc.resp, "status", 0) or 0)


class UploadRejected(PublishError):
    """YouTube processed the upload and refused it (failed/rejected/deleted)."""


UPLOAD_FAILED = {"failed", "rejected", "deleted"}


class YouTubePublisher:
    platform = Platform.youtube
    mode: Literal["api", "manual"] = "api"
    native_schedule = True

    def __init__(
        self, service_factory: Callable[[], Any], sleep: Callable[[float], None] = time.sleep
    ):
        self._factory = service_factory
        self._sleep = sleep

    def can_resume(self, external_id: str) -> bool:
        return False

    def _service(self) -> Any:
        try:
            return self._factory()
        except AuthMissing as exc:
            raise PublishError(str(exc), retryable=False) from exc

    # -- upload -----------------------------------------------------------------
    def _resumable_upload(self, request: Any) -> dict:
        retries = 0
        while True:
            try:
                _, response = request.next_chunk()
            except HttpError as exc:
                if _status_code(exc) in TRANSIENT_STATUS:
                    self._backoff(retries, exc)
                    retries += 1
                    continue
                self._raise_http(exc)
            except (OSError, httplib2.ServerNotFoundError) as exc:  # incl. ssl/gaierror/timeouts
                self._backoff(retries, exc)
                retries += 1
                continue
            if response is not None:
                return response

    def _backoff(self, retries: int, exc: Exception) -> None:
        if retries >= MAX_RETRIES:
            raise PublishError(
                f"YouTube upload failed after {MAX_RETRIES} retries ({_brief(exc)}); "
                "check YouTube Studio before retrying",
                retryable=True,
            ) from exc
        self._sleep(2**retries)

    @staticmethod
    def _raise_http(exc: HttpError) -> None:
        reason = _reason(exc)
        if _status_code(exc) == 403 and reason in {"quotaExceeded", "uploadLimitExceeded"}:
            raise PublishError(
                f"YouTube quota/upload limit reached ({reason}); retry after the daily reset.",
                retryable=False,
            ) from exc
        raise PublishError(
            f"YouTube API error {_status_code(exc)} {reason}".strip(), retryable=False
        ) from exc

    # -- submit -----------------------------------------------------------------
    def submit(self, ctx: PublishContext) -> PublishResult:
        if ctx.youtube is None:
            raise PublishError("YouTube metadata missing", retryable=False)
        if ctx.scheduled_at.tzinfo is None or ctx.scheduled_at.utcoffset() is None:
            raise PublishError("scheduled_at must be timezone-aware", retryable=False)

        meta = ctx.youtube
        when = ctx.scheduled_at.astimezone(UTC)
        if youtube_too_close(when, datetime.now(UTC)):
            raise PublishError(TOO_CLOSE, retryable=False)
        service = self._service()
        warnings: list[str] = []
        quota = 0

        status: dict[str, Any] = {
            "privacyStatus": "private",
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": ctx.synthetic,
        }
        status["publishAt"] = when.strftime("%Y-%m-%dT%H:%M:%SZ")
        body = {
            "snippet": {
                "title": meta.title_es,
                "description": meta.description_es,
                "tags": meta.tags,
                "categoryId": meta.category_id,
                "defaultLanguage": "es",
                "defaultAudioLanguage": "es",
            },
            "status": status,
            "localizations": {"en": {"title": meta.title_en, "description": meta.description_en}},
        }

        media = MediaFileUpload(str(ctx.video), mimetype="video/mp4", resumable=True)
        request = service.videos().insert(
            part="snippet,status,localizations", body=body, media_body=media
        )
        response = self._resumable_upload(request)
        quota += QUOTA["videos.insert"]
        video_id = response["id"]

        for lang, path in ctx.captions.items():
            try:
                service.captions().insert(
                    part="snippet",
                    body={
                        "snippet": {
                            "videoId": video_id,
                            "language": lang,
                            "name": CAPTION_NAMES.get(lang, lang),
                            "isDraft": False,
                        }
                    },
                    media_body=MediaFileUpload(str(path), mimetype="application/octet-stream"),
                ).execute()
                quota += QUOTA["captions.insert"]
            except Exception as exc:  # video_id exists: never raise past this point
                log.warning("caption %s upload failed for %s: %s", lang, video_id, _brief(exc))
                warnings.append(f"Caption '{lang}' upload failed ({_brief(exc)})")

        if ctx.thumbnail is not None:
            try:
                service.thumbnails().set(
                    videoId=video_id,
                    media_body=MediaFileUpload(str(ctx.thumbnail), mimetype="image/png"),
                ).execute()
                quota += QUOTA["thumbnails.set"]
            except Exception as exc:  # video_id exists: never raise past this point
                log.warning("thumbnail set failed for %s: %s", video_id, _brief(exc))
                warnings.append(f"Thumbnail upload failed ({_brief(exc)})")

        try:
            result = self._read_status(service, video_id)
        except UploadRejected:
            raise
        except Exception as exc:  # video_id exists: report it, never lose it
            log.warning("status read failed for %s: %s", video_id, _brief(exc))
            return PublishResult(
                PubStatus.scheduled,
                video_id,
                f"https://youtube.com/shorts/{video_id}",
                quota_units=quota,
                warnings=[*warnings, "Status unknown; check later"],
            )
        result.quota_units = quota + QUOTA["videos.list"]
        result.warnings = warnings
        return result

    # -- check ------------------------------------------------------------------
    @staticmethod
    def _read_status(service: Any, video_id: str) -> PublishResult:
        try:
            items = service.videos().list(part="status", id=video_id).execute().get("items", [])
        except HttpError as exc:
            YouTubePublisher._raise_http(exc)
            raise  # unreachable
        if not items:
            raise PublishError(f"YouTube video {video_id} not found", retryable=False)
        st = items[0].get("status", {})
        upload_status = st.get("uploadStatus")
        if upload_status in UPLOAD_FAILED:
            reason = st.get("rejectionReason") or st.get("failureReason") or "no reason given"
            raise UploadRejected(
                f"YouTube video {video_id} was {upload_status} ({reason})", retryable=False
            )
        url = f"https://youtube.com/shorts/{video_id}"
        if st.get("privacyStatus") == "public":
            return PublishResult(PubStatus.published, video_id, url)
        if st.get("publishAt"):
            return PublishResult(PubStatus.scheduled, video_id, url)
        # Private with no publishAt: e.g. unverified API project locks uploads to private.
        return PublishResult(PubStatus.scheduled, video_id, url, locked_private=True)

    def check(self, external_id: str) -> PublishResult:
        result = self._read_status(self._service(), external_id)
        result.quota_units = QUOTA["videos.list"]
        return result
