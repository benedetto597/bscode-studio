"""Browser behavior tests for modernized panel interactions (Tasks 13-14)."""

from __future__ import annotations

import json
import socket
import threading
import time

import pytest
import uvicorn
from conftest import NOW
from sqlalchemy import select

from bscode_studio.db.models import Draft
from bscode_studio.doctor import Check
from bscode_studio.domain.enums import DraftState
from bscode_studio.jobs.queue import JobQueue
from bscode_studio.pipeline.batch import run_batch
from bscode_studio.web import app as web_app

pytestmark = pytest.mark.browser


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _make_ready(svc, draft_id: str) -> None:
    beats = [
        {"start": i * 6.0, "end": i * 6.0 + 6.0, "confidence": c, "words": []}
        for i, c in enumerate([0.95, 0.5, 0.9, 0.85, 0.79])
    ]
    alignment = {"words": [], "beats": beats}
    mdir = svc.media_dir(draft_id)
    for name in ("final.mp4", "thumb.png", "captions.es.vtt"):
        (mdir / name).write_bytes(b"x" * 64)
    (mdir / "alignment.json").write_text(json.dumps(alignment), encoding="utf-8")
    with svc.session_factory() as s:
        d = s.get(Draft, draft_id)
        d.state = DraftState.ready_for_review
        d.alignment_json = json.dumps(alignment)
        s.commit()


@pytest.fixture
def panel(make_svc, monkeypatch):
    monkeypatch.setattr(
        web_app,
        "run_checks",
        lambda settings: [Check("ffmpeg", True, "ok"), Check("gh auth", False, "nope", False)],
    )
    svc = make_svc({"a": ["sql", "joins"], "b": ["python", "async"]})
    drafts = run_batch(svc, NOW)
    assert len(drafts) == 2
    _make_ready(svc, drafts[1])
    queue = JobQueue(svc.session_factory, media_dir=svc.settings.media_dir)
    app = web_app.create_app(svc, queue)
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started:
        assert time.monotonic() < deadline, "panel did not start"
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}", svc, drafts
    server.should_exit = True
    thread.join(timeout=10)


@pytest.fixture
def browser():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        b = pw.chromium.launch()
        yield b
        b.close()


def test_tabs_keyboard_navigation_and_roving_tabindex(panel, browser):
    base, _, drafts = panel
    page = browser.new_page()
    page.goto(f"{base}/drafts/{drafts[1]}")
    page.wait_for_load_state("networkidle")

    yt = page.locator("#tab-youtube")
    ig = page.locator("#tab-instagram")
    tt = page.locator("#tab-tiktok")

    yt.focus()
    assert yt.get_attribute("aria-selected") == "true"
    assert yt.get_attribute("tabindex") == "0"
    assert ig.get_attribute("tabindex") == "-1"
    assert page.locator("#pf-youtube").is_visible()
    assert not page.locator("#pf-instagram").is_visible()

    page.keyboard.press("ArrowRight")
    assert page.evaluate("() => document.activeElement.id") == "tab-instagram"
    assert ig.get_attribute("aria-selected") == "true"
    assert ig.get_attribute("tabindex") == "0"
    assert yt.get_attribute("aria-selected") == "false"
    assert yt.get_attribute("tabindex") == "-1"
    assert page.locator("#pf-instagram").is_visible()
    assert not page.locator("#pf-youtube").is_visible()

    page.keyboard.press("End")
    assert page.evaluate("() => document.activeElement.id") == "tab-tiktok"
    assert tt.get_attribute("aria-selected") == "true"
    assert page.locator("#pf-tiktok").is_visible()

    page.keyboard.press("Home")
    assert page.evaluate("() => document.activeElement.id") == "tab-youtube"
    assert yt.get_attribute("aria-selected") == "true"
    assert page.locator("#pf-youtube").is_visible()

    page.keyboard.press("ArrowLeft")
    assert page.evaluate("() => document.activeElement.id") == "tab-tiktok"
    assert tt.get_attribute("aria-selected") == "true"
    assert page.locator("#pf-tiktok").is_visible()


def test_teleprompter_size_persists_across_reload(panel, browser):
    base, _, drafts = panel
    page = browser.new_page()
    page.goto(f"{base}/drafts/{drafts[0]}")
    page.wait_for_load_state("networkidle")

    btn_s = page.locator('button[data-tp-size="s"]')
    btn_m = page.locator('button[data-tp-size="m"]')
    btn_l = page.locator('button[data-tp-size="l"]')

    assert btn_m.get_attribute("aria-pressed") == "true"
    m_size = page.evaluate(
        "() => parseFloat(getComputedStyle(document.querySelector('#teleprompter p')).fontSize)"
    )

    btn_l.click()
    assert btn_l.get_attribute("aria-pressed") == "true"
    assert btn_m.get_attribute("aria-pressed") == "false"
    assert page.evaluate("() => localStorage.getItem('tp-size')") == "l"
    l_size = page.evaluate(
        "() => parseFloat(getComputedStyle(document.querySelector('#teleprompter p')).fontSize)"
    )
    assert l_size > m_size

    page.reload()
    page.wait_for_load_state("networkidle")
    assert page.locator('button[data-tp-size="l"]').get_attribute("aria-pressed") == "true"
    assert page.locator("[data-teleprompter]").get_attribute("data-tp-size") == "l"
    l_after = page.evaluate(
        "() => parseFloat(getComputedStyle(document.querySelector('#teleprompter p')).fontSize)"
    )
    assert l_after == l_size

    btn_s.click()
    page.reload()
    page.wait_for_load_state("networkidle")
    assert page.locator('button[data-tp-size="s"]').get_attribute("aria-pressed") == "true"
    s_size = page.evaluate(
        "() => parseFloat(getComputedStyle(document.querySelector('#teleprompter p')).fontSize)"
    )
    assert s_size < m_size


def test_live_region_announces_nudge_and_text_save(panel, browser):
    base, _, drafts = panel
    page = browser.new_page()
    page.goto(f"{base}/drafts/{drafts[1]}")
    page.wait_for_load_state("networkidle")

    page.locator("#beats .btn-step").first.click()
    page.wait_for_function(
        "() => document.getElementById('live').textContent.includes('Corte actualizado')",
        timeout=4000,
    )

    page.locator('#pf-youtube button[type="submit"]:has-text("Guardar texto")').click()
    page.wait_for_function(
        "() => document.getElementById('live').textContent.includes('Texto guardado')",
        timeout=4000,
    )


def test_delete_dialog_preserves_confirm_eliminar_and_deletes_draft(panel, browser):
    base, svc, drafts = panel
    failed_id = drafts[0]
    with svc.session_factory() as s:
        d = s.get(Draft, failed_id)
        d.state = DraftState.failed
        d.error = "test failure"
        s.commit()

    page = browser.new_page()
    page.goto(f"{base}/")
    page.wait_for_load_state("networkidle")

    page.get_by_role("button", name="Eliminar").click()
    dialog = page.locator("dialog[open]")
    dialog.wait_for(state="visible", timeout=3000)
    with page.expect_response(
        lambda r: f"/drafts/{failed_id}/delete" in r.url and r.status == 200, timeout=5000
    ):
        dialog.get_by_role("button", name="Confirmar").click()

    with svc.session_factory() as s:
        remaining = [d.id for d in s.scalars(select(Draft))]
    assert failed_id not in remaining


def test_polling_stops_when_processing_finishes_in_browser(panel, browser):
    base, svc, drafts = panel
    with svc.session_factory() as s:
        s.get(Draft, drafts[0]).state = DraftState.processing_voice
        s.commit()

    page = browser.new_page()
    page.goto(f"{base}/")
    page.wait_for_load_state("networkidle")
    assert page.locator("#today-list").get_attribute("hx-trigger") == "every 5s"

    with svc.session_factory() as s:
        s.get(Draft, drafts[0]).state = DraftState.awaiting_voice
        s.commit()

    # Wait for the 5s HTMX poll swap to replace #today-list with the non-polling version
    page.wait_for_function(
        "() => !document.getElementById('today-list').hasAttribute('hx-trigger')",
        timeout=9000,
    )


def test_card_entrance_delay_steps_then_stops_growing(panel, browser):
    base, _, _ = panel
    page = browser.new_page()
    page.goto(f"{base}/")
    delays = page.evaluate(
        """() => {
          const card = document.querySelector('.draft-card.stagger');
          return [0, 1, 8, 40].map((i) => {
            card.style.setProperty('--i', i);
            return parseFloat(getComputedStyle(card).animationDelay);
          });
        }"""
    )
    # a long list must not keep its last cards invisible for seconds
    assert delays == pytest.approx([0, 0.05, 0.4, 0.4])
