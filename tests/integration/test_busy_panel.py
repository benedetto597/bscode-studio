"""``GET /busy``: what the panel is working on, so that a restart does not cut it short."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from bscode_studio.db.models import Job
from bscode_studio.domain.enums import JobStatus
from bscode_studio.jobs.queue import JobQueue
from bscode_studio.web import app as web_app
from bscode_studio.web import pin as pin_mod

BASE = "http://127.0.0.1"


@pytest.fixture
def panel(make_svc):
    """The panel and its queue, which does not start: what is sent to it stays waiting."""
    svc = make_svc({"a": ["sql"]})
    queue = JobQueue(svc.session_factory)
    app = web_app.create_app(svc, queue, io_queue=JobQueue(svc.session_factory))
    return svc, queue, TestClient(app, base_url=BASE)


def test_says_what_is_waiting_or_running_and_forgets_what_ended(panel):
    svc, queue, client = panel
    assert client.get("/busy").json() == {"busy": []}
    jobs = [queue.submit(kind, None, lambda: None) for kind in ("voice", "art", "publish", "art")]
    states = (JobStatus.running, JobStatus.queued, JobStatus.done, JobStatus.failed)
    with svc.session_factory() as s:
        for job_id, status in zip(jobs, states, strict=True):
            s.execute(update(Job).where(Job.id == job_id).values(status=status))
        s.commit()
    assert client.get("/busy").json() == {"busy": ["voice", "art"]}


def test_the_restart_script_can_ask_without_the_pin(panel):
    svc, _, client = panel
    pin_mod.set_pin(svc.settings.secrets_dir, "493817")
    assert client.get("/busy").json() == {"busy": []}
