from datetime import UTC, datetime
from pathlib import Path

import pytest

from bscode_studio.domain.enums import Platform, PubStatus
from bscode_studio.publish.base import PublishContext, PublishError
from bscode_studio.publish.instagram import THUMB_OFFSET_MS, InstagramReelsPublisher
from bscode_studio.publish.meta_auth import MetaToken
from bscode_studio.publish.meta_graph import MetaAuthError

TOKEN = MetaToken("P1", "BSCode", "tok", "IG1", "bscode.dev", None)


class FakeGraph:
    version = "v23.0"

    def __init__(self, statuses=("FINISHED",), fail_get=None):
        self.calls: list[tuple] = []
        self.statuses = list(statuses)
        self.fail_get = fail_get

    def post(self, path, data=None, params=None):
        self.calls.append(("post", path, data))
        if path.endswith("/media"):
            return {"id": "C1"}
        return {"id": "M1"}

    def rupload(self, url, file, offset=0, extra_headers=None):
        self.calls.append(("rupload", url, file, offset, extra_headers))
        return {"success": True}

    def get(self, path, **params):
        self.calls.append(("get", path, params))
        if self.fail_get and "permalink" in params.get("fields", ""):
            raise self.fail_get
        if "status_code" in params.get("fields", ""):
            code = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
            return {"status_code": code, "status": f"status {code}"}
        return {"permalink": "https://instagram.com/reel/abc/"}


class Clock:
    def __init__(self):
        self.t = 0.0
        self.sleeps: list[float] = []

    def sleep(self, s):
        self.sleeps.append(s)
        self.t += s

    def now(self):
        return self.t


def ctx(tmp_path: Path, **kw) -> PublishContext:
    video = tmp_path / "v.mp4"
    video.write_bytes(b"1234")
    return PublishContext(
        draft_id="d1",
        video=video,
        thumbnail=None,
        captions={},
        youtube=None,
        caption_text="hola #a #b #c",
        scheduled_at=datetime(2026, 11, 25, tzinfo=UTC),
        synthetic=False,
        **kw,
    )


def make(graph, clock=None, **kw):
    clock = clock or Clock()
    return InstagramReelsPublisher(
        lambda: (graph, TOKEN), sleep=clock.sleep, clock=clock.now, **kw
    ), clock


def test_attributes():
    pub, _ = make(FakeGraph())
    assert pub.platform is Platform.instagram and pub.mode == "api"
    assert pub.native_schedule is False
    assert pub.can_resume("igc:1") and not pub.can_resume("123")
    assert THUMB_OFFSET_MS == 1000


def test_happy_path(tmp_path):
    g = FakeGraph(statuses=["IN_PROGRESS", "FINISHED"])
    pub, clock = make(g, poll_interval=5)
    marks: list[str] = []
    res = pub.submit(ctx(tmp_path, checkpoint=marks.append))
    assert res.status is PubStatus.published
    assert res.external_id == "M1" and res.url == "https://instagram.com/reel/abc/"
    assert marks == ["igc:C1"]
    kinds = [c[0] + ":" + c[1] for c in g.calls]
    assert kinds[0] == "post:IG1/media" and kinds[1].startswith("rupload:")
    assert g.calls[0][2] == {
        "media_type": "REELS",
        "upload_type": "resumable",
        "caption": "hola #a #b #c",
        "share_to_feed": "true",
        "thumb_offset": 1000,
    }
    up = g.calls[1]
    assert up[1] == "https://rupload.facebook.com/ig-api-upload/v23.0/C1"
    assert up[4] == {"offset": "0", "file_size": "4"}
    assert ("post", "IG1/media_publish", {"creation_id": "C1"}) in g.calls
    assert clock.sleeps == [5]


def test_resume_skips_container(tmp_path):
    g = FakeGraph()
    pub, _ = make(g)
    res = pub.submit(ctx(tmp_path, resume_id="igc:C1"))
    assert res.external_id == "M1"
    assert not any(c[0] in ("rupload",) or c[1] == "IG1/media" for c in g.calls)
    assert ("post", "IG1/media_publish", {"creation_id": "C1"}) in g.calls


def test_no_checkpoint_ok(tmp_path):
    pub, _ = make(FakeGraph())
    assert pub.submit(ctx(tmp_path)).status is PubStatus.published


@pytest.mark.parametrize("state", ["ERROR", "EXPIRED"])
def test_error_status_non_retryable(tmp_path, state):
    pub, _ = make(FakeGraph(statuses=[state]))
    with pytest.raises(PublishError) as ei:
        pub.submit(ctx(tmp_path))
    assert ei.value.retryable is False and state in str(ei.value)


def test_poll_timeout_retryable(tmp_path):
    pub, _ = make(FakeGraph(statuses=["IN_PROGRESS"]), poll_interval=1, poll_timeout=1)
    with pytest.raises(PublishError) as ei:
        pub.submit(ctx(tmp_path))
    assert ei.value.retryable is True


def test_auth_error_propagates(tmp_path):
    class Boom(FakeGraph):
        def post(self, *a, **k):
            raise MetaAuthError()

    pub, _ = make(Boom())
    with pytest.raises(MetaAuthError) as ei:
        pub.submit(ctx(tmp_path))
    assert ei.value.retryable is False


def test_caption_passthrough(tmp_path):
    g = FakeGraph()
    pub, _ = make(g)
    c = ctx(tmp_path)
    c.caption_text = "x" * 2200
    pub.submit(c)
    assert g.calls[0][2]["caption"] == "x" * 2200


def test_check_container_pending():
    pub, _ = make(FakeGraph())
    res = pub.check("igc:C1")
    assert res.status is PubStatus.pending
    assert res.warnings == ["contenedor sin publicar"]


def test_check_published():
    res = make(FakeGraph())[0].check("M1")
    assert res.status is PubStatus.published and res.url.endswith("/abc/")


@pytest.mark.parametrize("msg", ["Meta (código 100): nope", "Meta respondió HTTP 404"])
def test_check_missing_failed(msg):
    pub, _ = make(FakeGraph(fail_get=PublishError(msg)))
    assert pub.check("M1").status is PubStatus.failed


def test_check_other_error_propagates():
    pub, _ = make(FakeGraph(fail_get=PublishError("Meta (código 4): rate", retryable=True)))
    with pytest.raises(PublishError):
        pub.check("M1")
