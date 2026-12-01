from datetime import UTC, datetime
from pathlib import Path

from bscode_studio.domain.enums import Platform
from bscode_studio.publish.base import PublishContext
from bscode_studio.publish.manual import ManualPublisher
from bscode_studio.publish.youtube import YouTubePublisher


def test_context_resume_defaults(tmp_path: Path):
    ctx = PublishContext(
        draft_id="d",
        video=tmp_path / "v.mp4",
        thumbnail=None,
        captions={},
        youtube=None,
        caption_text=None,
        scheduled_at=datetime(2026, 11, 25, tzinfo=UTC),
        synthetic=False,
    )
    assert ctx.checkpoint is None and ctx.resume_id is None


def test_youtube_native_schedule_no_resume():
    pub = YouTubePublisher(lambda: None)
    assert pub.native_schedule is True
    assert pub.can_resume("abc") is False


def test_manual_native_schedule_no_resume():
    pub = ManualPublisher(Platform.instagram)
    assert pub.native_schedule is True
    assert pub.can_resume("igc:1") is False
