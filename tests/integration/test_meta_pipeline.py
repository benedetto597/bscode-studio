"""Loop-scheduled (Meta) publishing: approve defers, checkpoints, resume, recovery.

Fake publishers only, no network. The fakes mimic the Instagram/Facebook contract:
``native_schedule = False`` and resumable ids prefixed ``igc:`` / ``fbv:``.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from conftest import NOW
from sqlalchemy import select, update

from bscode_studio.db.models import Draft, Event, Publication
from bscode_studio.domain.enums import DraftState, Platform, PubStatus
from bscode_studio.jobs.publisher_loop import publisher_tick, recover_publications
from bscode_studio.pipeline.approval import (
    apply_result,
    approve,
    claim_publication,
    reschedule,
    retry_publication,
)
from bscode_studio.pipeline.batch import run_batch
from bscode_studio.publish.base import PublishError, PublishResult

WHEN = NOW + timedelta(hours=2)


class FakeMeta:
    mode = "api"
    native_schedule = False

    def __init__(self, platform: Platform, prefixes: tuple[str, ...]) -> None:
        self.platform = platform
        self.prefixes = prefixes
        self.submits: list = []
        self.resume_ids: list[str | None] = []
        self.checks: list[str] = []
        self.script: list = []  # per submit: callable(ctx) | Exception | PublishResult

    def can_resume(self, external_id: str) -> bool:
        return external_id.startswith(self.prefixes)

    def submit(self, ctx):
        self.submits.append(ctx)
        self.resume_ids.append(ctx.resume_id)
        step = self.script.pop(0) if self.script else None
        if callable(step):
            return step(ctx)
        if isinstance(step, Exception):
            raise step
        return step or PublishResult(PubStatus.published, "media1", "https://ig/p/1")

    def check(self, external_id):
        self.checks.append(external_id)
        return PublishResult(PubStatus.published, external_id, "https://ig/p/1")


@pytest.fixture
def ready(make_svc):
    svc = make_svc({"a": ["sql"]})
    (draft_id,) = run_batch(svc, NOW)
    mdir = svc.media_dir(draft_id)
    for name in ("final.mp4", "thumb.png", "captions.es.srt", "captions.en.srt"):
        (mdir / name).write_bytes(b"x")
    with svc.session_factory() as s:
        s.get(Draft, draft_id).state = DraftState.ready_for_review
        s.commit()
    ig = FakeMeta(Platform.instagram, ("igc:", "igp:"))
    fb = FakeMeta(Platform.facebook, ("fbv:", "fbf:"))
    svc.publishers[Platform.instagram] = ig
    svc.publishers[Platform.facebook] = fb
    return svc, draft_id, ig, fb


def _pub(svc, draft_id, platform):
    with svc.session_factory() as s:
        return s.scalars(
            select(Publication).where(
                Publication.draft_id == draft_id, Publication.platform == platform
            )
        ).first()


def _naive(dt):
    return dt.replace(tzinfo=None) if dt is not None else None


def _insert(svc, draft_id, platform, status, **extra):
    with svc.session_factory() as s:
        pub = Publication(
            draft_id=draft_id, platform=platform, status=status, scheduled_at=WHEN, **extra
        )
        s.add(pub)
        s.commit()
        return pub.id


def test_approve_defers_to_the_loop_without_submitting(ready):
    svc, draft_id, ig, _ = ready
    pub = approve(svc, draft_id, Platform.instagram, WHEN)
    assert pub.status == PubStatus.pending
    assert _naive(pub.next_attempt_at) == _naive(WHEN)
    assert ig.submits == []
    assert svc.examples.published == []  # nothing runs in the request


def test_tick_before_due_does_not_submit(ready):
    svc, draft_id, ig, _ = ready
    approve(svc, draft_id, Platform.instagram, WHEN)
    publisher_tick(svc, WHEN - timedelta(minutes=1))
    assert ig.submits == []


def test_tick_at_due_time_submits_once_and_publishes(ready):
    svc, draft_id, ig, _ = ready
    approve(svc, draft_id, Platform.instagram, WHEN)
    publisher_tick(svc, WHEN)
    assert len(ig.submits) == 1
    pub = _pub(svc, draft_id, Platform.instagram)
    assert pub.status == PubStatus.published and pub.external_id == "media1"
    assert ig.submits[0].resume_id is None and ig.submits[0].checkpoint is not None


def test_tick_after_laptop_slept_submits_once(ready):
    svc, draft_id, ig, _ = ready
    approve(svc, draft_id, Platform.instagram, WHEN)
    publisher_tick(svc, NOW + timedelta(hours=5))
    publisher_tick(svc, NOW + timedelta(hours=5, minutes=10))
    assert len(ig.submits) == 1
    assert _pub(svc, draft_id, Platform.instagram).status == PubStatus.published


def test_double_tick_and_double_claim_submit_once(ready):
    svc, draft_id, ig, _ = ready
    pub = approve(svc, draft_id, Platform.instagram, WHEN)
    assert [
        bool(claim_publication(svc, pub.id, WHEN)),
        bool(claim_publication(svc, pub.id, WHEN)),
    ] == [True, False]
    with svc.session_factory() as s:  # undo the manual claim, then double tick
        s.execute(
            update(Publication)
            .where(Publication.id == pub.id)
            .values(status=PubStatus.pending, next_attempt_at=WHEN)
        )
        s.commit()
    publisher_tick(svc, WHEN)
    publisher_tick(svc, WHEN)
    assert len(ig.submits) == 1


def test_checkpoint_then_retryable_error_resumes_and_publishes_once(ready):
    svc, draft_id, ig, _ = ready

    def first(ctx):
        ctx.checkpoint("igc:X")
        raise PublishError("transient", retryable=True)

    ig.script = [first]
    approve(svc, draft_id, Platform.instagram, WHEN)
    publisher_tick(svc, WHEN)
    row = _pub(svc, draft_id, Platform.instagram)
    assert row.status == PubStatus.pending and row.external_id == "igc:X"
    publisher_tick(svc, WHEN + timedelta(seconds=30))  # backoff not elapsed
    assert len(ig.submits) == 1
    publisher_tick(svc, WHEN + timedelta(seconds=61))
    assert ig.resume_ids == [None, "igc:X"]
    row = _pub(svc, draft_id, Platform.instagram)
    assert row.status == PubStatus.published and row.external_id == "media1"
    assert ig.checks == []


def test_checkpoint_is_visible_while_submit_is_running(ready):
    svc, draft_id, ig, _ = ready
    seen = {}

    def step(ctx):
        ctx.checkpoint("igc:Z")
        seen["row"] = _pub(svc, draft_id, Platform.instagram).external_id
        return PublishResult(PubStatus.published, "media9", "u")

    ig.script = [step]
    approve(svc, draft_id, Platform.instagram, WHEN)
    publisher_tick(svc, WHEN)
    assert seen["row"] == "igc:Z"


def test_checkpoint_raises_when_row_is_no_longer_publishing(ready):
    svc, draft_id, ig, _ = ready
    pub = approve(svc, draft_id, Platform.instagram, WHEN)
    errors = []

    def step(ctx):
        with svc.session_factory() as s:
            s.execute(
                update(Publication).where(Publication.id == pub.id).values(status=PubStatus.failed)
            )
            s.commit()
        try:
            ctx.checkpoint("igc:late")
        except RuntimeError as exc:
            errors.append(exc)
            raise
        return PublishResult(PubStatus.published, "x", "u")

    ig.script = [step]
    publisher_tick(svc, WHEN)
    assert len(errors) == 1
    assert _pub(svc, draft_id, Platform.instagram).external_id is None


def test_crash_with_resumable_id_requeues_and_resumes(ready):
    svc, draft_id, _, fb = ready
    pub_id = _insert(
        svc, draft_id, Platform.facebook, PubStatus.publishing, external_id="fbv:Y", attempts=1
    )
    assert recover_publications(svc) == 1
    with svc.session_factory() as s:
        row = s.get(Publication, pub_id)
        assert row.status == PubStatus.pending and row.external_id == "fbv:Y"
        assert _naive(row.next_attempt_at) == _naive(NOW)
    publisher_tick(svc, NOW)
    assert fb.resume_ids == ["fbv:Y"]
    with svc.session_factory() as s:
        assert s.get(Publication, pub_id).status == PubStatus.published


def test_crash_without_external_id_still_fails(ready):
    svc, draft_id, ig, _ = ready
    pub_id = _insert(svc, draft_id, Platform.instagram, PubStatus.publishing, attempts=1)
    recover_publications(svc)
    with svc.session_factory() as s:
        assert s.get(Publication, pub_id).status == PubStatus.failed
    assert ig.submits == []


def test_crash_with_published_style_id_reconciles_via_check(ready):
    svc, draft_id, ig, _ = ready
    pub_id = _insert(
        svc, draft_id, Platform.instagram, PubStatus.publishing, external_id="17900", attempts=1
    )
    recover_publications(svc)
    assert ig.checks == ["17900"] and ig.submits == []
    with svc.session_factory() as s:
        assert s.get(Publication, pub_id).status == PubStatus.published


def test_clear_resume_drops_external_id_and_fails_non_retryable(ready):
    svc, draft_id, ig, _ = ready
    pub = approve(svc, draft_id, Platform.instagram, WHEN)
    with svc.session_factory() as s:
        s.execute(update(Publication).where(Publication.id == pub.id).values(external_id="igc:D"))
        s.commit()
    ig.script = [PublishError("container expired", retryable=True, clear_resume=True)]
    publisher_tick(svc, WHEN)
    row = _pub(svc, draft_id, Platform.instagram)
    assert row.status == PubStatus.failed
    assert row.external_id is None
    assert row.last_error == "container expired"
    assert row.next_attempt_at is None
    publisher_tick(svc, WHEN + timedelta(hours=3))  # failed rows are not picked up
    assert len(ig.submits) == 1
    retry_publication(svc, pub.id, WHEN + timedelta(hours=3))
    assert ig.resume_ids == ["igc:D", None]  # fresh start
    assert _pub(svc, draft_id, Platform.instagram).status == PubStatus.published


def test_retry_failed_row_with_resumable_id_resumes(ready):
    svc, draft_id, ig, _ = ready
    pub_id = _insert(
        svc, draft_id, Platform.instagram, PubStatus.failed, external_id="igp:C", attempts=2
    )
    retry_publication(svc, pub_id, WHEN)
    assert ig.resume_ids == ["igp:C"] and ig.checks == []
    with svc.session_factory() as s:
        assert s.get(Publication, pub_id).status == PubStatus.published


def test_retry_failed_row_with_published_style_id_reconciles(ready):
    svc, draft_id, ig, _ = ready
    pub_id = _insert(
        svc, draft_id, Platform.instagram, PubStatus.failed, external_id="17900", attempts=2
    )
    retry_publication(svc, pub_id, NOW)  # before the slot: reconcile ignores it
    assert ig.checks == ["17900"] and ig.submits == []


def test_retry_before_slot_waits_for_the_loop(ready):
    svc, draft_id, ig, _ = ready
    pub_id = _insert(svc, draft_id, Platform.instagram, PubStatus.failed, attempts=1)
    retry_publication(svc, pub_id, NOW)
    assert ig.submits == []
    with svc.session_factory() as s:
        assert s.get(Publication, pub_id).status == PubStatus.pending
    publisher_tick(svc, WHEN)
    assert len(ig.submits) == 1


def test_youtube_external_id_is_never_resubmitted(ready):
    svc, draft_id, _, _ = ready
    yt = svc.publishers[Platform.youtube]
    pending = _insert(
        svc, draft_id, Platform.youtube, PubStatus.pending, external_id="vid1", attempts=1
    )
    publisher_tick(svc, WHEN)
    assert yt.submits == [] and set(yt.checks) == {"vid1"}  # tick may also re-check scheduled
    with svc.session_factory() as s:
        assert s.get(Publication, pending).status == PubStatus.scheduled


def test_youtube_stuck_with_external_id_is_checked_not_requeued(ready):
    svc, draft_id, _, _ = ready
    yt = svc.publishers[Platform.youtube]
    pub_id = _insert(
        svc, draft_id, Platform.youtube, PubStatus.publishing, external_id="vid1", attempts=1
    )
    recover_publications(svc)
    assert yt.submits == [] and yt.checks == ["vid1"]
    with svc.session_factory() as s:
        assert s.get(Publication, pub_id).status == PubStatus.scheduled


def test_youtube_approve_still_submits_in_the_request(ready):
    svc, draft_id, _, _ = ready
    pub = approve(svc, draft_id, Platform.youtube, NOW + timedelta(hours=6))
    assert pub.status == PubStatus.scheduled and pub.external_id == "vid1"
    assert len(svc.publishers[Platform.youtube].submits) == 1


def test_manual_approve_is_unchanged(ready):
    svc, draft_id, _, _ = ready
    pub = approve(svc, draft_id, Platform.tiktok, WHEN)
    assert pub.status == PubStatus.manual and pub.adapter == "manual"
    assert pub.next_attempt_at is None


# --- fix round 1: fence concurrent submits -----------------------------------


def _during_submit_tick(svc, ig, later):
    """Script step: checkpoint, then run a periodic tick from inside the running submit."""
    seen = {}

    def step(ctx):
        ctx.checkpoint("igc:A")
        publisher_tick(svc, later)
        seen["after_tick"] = True
        return PublishResult(PubStatus.published, "media1", "u")

    return step, seen


def test_tick_inside_running_submit_never_requeues_it(ready):
    svc, draft_id, ig, _ = ready
    step, seen = _during_submit_tick(svc, ig, WHEN + timedelta(minutes=31))
    ig.script = [step]
    approve(svc, draft_id, Platform.instagram, WHEN)
    publisher_tick(svc, WHEN)
    assert seen == {"after_tick": True}
    assert len(ig.submits) == 1  # in-flight registry: no second concurrent submit
    row = _pub(svc, draft_id, Platform.instagram)
    assert row.status == PubStatus.published and row.external_id == "media1"


def test_superseded_attempt_is_fenced_when_registry_is_bypassed(ready, monkeypatch):
    import bscode_studio.jobs.publisher_loop as loop

    monkeypatch.setattr(loop, "is_inflight", lambda pub_id: False)
    svc, draft_id, ig, _ = ready
    late = {}

    def outer(ctx):
        ctx.checkpoint("igc:A")
        publisher_tick(svc, WHEN + timedelta(minutes=31))  # requeues + runs attempt 2 inline
        with pytest.raises(RuntimeError):
            ctx.checkpoint("igc:B")  # superseded: checkpoint must refuse
        late["row"] = _pub(svc, draft_id, Platform.instagram)
        raise PublishError("late failure", retryable=False)  # must not touch the winner

    ig.script = [outer, PublishResult(PubStatus.published, "media2", "u2")]
    approve(svc, draft_id, Platform.instagram, WHEN)
    publisher_tick(svc, WHEN)
    assert ig.resume_ids == [None, "igc:A"]
    row = _pub(svc, draft_id, Platform.instagram)
    assert row.status == PubStatus.published and row.external_id == "media2"
    assert row.last_error is None


def test_superseded_published_result_is_never_lost(ready):
    svc, draft_id, _, _ = ready
    pub_id = _insert(
        svc, draft_id, Platform.instagram, PubStatus.pending, claim_token=2, attempts=1
    )
    stale = PublishResult(PubStatus.scheduled, "igc:Q", None)
    assert apply_result(svc, pub_id, stale, WHEN, token=1) is False  # dropped
    with svc.session_factory() as s:
        assert s.get(Publication, pub_id).external_id is None
    live = PublishResult(PubStatus.published, "media7", "https://ig/p/7")
    apply_result(svc, pub_id, live, WHEN, token=1)
    with svc.session_factory() as s:
        row = s.get(Publication, pub_id)
        assert row.status == PubStatus.published
        assert row.external_id == "media7" and row.url == "https://ig/p/7"
        kinds = [e.type for e in s.scalars(select(Event))]
        assert "publish_superseded" in kinds


def test_requeue_does_not_consume_retry_budget_and_token_keeps_growing(ready):
    svc, draft_id, _, fb = ready
    pub_id = _insert(
        svc,
        draft_id,
        Platform.facebook,
        PubStatus.publishing,
        external_id="fbv:Y",
        attempts=2,
        claim_token=5,
    )
    recover_publications(svc)
    with svc.session_factory() as s:
        row = s.get(Publication, pub_id)
        assert row.status == PubStatus.pending and row.attempts == 1
    publisher_tick(svc, NOW)
    with svc.session_factory() as s:
        row = s.get(Publication, pub_id)
        assert row.attempts == 2 and row.claim_token == 6


def test_reschedule_failed_row_with_resumable_id_keeps_the_id(ready):
    svc, draft_id, ig, _ = ready
    pub_id = _insert(
        svc, draft_id, Platform.instagram, PubStatus.failed, external_id="igc:K", attempts=1
    )
    later = WHEN + timedelta(days=1)
    reschedule(svc, pub_id, later)
    with svc.session_factory() as s:
        row = s.get(Publication, pub_id)
        assert row.status == PubStatus.pending and row.external_id == "igc:K"
        assert _naive(row.next_attempt_at) == _naive(later)
    publisher_tick(svc, later)
    assert ig.resume_ids == ["igc:K"]


def test_auth_error_marks_meta_token_revoked_without_leaking(ready, caplog):
    from bscode_studio.publish.meta_auth import MetaToken, load_meta_token, save_meta_token
    from bscode_studio.publish.meta_graph import MetaAuthError

    svc, draft_id, ig, _ = ready
    secrets = svc.settings.secrets_dir
    save_meta_token(secrets, MetaToken("1", "BSCode", "page-tok-SECRET", "2", "bscode.dev", None))
    ig.script = [MetaAuthError()]
    approve(svc, draft_id, Platform.instagram, WHEN)
    publisher_tick(svc, WHEN)
    tok = load_meta_token(secrets)
    assert tok.revoked_at is not None
    assert tok.page_token == "page-tok-SECRET" and tok.ig_username == "bscode.dev"
    assert "page-tok-SECRET" not in caplog.text
    assert _pub(svc, draft_id, Platform.instagram).status == PubStatus.failed


def test_a_rejection_that_arrives_after_reconnecting_keeps_the_new_token(ready):
    from bscode_studio.publish.meta_auth import MetaToken, load_meta_token, save_meta_token
    from bscode_studio.publish.meta_graph import MetaAuthError
    from bscode_studio.publish.token_store import token_id

    svc, draft_id, ig, _ = ready
    secrets = svc.settings.secrets_dir
    save_meta_token(secrets, MetaToken("1", "BSCode", "new-tok", "2", "bscode.dev", None))
    ig.script = [MetaAuthError(rejected=token_id("old-tok"))]
    approve(svc, draft_id, Platform.instagram, WHEN)
    publisher_tick(svc, WHEN)
    assert load_meta_token(secrets).revoked_at is None
    assert _pub(svc, draft_id, Platform.instagram).status == PubStatus.failed
