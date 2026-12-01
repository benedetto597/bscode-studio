from datetime import UTC, datetime
from pathlib import Path

import pytest

from bscode_studio.domain.enums import Platform, PubStatus
from bscode_studio.publish.base import PublishContext, PublishError
from bscode_studio.publish.facebook import FacebookReelsPublisher
from bscode_studio.publish.meta_auth import MetaToken
from bscode_studio.publish.meta_graph import MetaAuthError

TOKEN = MetaToken("P1", "BSCode", "tok", "IG1", "bscode.dev", None)


def st(video="processing", up="complete", proc="not_started", pub="not_started"):
    return {
        "status": {
            "video_status": video,
            "uploading_phase": {"status": up},
            "processing_phase": {"status": proc},
            "publishing_phase": {"status": pub},
        },
        "permalink_url": "/reel/V1/",
    }


READY = st("ready", "complete", "complete", "complete")


class FakeGraph:
    version = "v23.0"
    closed = False

    def close(self):
        self.closed = True

    def __init__(self, statuses=(READY,), on_post=None):
        self.calls: list[tuple] = []
        self.statuses = list(statuses)
        self.on_post = on_post

    def post(self, path, data=None, params=None):
        self.calls.append(("post", path, data))
        if self.on_post:
            self.on_post(data)
        if data and data.get("upload_phase") == "start":
            return {"video_id": "V1"}
        return {"success": True}

    def rupload(self, url, file, offset=0, extra_headers=None):
        self.calls.append(("rupload", url, file, offset, extra_headers))
        return {"success": True}

    def get(self, path, **params):
        self.calls.append(("get", path, params))
        return self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]

    def kinds(self):
        return [c[0] + (":" + c[2]["upload_phase"] if c[0] == "post" else "") for c in self.calls]


class Clock:
    def __init__(self):
        self.t = 0.0
        self.sleeps: list[float] = []

    def sleep(self, s):
        self.sleeps.append(s)
        self.t += s

    def now(self):
        return self.t


def ctx(tmp_path: Path, caption="hola #a #b #c", **kw) -> PublishContext:
    video = tmp_path / "v.mp4"
    video.write_bytes(b"1234")
    return PublishContext(
        draft_id="d1",
        video=video,
        thumbnail=None,
        captions={},
        youtube=None,
        caption_text=caption,
        scheduled_at=datetime(2026, 11, 25, tzinfo=UTC),
        synthetic=False,
        **kw,
    )


def make(graph, **kw):
    clock = Clock()
    return FacebookReelsPublisher(
        lambda: (graph, TOKEN), sleep=clock.sleep, clock=clock.now, **kw
    ), clock


def test_attributes():
    pub, _ = make(FakeGraph())
    assert pub.platform is Platform.facebook and pub.mode == "api"
    assert pub.native_schedule is False
    assert pub.can_resume("fbv:1") and pub.can_resume("fbf:1") and not pub.can_resume("1")


def test_happy_path_exact_params_and_ordering(tmp_path):
    g = FakeGraph(statuses=[st("processing", "complete", "in_progress"), READY])
    pub, clock = make(g, poll_interval=5)
    seen: list[tuple] = []

    def cp(x):
        seen.append((x, g.kinds()))

    res = pub.submit(ctx(tmp_path, checkpoint=cp))
    assert res.status is PubStatus.published and res.external_id == "V1"
    assert res.url == "https://www.facebook.com/reel/V1/"
    assert g.calls[0] == ("post", "P1/video_reels", {"upload_phase": "start"})
    assert seen[0] == ("fbv:V1", ["post:start"])  # before any byte upload
    assert seen[1] == ("fbf:V1", ["post:start", "rupload"])  # right before finish
    rup = g.calls[1]
    assert rup[1] == "https://rupload.facebook.com/video-upload/v23.0/V1"
    assert rup[4] == {"offset": "0", "file_size": "4"}
    assert g.calls[2] == (
        "post",
        "P1/video_reels",
        {
            "upload_phase": "finish",
            "video_id": "V1",
            "video_state": "PUBLISHED",
            "description": "hola #a #b #c",
        },
    )
    assert g.kinds().count("post:finish") == 1
    assert g.calls[3] == ("get", "V1", {"fields": "status,permalink_url"})
    assert clock.sleeps == [5]


def test_description_omitted_without_caption(tmp_path):
    g = FakeGraph()
    pub, _ = make(g)
    pub.submit(ctx(tmp_path, caption=None))
    finish = next(c for c in g.calls if c[0] == "post" and c[2]["upload_phase"] == "finish")
    assert "description" not in finish[2]


def test_absolute_permalink_kept(tmp_path):
    ready = st("ready", "complete", "complete", "complete")
    ready["permalink_url"] = "https://www.facebook.com/reel/V1/"
    pub, _ = make(FakeGraph(statuses=[ready]))
    assert pub.submit(ctx(tmp_path)).url == "https://www.facebook.com/reel/V1/"


def test_checkpoint_failure_aborts_before_upload(tmp_path):
    g = FakeGraph()
    pub, _ = make(g)

    def boom(_):
        raise RuntimeError("db down")

    with pytest.raises(RuntimeError):
        pub.submit(ctx(tmp_path, checkpoint=boom))
    assert g.kinds() == ["post:start"]


def test_resume_fbv_upload_incomplete_reuploads_then_finish(tmp_path):
    g = FakeGraph(statuses=[st("processing", "in_progress"), READY])
    pub, _ = make(g)
    res = pub.submit(ctx(tmp_path, resume_id="fbv:V1"))
    assert res.status is PubStatus.published
    assert g.kinds()[:4] == ["get", "rupload", "post:finish", "get"]
    assert g.calls[1][1].endswith("/V1") and g.calls[1][4]["offset"] == "0"
    assert "post:start" not in g.kinds()


def test_resume_fbv_upload_complete_finish_only(tmp_path):
    g = FakeGraph(statuses=[st("processing", "complete"), READY])
    marks: list[str] = []
    pub, _ = make(g)
    pub.submit(ctx(tmp_path, resume_id="fbv:V1", checkpoint=marks.append))
    assert "rupload" not in g.kinds()
    assert g.kinds().count("post:finish") == 1
    assert marks == ["fbf:V1"]


def test_resume_fbf_already_published_no_finish(tmp_path):
    g = FakeGraph(statuses=[READY])
    pub, _ = make(g)
    res = pub.submit(ctx(tmp_path, resume_id="fbf:V1"))
    assert res.status is PubStatus.published and res.external_id == "V1"
    assert res.url == "https://www.facebook.com/reel/V1/"
    assert not any(k.startswith("post") or k == "rupload" for k in g.kinds())


def test_resume_fbf_publish_phase_complete_counts_as_published(tmp_path):
    g = FakeGraph(statuses=[st("processing", "complete", "complete", "complete")])
    pub, _ = make(g)
    assert pub.submit(ctx(tmp_path, resume_id="fbf:V1")).status is PubStatus.published
    assert "post:finish" not in g.kinds()


def test_resume_fbf_not_registered_calls_finish_once(tmp_path):
    g = FakeGraph(statuses=[st("processing", "complete", "complete", "not_started"), READY])
    pub, _ = make(g)
    pub.submit(ctx(tmp_path, resume_id="fbf:V1"))
    assert g.kinds().count("post:finish") == 1


def test_resume_fbf_ambiguous_is_non_retryable(tmp_path):
    g = FakeGraph(statuses=[st("processing", "in_progress", "not_started", "not_started")])
    pub, _ = make(g)
    with pytest.raises(PublishError, match="posible publicación ya hecha") as e:
        pub.submit(ctx(tmp_path, resume_id="fbf:V1"))
    assert e.value.retryable is False
    assert "post:finish" not in g.kinds()


@pytest.mark.parametrize("resume", ["fbv:V1", "fbf:V1", None])
@pytest.mark.parametrize("video", ["error", "expired"])
def test_error_or_expired_clears_resume(tmp_path, resume, video):
    g = FakeGraph(statuses=[st(video, "complete", "complete", "not_started")])
    pub, _ = make(g)
    with pytest.raises(PublishError) as e:
        pub.submit(ctx(tmp_path, resume_id=resume))
    assert e.value.retryable is False and e.value.clear_resume is True


def test_auth_error_propagates(tmp_path):
    def boom(_):
        raise MetaAuthError()

    pub, _ = make(FakeGraph(on_post=boom))
    with pytest.raises(MetaAuthError):
        pub.submit(ctx(tmp_path))


def test_poll_timeout_is_retryable(tmp_path):
    g = FakeGraph(statuses=[st("processing", "complete", "in_progress")])
    pub, clock = make(g, poll_interval=5, poll_timeout=12)
    with pytest.raises(PublishError) as e:
        pub.submit(ctx(tmp_path))
    assert e.value.retryable is True and e.value.clear_resume is False
    assert sum(clock.sleeps) <= 12


def test_check_pending_for_resume_ids():
    pub, _ = make(FakeGraph())
    assert pub.check("fbf:V1").status is PubStatus.pending


def test_check_published_and_not_found():
    pub, _ = make(FakeGraph())
    assert pub.check("V1").url == "https://www.facebook.com/reel/V1/"

    class Gone(FakeGraph):
        def get(self, path, **params):
            raise PublishError("gone", retryable=False, http_status=404)

    pub, _ = make(Gone())
    assert pub.check("V1").status is PubStatus.failed


def test_check_other_failure_becomes_retryable():
    class Bad(FakeGraph):
        def get(self, path, **params):
            raise PublishError("perm", retryable=False, code=10)

    pub, _ = make(Bad())
    with pytest.raises(PublishError) as e:
        pub.check("V1")
    assert e.value.retryable is True


def test_resume_fbf_publishing_in_progress_waits_without_finish(tmp_path):
    g = FakeGraph(
        statuses=[
            st("processing", "complete", "complete", "in_progress"),
            st("processing", "complete", "complete", "in_progress"),
            READY,
        ]
    )
    pub, clock = make(g, poll_interval=5)
    res = pub.submit(ctx(tmp_path, resume_id="fbf:V1"))
    assert res.status is PubStatus.published
    assert "post:finish" not in g.kinds() and clock.sleeps == [5]


def test_timeout_then_fbf_retry_finish_called_once_in_total(tmp_path):
    g = FakeGraph(statuses=[st("processing", "complete", "in_progress", "in_progress")])
    pub, _ = make(g, poll_interval=5, poll_timeout=6)
    with pytest.raises(PublishError) as e:
        pub.submit(ctx(tmp_path))
    assert e.value.retryable is True
    g.statuses = [st("processing", "complete", "complete", "in_progress"), READY]
    pub.submit(ctx(tmp_path, resume_id="fbf:V1"))
    assert g.kinds().count("post:finish") == 1


def test_resume_fbf_crash_before_finish_post_calls_finish_once(tmp_path):
    g = FakeGraph(statuses=[st("processing", "complete", "not_started", "not_started"), READY])
    pub, _ = make(g)
    pub.submit(ctx(tmp_path, resume_id="fbf:V1"))
    assert g.kinds().count("post:finish") == 1
    assert "rupload" not in g.kinds()


@pytest.mark.parametrize("resume", ["fbv:V1", "fbf:V1"])
def test_published_wins_over_stale_phase_error(tmp_path, resume):
    g = FakeGraph(statuses=[st("published", "complete", "error", "complete")])
    pub, _ = make(g)
    res = pub.submit(ctx(tmp_path, resume_id=resume))
    assert res.status is PubStatus.published
    assert not any(k.startswith("post") for k in g.kinds())


def test_poll_published_wins_over_stale_phase_error(tmp_path):
    g = FakeGraph(statuses=[st("ready", "complete", "error", "complete")])
    pub, _ = make(g)
    assert pub.submit(ctx(tmp_path)).status is PubStatus.published


def test_resume_fbv_ready_but_publishing_not_started_still_sends_finish(tmp_path):
    ready_unpublished = st("ready", "complete", "complete", "not_started")
    g = FakeGraph(statuses=[ready_unpublished, READY])
    pub, _ = make(g)
    res = pub.submit(ctx(tmp_path, resume_id="fbv:V1"))
    assert res.status is PubStatus.published
    assert g.kinds().count("post:finish") == 1


def test_resume_fbf_ready_but_finish_not_registered_sends_finish(tmp_path):
    ready_unpublished = st("ready", "complete", "complete", "not_started")
    g = FakeGraph(statuses=[ready_unpublished, READY])
    pub, _ = make(g)
    res = pub.submit(ctx(tmp_path, resume_id="fbf:V1"))
    assert res.status is PubStatus.published
    assert g.kinds().count("post:finish") == 1


def test_client_is_closed_after_submit_and_check(tmp_path):
    g = FakeGraph()
    pub, _ = make(g)
    pub.submit(ctx(tmp_path))
    assert g.closed
    g2 = FakeGraph()
    pub2, _ = make(g2)
    pub2.check("V1")
    assert g2.closed


def test_client_is_closed_when_submit_raises(tmp_path):
    g = FakeGraph(statuses=[st("error")])
    pub, _ = make(g)
    with pytest.raises(PublishError):
        pub.submit(ctx(tmp_path, resume_id="fbv:V1"))
    assert g.closed
