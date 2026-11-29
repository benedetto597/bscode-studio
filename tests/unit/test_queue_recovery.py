"""JobQueue.recover: authoring strandings and interrupted re-renders."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from bscode_studio.db.models import Draft, Job
from bscode_studio.db.session import make_engine, migrate, session_factory
from bscode_studio.domain.enums import DraftState, JobStatus
from bscode_studio.jobs.queue import JobQueue


@pytest.fixture
def sf(tmp_path):
    engine = make_engine(tmp_path / "studio.db")
    migrate(engine)
    yield session_factory(engine)
    engine.dispose()


def _draft(sf, state, minutes_old=0):
    when = datetime.now(UTC) - timedelta(minutes=minutes_old)
    with sf() as s:
        d = Draft(
            idea_id="i",
            idea_source="radar",
            content_line="educacion",
            state=state,
            created_at=when,
            updated_at=when,
        )
        s.add(d)
        s.commit()
        return d.id


def test_recover_fails_stale_authoring_drafts_without_a_job(sf):
    stale = _draft(sf, DraftState.authoring, 120)
    fresh = _draft(sf, DraftState.authoring, 5)
    assert JobQueue(sf).recover() == 0
    with sf() as s:
        assert s.get(Draft, stale).state == DraftState.failed
        assert s.get(Draft, stale).error == "interrupted while authoring"
        assert s.get(Draft, fresh).state == DraftState.authoring


def test_recover_interrupted_rerender_goes_back_to_ready_for_review(sf, tmp_path):
    d1 = _draft(sf, DraftState.processing_voice)
    d2 = _draft(sf, DraftState.processing_voice)
    with sf() as s:
        s.add_all([Job(kind="rerender", draft_id=d, status=JobStatus.running) for d in (d1, d2)])
        s.commit()
    (tmp_path / d1).mkdir()
    (tmp_path / d1 / "voice_clean.wav").write_bytes(b"x")
    (tmp_path / d1 / "alignment.json").write_text("{}")
    JobQueue(sf, media_dir=tmp_path).recover()
    with sf() as s:
        assert s.get(Draft, d1).state == DraftState.ready_for_review
        assert s.get(Draft, d2).state == DraftState.awaiting_voice
