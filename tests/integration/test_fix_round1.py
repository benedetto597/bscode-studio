"""Fix round 1: duplicate-upload and stranded-draft guards."""

from __future__ import annotations

from datetime import timedelta

import pytest
from conftest import NOW
from sqlalchemy import select
from test_approval import WHEN, _pub, ready  # noqa: F401  (ready is a fixture)

from bscode_studio.db.models import Draft, Event, Publication
from bscode_studio.domain.enums import DraftState, Platform, PubStatus
from bscode_studio.domain.states import InvalidTransition
from bscode_studio.jobs.publisher_loop import publisher_tick
from bscode_studio.pipeline.approval import (
    _fail,
    apply_result,
    approve,
    reject_platform,
    retry_publication,
)
from bscode_studio.pipeline.batch import regenerate
from bscode_studio.pipeline.voice_job import process_voice, rerender_with_timings
from bscode_studio.publish.base import PublishError, PublishResult


def _add_pub(svc, draft_id, status, platform=Platform.youtube, **extra):
    with svc.session_factory() as s:
        p = Publication(
            draft_id=draft_id, platform=platform, status=status, scheduled_at=WHEN, **extra
        )
        s.add(p)
        s.commit()
        return p.id


def _count(svc, type_):
    with svc.session_factory() as s:
        return len(list(s.scalars(select(Event).where(Event.type == type_))))


@pytest.mark.parametrize(
    "status", [PubStatus.pending, PubStatus.publishing, PubStatus.scheduled, PubStatus.published]
)
def test_voice_and_rerender_blocked_while_publication_is_live(ready, tmp_path, status):  # noqa: F811
    svc, draft_id = ready
    _add_pub(svc, draft_id, status)
    with pytest.raises(InvalidTransition):
        process_voice(svc, draft_id, tmp_path / "x.wav")
    with pytest.raises(InvalidTransition):
        rerender_with_timings(svc, draft_id, [])
    with svc.session_factory() as s:
        assert s.get(Draft, draft_id).state == DraftState.ready_for_review


def test_voice_blocked_when_failed_publication_has_external_id(ready, tmp_path):  # noqa: F811
    svc, draft_id = ready
    _add_pub(svc, draft_id, PubStatus.failed, external_id="vid1")
    with pytest.raises(InvalidTransition):
        process_voice(svc, draft_id, tmp_path / "x.wav")


def test_generic_voice_failure_returns_to_awaiting_voice_with_error(ready, tmp_path):  # noqa: F811
    svc, draft_id = ready
    with pytest.raises(FileNotFoundError):
        process_voice(svc, draft_id, tmp_path / "missing.wav")
    with svc.session_factory() as s:
        d = s.get(Draft, draft_id)
        assert d.state == DraftState.awaiting_voice
        assert "voice processing failed" in d.error


def test_regenerate_blocked_once_scheduled(ready):  # noqa: F811
    svc, draft_id = ready
    approve(svc, draft_id, Platform.youtube, WHEN)
    with pytest.raises(InvalidTransition):
        regenerate(svc, draft_id, "again")
    with svc.session_factory() as s:
        assert s.get(Draft, draft_id).state == DraftState.ready_for_review


def test_regenerate_and_reject_blocked_when_failed_pub_has_external_id(ready):  # noqa: F811
    svc, draft_id = ready
    _add_pub(svc, draft_id, PubStatus.failed, external_id="vid1")
    with pytest.raises(InvalidTransition):
        regenerate(svc, draft_id, "again")
    with pytest.raises(InvalidTransition):
        reject_platform(svc, draft_id, Platform.youtube)
    assert _pub(svc, draft_id, Platform.youtube) is not None


def test_late_success_after_stuck_failure_keeps_external_id_and_never_resubmits(ready):  # noqa: F811
    svc, draft_id = ready
    pub_id = _add_pub(svc, draft_id, PubStatus.publishing, updated_at=NOW - timedelta(minutes=45))
    publisher_tick(svc, NOW)
    assert _pub(svc, draft_id, Platform.youtube).status == PubStatus.failed
    apply_result(svc, pub_id, PublishResult(PubStatus.scheduled, "late1", "u"), NOW)
    pub = _pub(svc, draft_id, Platform.youtube)
    assert pub.status == PubStatus.failed and pub.external_id == "late1"
    yt = svc.publishers[Platform.youtube]
    out = retry_publication(svc, pub_id, NOW)
    assert out.status == PubStatus.scheduled
    assert yt.submits == [] and yt.checks == ["late1"]


def test_fail_after_fail_stuck_is_a_noop(ready):  # noqa: F811
    svc, draft_id = ready
    pub_id = _add_pub(svc, draft_id, PubStatus.publishing, updated_at=NOW - timedelta(minutes=45))
    publisher_tick(svc, NOW)
    _fail(svc, pub_id, "late error", True, NOW)  # must not raise
    pub = _pub(svc, draft_id, Platform.youtube)
    assert pub.status == PubStatus.failed
    assert "check YouTube Studio" in pub.last_error


def test_reject_then_approve_same_platform(ready):  # noqa: F811
    svc, draft_id = ready
    reject_platform(svc, draft_id, Platform.tiktok)
    pub = approve(svc, draft_id, Platform.tiktok, WHEN)
    assert pub.status == PubStatus.manual


def test_retry_publication_after_example_failure(ready):  # noqa: F811
    svc, draft_id = ready
    svc.examples.fail = RuntimeError("push rejected")
    pub = approve(svc, draft_id, Platform.youtube, WHEN)
    assert pub.status == PubStatus.failed
    svc.examples.fail = None
    out = retry_publication(svc, pub.id, NOW)
    assert out.status == PubStatus.scheduled
    assert len(svc.publishers[Platform.youtube].submits) == 1
    assert retry_publication(svc, pub.id, NOW).status == PubStatus.scheduled  # guarded no-op


def test_locked_private_is_checked_with_backoff_and_logs_once(ready):  # noqa: F811
    svc, draft_id = ready
    yt = svc.publishers[Platform.youtube]
    yt.check_result = PublishResult(PubStatus.scheduled, "vid1", "u", locked_private=True)
    approve(svc, draft_id, Platform.youtube, WHEN)
    t = WHEN + timedelta(minutes=1)
    for i in range(5):
        publisher_tick(svc, t + timedelta(minutes=i))
    assert len(yt.checks) == 1
    publisher_tick(svc, t + timedelta(minutes=11))
    assert len(yt.checks) == 2
    publisher_tick(svc, t + timedelta(minutes=12))
    assert len(yt.checks) == 2
    assert _count(svc, "publish_result") == 2  # submit + first locked-private check only


def test_check_errors_back_off_and_note_once(ready):  # noqa: F811
    svc, draft_id = ready
    yt = svc.publishers[Platform.youtube]
    approve(svc, draft_id, Platform.youtube, WHEN)
    calls = []

    def boom(_):
        calls.append(1)
        raise PublishError("not found")

    yt.check = boom
    for i in range(5):
        publisher_tick(svc, WHEN + timedelta(minutes=1 + i))
    assert len(calls) == 1
    assert _count(svc, "publish_check_failed") == 1
