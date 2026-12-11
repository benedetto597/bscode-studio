"""Publisher protocol and shared value objects."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal, Protocol

from bscode_studio.domain.enums import Platform, PubStatus
from bscode_studio.metadata.build import YouTubeMeta

YOUTUBE_MIN_LEAD = timedelta(minutes=15)
TOO_CLOSE = "scheduled time too close; pick a later time"
TOO_CLOSE_ES = "YouTube necesita al menos 15 minutos de anticipación: elige una hora posterior."


def youtube_too_close(when: datetime, now: datetime) -> bool:
    """YouTube only honours publishAt at least 15 minutes ahead."""
    return when - now < YOUTUBE_MIN_LEAD


class PublishError(Exception):
    """Publishing failed; ``retryable`` tells the scheduler whether to back off and retry."""

    def __init__(
        self,
        message: str,
        retryable: bool = False,
        *,
        code: int | None = None,
        subcode: int | None = None,
        http_status: int | None = None,
        clear_resume: bool = False,
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.code = code
        self.subcode = subcode
        self.http_status = http_status
        # True: the stored resume id (igc:/igp:) is dead and must be dropped by the caller.
        self.clear_resume = clear_resume


@dataclass
class PublishContext:
    draft_id: str
    video: Path
    thumbnail: Path | None
    captions: dict[str, Path]
    youtube: YouTubeMeta | None
    caption_text: str | None
    scheduled_at: datetime  # timezone-aware
    synthetic: bool
    checkpoint: Callable[[str], None] | None = None
    resume_id: str | None = None
    # TikTok Direct Post choices made in the panel (privacy, interactions, disclosure)
    tiktok: dict[str, Any] | None = None


@dataclass
class PublishResult:
    status: PubStatus
    external_id: str | None = None
    url: str | None = None
    locked_private: bool = False
    quota_units: int = 0
    warnings: list[str] = field(default_factory=list)


class Publisher(Protocol):
    platform: Platform
    mode: Literal["api", "manual"]
    native_schedule: bool

    def can_resume(self, external_id: str) -> bool: ...

    def submit(self, ctx: PublishContext) -> PublishResult: ...

    def check(self, external_id: str) -> PublishResult: ...
