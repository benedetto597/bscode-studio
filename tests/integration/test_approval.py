"""approve / reject / reschedule and the publisher loop (fake publishers, no network)."""

from __future__ import annotations

import threading
from datetime import timedelta

import pytest
from conftest import NOW, radar_status
from sqlalchemy import select

from bscode_studio.db.models import Draft, Event, Example, Publication
from bscode_studio.domain.enums import DraftState, ExampleValidation, Platform, PubStatus
from bscode_studio.domain.states import InvalidTransition
from bscode_studio.jobs.publisher_loop import publisher_tick, recover_publications
from bscode_studio.pipeline.approval import (
    approve,
    mark_manual_published,
    reject_platform,
    reschedule,
)
from bscode_studio.pipeline.batch import run_batch
from bscode_studio.publish.base import PublishError, PublishResult
from bscode_studio.publish.manual import ManualPublisher

WHEN = NOW + timedelta(hours=6)


@pytest.fixture
def ready(make_svc):
    """A draft in ready_for_review with its media on disk."""
    svc = make_svc({"a": ["sql"]})
    (draft_id,) = run_batch(svc, NOW)
    mdir = svc.media_dir(draft_id)
    for name in ("final.mp4", "thumb.png", "captions.es.srt", "captions.en.srt"):
        (mdir / name).write_bytes(b"x")
    with svc.session_factory() as s:
        s.get(Draft, draft_id).state = DraftState.ready_for_review
        s.commit()
    return svc, draft_id


def _pub(svc, draft_id, platform):
    with svc.session_factory() as s:
        return s.scalars(
            select(Publication).where(
                Publication.draft_id == draft_id, Publication.platform == platform
            )
        ).first()


def _stuck(svc, draft_id, minutes_old, **extra):
    with svc.session_factory() as s:
        s.add(
            Publication(
                draft_id=draft_id,
                platform=Platform.youtube,
                status=PubStatus.publishing,
                scheduled_at=WHEN,
                updated_at=NOW - timedelta(minutes=minutes_old),
                **extra,
            )
        )
        s.commit()


def test_double_approve_returns_same_publication_and_submits_once(ready):
    svc, draft_id = ready
    first = approve(svc, draft_id, Platform.youtube, WHEN)
    second = approve(svc, draft_id, Platform.youtube, WHEN)
    assert first.id == second.id
    assert len(svc.publishers[Platform.youtube].submits) == 1
    with svc.session_factory() as s:
        assert len(list(s.scalars(select(Publication)))) == 1


def test_youtube_ends_scheduled_with_external_id(ready):
    svc, draft_id = ready
    pub = approve(svc, draft_id, Platform.youtube, WHEN)
    assert pub.status == PubStatus.scheduled
    assert pub.external_id == "vid1"
    assert pub.adapter == "api"
    ctx = svc.publishers[Platform.youtube].submits[0]
    assert ctx.youtube is not None and ctx.scheduled_at == WHEN


def test_first_approval_publishes_example_once_and_sets_repo_url_before_metadata(ready):
    svc, draft_id = ready
    approve(svc, draft_id, Platform.instagram, WHEN)
    approve(svc, draft_id, Platform.youtube, WHEN)
    assert svc.examples.published == ["add two-pointers"]
    with svc.session_factory() as s:
        url = s.get(Draft, draft_id).repo_url
        assert url.startswith("https://github.com/x/examples/tree/main/2026/two-pointers")
        assert s.get(Example, draft_id).commit_sha == "sha123"
    ctx = svc.publishers[Platform.youtube].submits[0]
    assert url in ctx.youtube.description_es


def test_example_publish_failure_blocks_submit(ready):
    svc, draft_id = ready
    svc.examples.fail = RuntimeError("push rejected")
    pub = approve(svc, draft_id, Platform.youtube, WHEN)
    assert pub.status == PubStatus.failed
    assert "example push failed" in pub.last_error
    assert svc.publishers[Platform.youtube].submits == []


def test_skipped_example_does_not_block_and_uses_default_repo(ready):
    svc, draft_id = ready
    with svc.session_factory() as s:
        s.get(Example, draft_id).validation = ExampleValidation.skipped
        s.commit()
    svc.examples.fail = RuntimeError("must not be called")
    pub = approve(svc, draft_id, Platform.youtube, WHEN)
    assert pub.status == PubStatus.scheduled
    with svc.session_factory() as s:
        assert s.get(Draft, draft_id).repo_url == svc.settings.default_repo_url


def test_failed_example_validation_blocks_publication(ready):
    svc, draft_id = ready
    with svc.session_factory() as s:
        s.get(Example, draft_id).validation = ExampleValidation.failed
        s.commit()
    pub = approve(svc, draft_id, Platform.instagram, WHEN)
    assert pub.status == PubStatus.failed
    assert "example push failed" in pub.last_error


def test_manual_platform_goes_manual_immediately(ready):
    svc, draft_id = ready
    pub = approve(svc, draft_id, Platform.tiktok, WHEN)
    assert pub.status == PubStatus.manual and pub.adapter == "manual"


def test_no_publication_row_before_approval(ready):
    svc, draft_id = ready
    assert _pub(svc, draft_id, Platform.youtube) is None


def test_draft_approved_when_all_resolved_and_radar_used_on_first_publish(ready):
    svc, draft_id = ready
    approve(svc, draft_id, Platform.youtube, WHEN)
    reject_platform(svc, draft_id, Platform.instagram)
    reject_platform(svc, draft_id, Platform.facebook)
    with svc.session_factory() as s:
        assert s.get(Draft, draft_id).state == DraftState.ready_for_review
    pub = approve(svc, draft_id, Platform.tiktok, WHEN)
    with svc.session_factory() as s:
        assert s.get(Draft, draft_id).state == DraftState.approved
    assert radar_status(svc.radar, "a") == "selected"
    mark_manual_published(svc, pub.id, "https://tiktok/x")
    assert radar_status(svc.radar, "a") == "used"


def test_rejecting_every_platform_rejects_draft_and_resets_radar(ready):
    svc, draft_id = ready
    for p in Platform:
        reject_platform(svc, draft_id, p)
    with svc.session_factory() as s:
        assert s.get(Draft, draft_id).state == DraftState.rejected
    assert radar_status(svc.radar, "a") == "new"
    with pytest.raises(InvalidTransition):
        approve(svc, draft_id, Platform.youtube, WHEN)


def test_reschedule_manual_and_refuse_uploaded_youtube(ready):
    svc, draft_id = ready
    manual = approve(svc, draft_id, Platform.tiktok, WHEN)
    yt = approve(svc, draft_id, Platform.youtube, WHEN)
    later = WHEN + timedelta(days=1)
    reschedule(svc, manual.id, later)
    assert _pub(svc, draft_id, Platform.tiktok).scheduled_at == later
    with pytest.raises(InvalidTransition):
        reschedule(svc, yt.id, later)


def test_naive_datetime_is_refused(ready):
    svc, draft_id = ready
    with pytest.raises(ValueError):
        approve(svc, draft_id, Platform.youtube, WHEN.replace(tzinfo=None))


# --- publisher loop --------------------------------------------------------


def test_tick_marks_scheduled_item_published_when_check_says_public(ready):
    svc, draft_id = ready
    approve(svc, draft_id, Platform.youtube, WHEN)
    yt = svc.publishers[Platform.youtube]
    yt.check_result = PublishResult(PubStatus.published, "vid1", "https://y/vid1")
    publisher_tick(svc, WHEN - timedelta(hours=1))  # not due yet: no check
    assert yt.checks == []
    publisher_tick(svc, WHEN + timedelta(minutes=5))
    pub = _pub(svc, draft_id, Platform.youtube)
    assert pub.status == PubStatus.published
    assert pub.published_at == WHEN + timedelta(minutes=5)
    assert radar_status(svc.radar, "a") == "used"


def test_stuck_publishing_fails_without_resubmit(ready):
    svc, draft_id = ready
    _stuck(svc, draft_id, 31, attempts=1)
    publisher_tick(svc, NOW)
    pub = _pub(svc, draft_id, Platform.youtube)
    assert pub.status == PubStatus.failed
    assert "check YouTube Studio before retrying" in pub.last_error
    publisher_tick(svc, NOW + timedelta(hours=2))
    assert svc.publishers[Platform.youtube].submits == []


def test_recent_publishing_is_left_alone_by_tick_but_recovered_at_startup(ready):
    svc, draft_id = ready
    _stuck(svc, draft_id, 5)
    publisher_tick(svc, NOW)
    assert _pub(svc, draft_id, Platform.youtube).status == PubStatus.publishing
    assert recover_publications(svc) == 1
    assert _pub(svc, draft_id, Platform.youtube).status == PubStatus.failed


def test_publishing_with_external_id_is_reconciled_not_resubmitted(ready):
    svc, draft_id = ready
    _stuck(svc, draft_id, 45, external_id="vid1")
    publisher_tick(svc, NOW)
    yt = svc.publishers[Platform.youtube]
    assert _pub(svc, draft_id, Platform.youtube).status == PubStatus.scheduled
    assert yt.checks == ["vid1"] and yt.submits == []


def test_retryable_failures_back_off_60_600_3600_then_fail(ready):
    svc, draft_id = ready
    yt = svc.publishers[Platform.youtube]
    yt.outcomes = [PublishError("503", retryable=True) for _ in range(4)]
    pub = approve(svc, draft_id, Platform.youtube, WHEN)
    assert pub.status == PubStatus.pending
    assert pub.next_attempt_at == NOW + timedelta(seconds=60)
    publisher_tick(svc, NOW + timedelta(seconds=30))  # too early
    assert len(yt.submits) == 1
    t = NOW
    for delay in (60, 600, 3600):
        assert _pub(svc, draft_id, Platform.youtube).next_attempt_at == t + timedelta(seconds=delay)
        t = t + timedelta(seconds=delay)
        publisher_tick(svc, t)
    final = _pub(svc, draft_id, Platform.youtube)
    assert final.status == PubStatus.failed and final.attempts == 4
    assert len(yt.submits) == 4
    publisher_tick(svc, t + timedelta(days=1))
    assert len(yt.submits) == 4


def test_non_retryable_error_fails_immediately(ready):
    svc, draft_id = ready
    svc.publishers[Platform.youtube].outcomes = [PublishError("quota", retryable=False)]
    pub = approve(svc, draft_id, Platform.youtube, WHEN)
    assert pub.status == PubStatus.failed and pub.last_error == "quota"


def test_warnings_are_stored_in_an_event_and_still_succeed(ready):
    svc, draft_id = ready
    svc.publishers[Platform.youtube].outcomes = [
        PublishResult(PubStatus.scheduled, "vid1", "u", warnings=["Thumbnail upload failed"])
    ]
    pub = approve(svc, draft_id, Platform.youtube, WHEN)
    assert pub.status == PubStatus.scheduled
    with svc.session_factory() as s:
        (ev,) = s.scalars(select(Event).where(Event.type == "publish_warnings"))
    assert ev.payload["warnings"] == ["Thumbnail upload failed"]


def test_retry_with_external_id_reconciles_instead_of_submitting(ready):
    svc, draft_id = ready
    yt = svc.publishers[Platform.youtube]
    with svc.session_factory() as s:
        s.add(
            Publication(
                draft_id=draft_id,
                platform=Platform.youtube,
                status=PubStatus.pending,
                external_id="vid1",
                scheduled_at=WHEN,
                next_attempt_at=NOW - timedelta(seconds=1),
            )
        )
        s.commit()
    publisher_tick(svc, NOW)
    assert yt.submits == [] and yt.checks == ["vid1"]
    assert _pub(svc, draft_id, Platform.youtube).status == PubStatus.scheduled


def test_concurrent_double_tap_submits_once(ready):
    svc, draft_id = ready
    results: list[str] = []
    barrier = threading.Barrier(2)

    def tap():
        barrier.wait()
        results.append(approve(svc, draft_id, Platform.youtube, WHEN).id)

    threads = [threading.Thread(target=tap) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(set(results)) == 1
    assert len(svc.publishers[Platform.youtube].submits) == 1


def test_youtube_approve_and_reschedule_refuse_short_lead(ready):
    svc, draft_id = ready
    with pytest.raises(InvalidTransition):
        approve(svc, draft_id, Platform.youtube, NOW + timedelta(minutes=5))
    assert svc.publishers[Platform.youtube].submits == []
    pub = approve(svc, draft_id, Platform.youtube, WHEN)
    with pytest.raises(InvalidTransition):
        reschedule(svc, pub.id, NOW + timedelta(minutes=5))


def test_retry_youtube_with_short_lead_stays_failed_and_does_not_upload(ready):
    from bscode_studio.pipeline.approval import retry_publication

    svc, draft_id = ready
    with svc.session_factory() as s:
        s.add(
            Publication(
                draft_id=draft_id,
                platform=Platform.youtube,
                status=PubStatus.failed,
                scheduled_at=NOW + timedelta(minutes=2),
                last_error="boom",
            )
        )
        s.commit()
        pid = s.scalars(select(Publication)).one().id
    out = retry_publication(svc, pid, NOW)
    assert out.status == PubStatus.failed and "too close" in out.last_error
    assert svc.publishers[Platform.youtube].submits == []


def test_reject_never_overwrites_a_concurrent_claim(ready, monkeypatch):
    from types import SimpleNamespace

    from bscode_studio.pipeline import approval as approval_mod

    svc, draft_id = ready
    _stuck(svc, draft_id, 1)  # DB row is already `publishing`
    stale = SimpleNamespace(
        id=_pub(svc, draft_id, Platform.youtube).id, status=PubStatus.pending, external_id=None
    )
    monkeypatch.setattr(approval_mod, "_publication", lambda *a, **k: stale)
    with pytest.raises(InvalidTransition):
        reject_platform(svc, draft_id, Platform.youtube)
    assert _pub(svc, draft_id, Platform.youtube).status == PubStatus.publishing


def _failed_yt(svc, draft_id, **extra):
    with svc.session_factory() as s:
        pub = Publication(
            draft_id=draft_id,
            platform=Platform.youtube,
            status=PubStatus.failed,
            scheduled_at=NOW - timedelta(hours=1),
            adapter="api",
            last_error="scheduled time too close; pick a later time",
            **extra,
        )
        s.add(pub)
        s.commit()
        return pub.id


def test_reschedule_failed_without_upload_reopens_as_pending(ready):
    svc, draft_id = ready
    pub_id = _failed_yt(svc, draft_id)
    with pytest.raises(InvalidTransition):  # still needs the 15 min YouTube lead
        reschedule(svc, pub_id, NOW + timedelta(minutes=5))
    reschedule(svc, pub_id, WHEN)
    with svc.session_factory() as s:
        pub = s.get(Publication, pub_id)
        assert pub.status == PubStatus.pending and pub.scheduled_at == WHEN
        assert pub.last_error is None and pub.next_attempt_at is None


def test_reschedule_failed_with_external_id_is_refused(ready):
    svc, draft_id = ready
    pub_id = _failed_yt(svc, draft_id, external_id="vid123")
    with pytest.raises(InvalidTransition):
        reschedule(svc, pub_id, WHEN)
    with svc.session_factory() as s:
        assert s.get(Publication, pub_id).status == PubStatus.failed


def test_late_approve_of_decided_youtube_slot_is_idempotent(ready):
    svc, draft_id = ready
    first = approve(svc, draft_id, Platform.youtube, WHEN)
    svc.clock = lambda: WHEN - timedelta(minutes=5)  # slot now inside the 15 min lead
    again = approve(svc, draft_id, Platform.youtube, WHEN)
    assert again.id == first.id


# --- TikTok inbox (status/fetch) -------------------------------------------------------


class FakeTikTokInbox:
    platform = Platform.tiktok
    mode = "api"
    native_schedule = False

    def __init__(self):
        self.checks: list[str] = []
        self.check_result = PublishResult(PubStatus.manual, "ttp:p1")

    def can_resume(self, external_id):
        return external_id.startswith("ttp:")

    def submit(self, ctx):  # pragma: no cover - not used here
        raise AssertionError("inbox items are never resubmitted")

    def check(self, external_id):
        self.checks.append(external_id)
        if isinstance(self.check_result, Exception):
            raise self.check_result
        return self.check_result


def _inbox_pub(svc, draft_id, external_id="ttp:p1"):
    with svc.session_factory() as s:
        s.add(
            Publication(
                draft_id=draft_id,
                platform=Platform.tiktok,
                status=PubStatus.manual,
                adapter="api",
                scheduled_at=NOW,
                external_id=external_id,
            )
        )
        s.commit()


def test_tick_marks_tiktok_inbox_item_published_when_creator_posts(ready):
    svc, draft_id = ready
    tt = FakeTikTokInbox()
    svc.publishers[Platform.tiktok] = tt
    _inbox_pub(svc, draft_id)
    publisher_tick(svc, NOW)
    assert tt.checks == ["ttp:p1"]
    assert _pub(svc, draft_id, Platform.tiktok).status == PubStatus.manual
    publisher_tick(svc, NOW + timedelta(minutes=5))  # spaced: no second call yet
    assert tt.checks == ["ttp:p1"]
    tt.check_result = PublishResult(PubStatus.published, "7400000000000000001")
    publisher_tick(svc, NOW + timedelta(minutes=11))
    pub = _pub(svc, draft_id, Platform.tiktok)
    assert pub.status == PubStatus.published
    assert pub.external_id == "7400000000000000001"
    assert pub.published_at == NOW + timedelta(minutes=11)


def test_tick_ignores_manual_items_without_inbox_id_or_without_api(ready):
    svc, draft_id = ready
    _inbox_pub(svc, draft_id, external_id=None)
    tt = FakeTikTokInbox()
    svc.publishers[Platform.tiktok] = tt
    publisher_tick(svc, NOW)
    assert tt.checks == []
    svc.publishers[Platform.tiktok] = ManualPublisher(Platform.tiktok)
    publisher_tick(svc, NOW)  # manual mode: never calls TikTok


def test_tiktok_inbox_check_error_keeps_item_manual(ready):
    svc, draft_id = ready
    tt = FakeTikTokInbox()
    tt.check_result = PublishError("boom", retryable=True)
    svc.publishers[Platform.tiktok] = tt
    _inbox_pub(svc, draft_id)
    publisher_tick(svc, NOW)
    pub = _pub(svc, draft_id, Platform.tiktok)
    assert pub.status == PubStatus.manual
    assert pub.next_attempt_at == NOW + timedelta(minutes=10)
