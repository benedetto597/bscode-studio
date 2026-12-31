"""Serial job queue: one daemon worker, jobs persisted in the ``jobs`` table."""

from __future__ import annotations

import logging
import queue
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from bscode_studio.db.models import Draft, Job, utcnow
from bscode_studio.db.session import record_event
from bscode_studio.domain.enums import DraftState, JobStatus

log = logging.getLogger(__name__)

ERR_LIMIT = 2000
_STOP = object()


class JobQueue:
    def __init__(
        self, session_factory: sessionmaker[Session], media_dir: Path | None = None
    ) -> None:
        self._sf = session_factory
        self._media = media_dir
        self._q: queue.Queue[object] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    # -- producer ---------------------------------------------------------------
    def submit(self, kind: str, draft_id: str | None, fn: Callable[[], None]) -> str:
        with self._sf() as session:
            job = Job(kind=kind, draft_id=draft_id, status=JobStatus.queued)
            session.add(job)
            session.commit()
            job_id = job.id
        self._q.put((job_id, fn))
        return job_id

    # -- lifecycle --------------------------------------------------------------
    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._loop, name="job-worker", daemon=True)
            self._thread.start()

    def stop(self, timeout: float | None = 10) -> None:
        with self._lock:
            thread = self._thread
            if thread is None:
                return
            self._q.put(_STOP)
        thread.join(timeout)
        with self._lock:
            if not thread.is_alive():
                self._thread = None

    def join(self) -> None:
        """Block until every submitted job has finished (tests, graceful shutdown)."""
        self._q.join()

    def recover(self, authoring_stale_minutes: int = 60) -> int:
        """Startup recovery; call it BEFORE ``start()``/``submit()`` (every queued or running
        job at that point belongs to a dead process).

        Interrupted jobs are failed ("interrupted") and their drafts return to a state the
        panel can act on: a re-render with its voice artifacts on disk goes back to
        ``ready_for_review``, other voice work to ``awaiting_voice``. Drafts left in
        ``authoring`` for ``authoring_stale_minutes`` (a crash mid-batch) become ``failed``
        so regenerate works. Returns the number of interrupted jobs."""
        now = utcnow()
        with self._sf() as session:
            stale = list(
                session.scalars(
                    select(Job).where(Job.status.in_([JobStatus.running, JobStatus.queued]))
                )
            )
            for job in stale:
                job.status = JobStatus.failed
                job.error = "interrupted"
                job.finished_at = now
                draft = session.get(Draft, job.draft_id) if job.draft_id else None
                if draft is None:
                    continue
                state = DraftState(draft.state)
                if state is DraftState.processing_voice:
                    if job.kind in ("rerender", "visual") and self._has_voice_artifacts(draft.id):
                        draft.state = DraftState.ready_for_review
                        draft.error = "re-render interrupted; try again"
                    else:
                        draft.state = DraftState.awaiting_voice
                        draft.error = "interrupted; upload the voice again"
                elif state is DraftState.authoring:
                    draft.state = DraftState.failed
                    draft.error = "interrupted while authoring"
                else:
                    continue
                record_event(session, draft.id, "job_interrupted", {"kind": job.kind})
            session.flush()
            cutoff = now - timedelta(minutes=authoring_stale_minutes)
            for draft in session.scalars(
                select(Draft).where(Draft.state == DraftState.authoring, Draft.updated_at <= cutoff)
            ):
                draft.state = DraftState.failed
                draft.error = "interrupted while authoring"
                record_event(session, draft.id, "job_interrupted", {"kind": "authoring"})
            session.commit()
            return len(stale)

    def _has_voice_artifacts(self, draft_id: str) -> bool:
        if self._media is None:
            return False
        base = self._media / draft_id
        return (base / "voice_clean.wav").is_file() and (base / "alignment.json").is_file()

    # -- worker -----------------------------------------------------------------
    def _loop(self) -> None:
        while True:
            item = self._q.get()
            try:
                if item is _STOP:
                    return
                job_id, fn = item  # type: ignore[misc]
                self._run(job_id, fn)
            except Exception:  # the worker never dies
                log.exception("job worker error")
            finally:
                self._q.task_done()

    def _run(self, job_id: str, fn: Callable[[], None]) -> None:
        self._update(job_id, status=JobStatus.running, started_at=datetime.now(UTC))
        try:
            fn()
        except Exception as exc:
            log.exception("job %s failed", job_id)
            self._update(
                job_id,
                status=JobStatus.failed,
                error=f"{type(exc).__name__}: {exc}"[:ERR_LIMIT],
                finished_at=datetime.now(UTC),
            )
        else:
            self._update(job_id, status=JobStatus.done, progress=100, finished_at=datetime.now(UTC))

    def _update(self, job_id: str, **values: object) -> None:
        try:
            with self._sf() as session:
                session.execute(update(Job).where(Job.id == job_id).values(**values))
                session.commit()
        except Exception:
            log.exception("could not persist job %s state", job_id)
