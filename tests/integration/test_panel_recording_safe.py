"""A finished job reloads the page: never while a take is being recorded or waits to be sent."""

from __future__ import annotations

import pytest
from test_panel_behavior import browser, panel  # noqa: F401 - fixtures

from bscode_studio.db.models import Job
from bscode_studio.domain.enums import JobStatus

pytestmark = pytest.mark.browser

RECORDER = "document.querySelector('[data-recorder]')"
STATES = {
    "recording": (f"{RECORDER}.classList.add('recording')", "classList.remove('recording')"),
    "uploading": (f"{RECORDER}.classList.add('uploading')", "classList.remove('uploading')"),
    "review": (
        f"{RECORDER}.querySelector('[data-rec-review]').hidden = false",
        "querySelector('[data-rec-review]').hidden = true",
    ),
}


@pytest.mark.parametrize("state", STATES)
def test_the_page_waits_for_the_take(panel, browser, state):  # noqa: F811
    base, svc, drafts = panel
    with svc.session_factory() as s:
        job = Job(kind="visual", draft_id=drafts[0], status=JobStatus.running)
        s.add(job)
        s.commit()
        job_id = job.id
    page = browser.new_page()
    page.goto(f"{base}/drafts/{drafts[0]}")
    page.locator(f"#job-{job_id}").wait_for()
    begin, end = STATES[state]
    page.evaluate(f"() => {{ window.__same = true; {begin}; }}")
    with svc.session_factory() as s:
        s.get(Job, job_id).status = JobStatus.done
        s.commit()
    for _ in range(2):
        with page.expect_response(f"**/jobs/{job_id}") as res:
            pass
        assert res.value.headers["hx-refresh"] == "true"
    page.wait_for_timeout(300)
    assert page.evaluate("window.__same") is True
    page.evaluate(f"() => {{ {RECORDER}.{end}; }}")
    page.wait_for_function("() => window.__same === undefined")
