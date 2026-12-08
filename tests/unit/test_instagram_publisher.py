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
    closed = False

    def close(self):
        self.closed = True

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
    assert marks == ["igc:C1", "igp:C1"]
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


@pytest.mark.parametrize("state", ["ERROR"])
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


def test_check_not_found_http_404():
    err = PublishError("Meta respondió HTTP 404", http_status=404)
    assert make(FakeGraph(fail_get=err))[0].check("M1").status is PubStatus.failed


def test_check_not_found_code100_subcode33():
    err = PublishError("Meta (código 100): x", code=100, subcode=33)
    assert make(FakeGraph(fail_get=err))[0].check("M1").status is PubStatus.failed


def test_check_generic_code100_is_retryable_error():
    err = PublishError("Meta (código 100): bad param", code=100)
    with pytest.raises(PublishError) as ei:
        make(FakeGraph(fail_get=err))[0].check("M1")
    assert ei.value.retryable is True


def test_check_auth_error_propagates():
    with pytest.raises(MetaAuthError):
        make(FakeGraph(fail_get=MetaAuthError()))[0].check("M1")


def posts(g):
    return [c for c in g.calls if c[0] == "post"]


def test_checkpoint_order_igc_before_upload_igp_before_publish(tmp_path):
    g = FakeGraph()
    pub, _ = make(g)
    order: list[str] = []

    def mark(v):
        order.append(v)
        g.calls.append(("mark", v))

    pub.submit(ctx(tmp_path, checkpoint=mark))
    assert order == ["igc:C1", "igp:C1"]
    idx = {c[1] if c[0] == "mark" else c[0] + ":" + c[1]: n for n, c in enumerate(g.calls)}
    assert idx["igc:C1"] < next(n for n, c in enumerate(g.calls) if c[0] == "rupload")
    assert idx["igp:C1"] < idx["post:IG1/media_publish"]


def test_checkpoint_raising_aborts_before_upload(tmp_path):
    g = FakeGraph()
    pub, _ = make(g)

    def boom(_):
        raise RuntimeError("db down")

    with pytest.raises(RuntimeError):
        pub.submit(ctx(tmp_path, checkpoint=boom))
    assert not any(c[0] == "rupload" for c in g.calls)


def test_can_resume_igp():
    assert make(FakeGraph())[0].can_resume("igp:C1")


def test_published_during_poll_non_retryable_no_publish(tmp_path):
    g = FakeGraph(statuses=["PUBLISHED"])
    pub, clock = make(g)
    with pytest.raises(PublishError) as ei:
        pub.submit(ctx(tmp_path))
    assert ei.value.retryable is False and "posible publicación ya hecha" in str(ei.value)
    assert clock.sleeps == []
    assert not any(c[1] == "IG1/media_publish" for c in g.calls)


def test_resume_igp_published_never_publishes(tmp_path):
    g = FakeGraph(statuses=["PUBLISHED"])
    pub, _ = make(g)
    with pytest.raises(PublishError) as ei:
        pub.submit(ctx(tmp_path, resume_id="igp:C1"))
    assert ei.value.retryable is False and "verifica en la app" in str(ei.value)
    assert not any(c[1] == "IG1/media_publish" for c in g.calls)


def test_resume_igp_finished_publishes_once(tmp_path):
    g = FakeGraph(statuses=["FINISHED"])
    pub, _ = make(g)
    res = pub.submit(ctx(tmp_path, resume_id="igp:C1"))
    assert res.external_id == "M1"
    assert len([c for c in posts(g) if c[1] == "IG1/media_publish"]) == 1
    assert not any(c[0] == "rupload" or c[1] == "IG1/media" for c in g.calls)


def test_timeout_issues_single_post(tmp_path):
    g = FakeGraph(statuses=["IN_PROGRESS"])
    pub, _ = make(g, poll_interval=1, poll_timeout=1)
    with pytest.raises(PublishError):
        pub.submit(ctx(tmp_path))
    assert len(posts(g)) == 1


def test_resume_igc_in_progress_polls_without_reupload(tmp_path):
    g = FakeGraph(statuses=["IN_PROGRESS", "FINISHED"])
    pub, _ = make(g)
    pub.submit(ctx(tmp_path, resume_id="igc:C1"))
    assert not any(c[0] == "rupload" for c in g.calls)


@pytest.mark.parametrize("state", ["ERROR", "MISSING"])
def test_resume_igc_incomplete_upload_resends_to_same_container(tmp_path, state):
    g = FakeGraph(statuses=[state, "FINISHED"])
    pub, _ = make(g)
    res = pub.submit(ctx(tmp_path, resume_id="igc:C1"))
    assert res.external_id == "M1"
    ups = [c for c in g.calls if c[0] == "rupload"]
    assert len(ups) == 1 and ups[0][1].endswith("/C1")
    assert ups[0][4] == {"offset": "0", "file_size": "4"}
    assert not any(c[1] == "IG1/media" for c in g.calls)


def test_resume_igc_reupload_then_error_raises(tmp_path):
    pub, _ = make(FakeGraph(statuses=["ERROR"]))
    with pytest.raises(PublishError) as ei:
        pub.submit(ctx(tmp_path, resume_id="igc:C1"))
    assert ei.value.retryable is False and ei.value.clear_resume is True


def test_expired_message_and_clear_resume(tmp_path):
    pub, _ = make(FakeGraph(statuses=["EXPIRED"]))
    with pytest.raises(PublishError) as ei:
        pub.submit(ctx(tmp_path))
    assert ei.value.clear_resume is True and not ei.value.retryable
    assert "el contenedor expiró; vuelve a aprobar la publicación" in str(ei.value)


def test_error_keeps_status_text_and_clear_resume(tmp_path):
    pub, _ = make(FakeGraph(statuses=["ERROR"]))
    with pytest.raises(PublishError) as ei:
        pub.submit(ctx(tmp_path))
    assert "status ERROR" in str(ei.value) and ei.value.clear_resume is True


def test_caption_omitted_when_none(tmp_path):
    g = FakeGraph()
    pub, _ = make(g)
    c = ctx(tmp_path)
    c.caption_text = None
    pub.submit(c)
    assert "caption" not in g.calls[0][2]


def test_permalink_failure_after_publish_still_returns_published(tmp_path):
    g = FakeGraph(fail_get=PublishError("boom", retryable=True))
    pub, _ = make(g)
    res = pub.submit(ctx(tmp_path))
    assert res.status is PubStatus.published
    assert res.external_id == "M1" and res.url is None
    assert res.warnings


def test_client_is_closed_after_submit_check_and_on_error(tmp_path):
    g = FakeGraph()
    pub, _ = make(g)
    pub.submit(ctx(tmp_path))
    assert g.closed
    g2 = FakeGraph()
    make(g2)[0].check("M1")
    assert g2.closed
    g3 = FakeGraph(statuses=["ERROR"])
    with pytest.raises(PublishError):
        make(g3)[0].submit(ctx(tmp_path))
    assert g3.closed


class PerContainerGraph(FakeGraph):
    """Status per container id: the stale one never progresses, the new one finishes."""

    def __init__(self, by_container):
        super().__init__()
        self.by_container = {k: list(v) for k, v in by_container.items()}

    def get(self, path, **params):
        if "status_code" in params.get("fields", ""):
            self.calls.append(("get", path, params))
            seq = self.by_container[path]
            code = seq.pop(0) if len(seq) > 1 else seq[0]
            return {"status_code": code, "status": f"status {code}"}
        return super().get(path, **params)


def test_resume_igc_stuck_in_progress_recreates_container_safely(tmp_path):
    # The container never received bytes (e.g. upload failed before the Content-Length fix):
    # it stays IN_PROGRESS forever. media_publish was never called for it (igc:, not igp:),
    # so abandoning it and creating a fresh container cannot duplicate a post.
    g = PerContainerGraph({"OLD": ["IN_PROGRESS"], "C1": ["FINISHED"]})
    pub, _ = make(g, poll_interval=5, poll_timeout=600, resume_stall_timeout=60)
    marks: list[str] = []
    res = pub.submit(ctx(tmp_path, resume_id="igc:OLD", checkpoint=marks.append))
    assert res.status is PubStatus.published
    publishes = [c for c in g.calls if c[0] == "post" and c[1].endswith("/media_publish")]
    assert publishes == [("post", "IG1/media_publish", {"creation_id": "C1"})]
    assert [c for c in g.calls if c[0] == "post" and c[1] == "IG1/media"]  # new container
    assert [c[1] for c in g.calls if c[0] == "rupload"] == [
        "https://rupload.facebook.com/ig-api-upload/v23.0/C1"
    ]
    assert marks == ["igc:C1", "igp:C1"]
    assert any("OLD" in w for w in res.warnings)


def test_resume_igc_in_progress_that_finishes_within_stall_window_publishes_old(tmp_path):
    g = PerContainerGraph({"OLD": ["IN_PROGRESS", "IN_PROGRESS", "FINISHED"]})
    pub, _ = make(g, poll_interval=5, resume_stall_timeout=60)
    res = pub.submit(ctx(tmp_path, resume_id="igc:OLD"))
    assert res.status is PubStatus.published
    assert not [c for c in g.calls if c[0] == "post" and c[1] == "IG1/media"]
    assert not [c for c in g.calls if c[0] == "rupload"]
    publishes = [c for c in g.calls if c[1].endswith("/media_publish")]
    assert publishes == [("post", "IG1/media_publish", {"creation_id": "OLD"})]


def test_resume_igp_in_progress_never_recreates(tmp_path):
    # igp: means media_publish may have reached Meta: never abandon that container.
    g = PerContainerGraph({"OLD": ["IN_PROGRESS"]})
    pub, _ = make(g, poll_interval=5, poll_timeout=20, resume_stall_timeout=10)
    with pytest.raises(PublishError) as e:
        pub.submit(ctx(tmp_path, resume_id="igp:OLD"))
    assert e.value.retryable is True
    assert not [c for c in g.calls if c[0] == "post"]


class SoftFailUploadGraph(PerContainerGraph):
    """rupload answers ProcessingFailedError although Meta may still process the bytes."""

    def __init__(self, per, exc=None):
        super().__init__(per)
        self.exc = exc

    def rupload(self, url, file, offset=0, extra_headers=None):
        from bscode_studio.publish.meta_graph import UploadProcessingFailed

        super().rupload(url, file, offset, extra_headers)
        raise self.exc or UploadProcessingFailed(
            "Meta respondió HTTP 400: Request processing failed"
        )


def test_upload_processing_failed_but_container_finishes_publishes(tmp_path):
    g = SoftFailUploadGraph({"C1": ["IN_PROGRESS", "FINISHED"]})
    pub, _ = make(g, poll_interval=5, poll_timeout=600, resume_stall_timeout=60)
    marks: list[str] = []
    res = pub.submit(ctx(tmp_path, checkpoint=marks.append))
    assert res.status is PubStatus.published
    publishes = [c for c in g.calls if c[0] == "post" and c[1].endswith("/media_publish")]
    assert publishes == [("post", "IG1/media_publish", {"creation_id": "C1"})]
    assert marks == ["igc:C1", "igp:C1"]
    assert any("ProcessingFailedError" in w for w in res.warnings)


def test_upload_processing_failed_and_container_stalls_is_retryable_without_publish(tmp_path):
    g = SoftFailUploadGraph({"C1": ["IN_PROGRESS"]})
    clock = Clock()
    pub, _ = make(g, clock, poll_interval=5, poll_timeout=600, resume_stall_timeout=60)
    marks: list[str] = []
    with pytest.raises(PublishError) as e:
        pub.submit(ctx(tmp_path, checkpoint=marks.append))
    assert e.value.retryable is True and e.value.clear_resume is False
    assert "ProcessingFailedError" in str(e.value)
    assert not [c for c in g.calls if c[1].endswith("/media_publish")]
    assert marks == ["igc:C1"]  # next attempt resumes and recreates the stalled container
    assert clock.t <= 60  # waited the short stall window, not the full poll timeout


def test_resume_reupload_processing_failed_then_finished_publishes(tmp_path):
    g = SoftFailUploadGraph({"OLD": ["ERROR", "FINISHED"]})
    pub, _ = make(g, poll_interval=5, resume_stall_timeout=60)
    res = pub.submit(ctx(tmp_path, resume_id="igc:OLD"))
    assert res.status is PubStatus.published
    publishes = [c for c in g.calls if c[1].endswith("/media_publish")]
    assert publishes == [("post", "IG1/media_publish", {"creation_id": "OLD"})]


def test_other_upload_errors_still_fail(tmp_path):
    exc = PublishError("Meta respondió HTTP 400: bad hdr", retryable=False, http_status=400)
    g = SoftFailUploadGraph({"C1": ["FINISHED"]}, exc=exc)
    pub, _ = make(g)
    with pytest.raises(PublishError) as e:
        pub.submit(ctx(tmp_path))
    assert e.value is exc
    assert not [c for c in g.calls if c[1].endswith("/media_publish")]
