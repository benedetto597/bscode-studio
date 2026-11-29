from datetime import UTC, datetime
from pathlib import Path

from bscode_studio.domain.enums import Platform, PubStatus
from bscode_studio.publish.base import PublishContext
from bscode_studio.publish.manual import ManualPublisher


def test_manual_submit_returns_manual_without_network(tmp_path: Path):
    ctx = PublishContext(
        draft_id="d1",
        video=tmp_path / "v.mp4",
        thumbnail=None,
        captions={},
        youtube=None,
        caption_text="hola",
        scheduled_at=datetime(2026, 11, 25, tzinfo=UTC),
        synthetic=True,
    )
    pub = ManualPublisher(Platform.instagram)
    res = pub.submit(ctx)
    assert pub.mode == "manual" and pub.platform is Platform.instagram
    assert res.status is PubStatus.manual
    assert res.external_id is None and res.warnings == []
    assert pub.check("x").status is PubStatus.manual
