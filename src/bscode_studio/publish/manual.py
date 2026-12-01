"""Manual publisher: IG/FB/TikTok in the MVP. The panel hands the user a copy kit."""

from __future__ import annotations

from typing import Literal

from bscode_studio.domain.enums import Platform, PubStatus
from bscode_studio.publish.base import PublishContext, PublishResult


class ManualPublisher:
    mode: Literal["api", "manual"] = "manual"
    native_schedule = True

    def __init__(self, platform: Platform) -> None:
        self.platform = platform

    def can_resume(self, external_id: str) -> bool:
        return False

    def submit(self, ctx: PublishContext) -> PublishResult:
        return PublishResult(status=PubStatus.manual)

    def check(self, external_id: str) -> PublishResult:
        return PublishResult(status=PubStatus.manual, external_id=external_id)
