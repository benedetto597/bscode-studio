"""Serial job queue persisted in the jobs table."""

from __future__ import annotations

import time

import pytest
from sqlalchemy import select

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


def _job(sf, job_id):
    with sf() as s:
        return s.get(Job, job_id)


def _boom():
    raise RuntimeError("kaput")


def test_jobs_run_serially(sf):
    spans: list[tuple[float, float]] = []

    def work():
        start = time.monotonic()
        time.sleep(0.15)
        spans.append((start, time.monotonic()))

    q = JobQueue(sf)
    q.start()
    ids = [q.submit("voice", None, work), q.submit("voice", None, work)]
    q.join()
    q.stop()
    assert len(spans) == 2
    assert spans[0][1] <= spans[1][0]
    assert [_job(sf, i).status for i in ids] == [JobStatus.done, JobStatus.done]
    assert _job(sf, ids[0]).progress == 100


def test_exception_marks_job_failed_and_worker_survives(sf):
    q = JobQueue(sf)
    q.start()
    bad = q.submit("voice", None, _boom)
    ran: list[int] = []
    good = q.submit("voice", None, lambda: ran.append(1))
    q.join()
    q.stop()
    assert _job(sf, bad).status == JobStatus.failed
    assert "kaput" in _job(sf, bad).error
    assert ran == [1]
    assert _job(sf, good).status == JobStatus.done


def test_recover_fails_running_jobs_and_releases_drafts(sf):
    with sf() as s:
        d = Draft(
            idea_id="i",
            idea_source="radar",
            content_line="educacion",
            state=DraftState.processing_voice,
        )
        s.add(d)
        s.flush()
        running = Job(kind="voice", draft_id=d.id, status=JobStatus.running)
        done = Job(kind="voice", draft_id=d.id, status=JobStatus.done)
        s.add_all([running, done])
        s.commit()
        draft_id, running_id, done_id = d.id, running.id, done.id
    assert JobQueue(sf).recover() == 1
    with sf() as s:
        assert s.get(Job, running_id).status == JobStatus.failed
        assert s.get(Job, running_id).error == "interrupted"
        assert s.get(Job, done_id).status == JobStatus.done
        draft = s.get(Draft, draft_id)
        assert draft.state == DraftState.awaiting_voice
        assert "interrupted" in draft.error
        assert not list(s.scalars(select(Job).where(Job.status == JobStatus.running)))
