"""Panel accessibility in a real browser: axe-core, keyboard paths and reduced motion.

Acceptance tests for the panel modernization (spec §9). Protected: do not edit.
"""

from __future__ import annotations

import json
import socket
import threading
import time
from pathlib import Path

import pytest
import uvicorn
from ai_support import add_picture, mark_ai
from conftest import NOW
from learning_support import publish_history

from bscode_studio.db.models import Draft
from bscode_studio.doctor import Check
from bscode_studio.domain.enums import DraftState
from bscode_studio.jobs.queue import JobQueue
from bscode_studio.pipeline.batch import run_batch
from bscode_studio.web import app as web_app

pytestmark = pytest.mark.browser

AXE = Path(__file__).resolve().parents[1] / "assets" / "axe-core" / "axe.min.js"
BLOCKING = ("serious", "critical")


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
    mark_ai(svc, drafts[1], "gemini", "huggingface")  # its card "Escenas con IA"
    add_picture(svc, drafts[1])
    with svc.session_factory() as s:  # results to fill /aprendizaje, the hints and the tips
        publish_history(s)
        s.commit()
    queue = JobQueue(svc.session_factory, media_dir=svc.settings.media_dir)  # never started
    app = web_app.create_app(svc, queue)
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started:
        assert time.monotonic() < deadline, "panel did not start"
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}", drafts
    server.should_exit = True
    thread.join(timeout=10)


@pytest.fixture
def browser():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        b = pw.chromium.launch()
        yield b
        b.close()


def _pages(base: str, drafts: list[str]) -> list[str]:
    return [
        f"{base}/",
        *(f"{base}/create{path}" for path in ("", "/ai", "/art", "/lyrics", "/idea")),
        f"{base}/drafts/{drafts[0]}",  # awaiting voice
        *(f"{base}/drafts/{drafts[1]}?paso={s}" for s in ("grabar", "revisar", "publicar")),
        f"{base}/publications",
        f"{base}/aprendizaje",
        f"{base}/status",
    ]


def _axe(page) -> list[dict]:
    page.evaluate(AXE.read_text(encoding="utf-8"))  # the panel policy blocks injected script tags
    result = page.evaluate("async () => await axe.run(document, {resultTypes: ['violations']})")
    return [
        {"id": v["id"], "impact": v["impact"], "nodes": len(v["nodes"])}
        for v in result["violations"]
        if v["impact"] in BLOCKING
    ]


def test_axe_no_serious_or_critical(panel, browser):
    base, drafts = panel
    page = browser.new_page(viewport={"width": 412, "height": 915})  # phone (S23-ish)
    found = {}
    for url in _pages(base, drafts):
        page.goto(url)
        page.wait_for_load_state("networkidle")
        bad = _axe(page)
        if bad:
            found[url] = bad
    assert found == {}


def test_axe_desktop_width(panel, browser):
    base, drafts = panel
    page = browser.new_page(viewport={"width": 1280, "height": 800})
    for path in ("/", "/create", "/publications", "/status", f"/drafts/{drafts[1]}?paso=publicar"):
        page.goto(base + path)
        page.wait_for_load_state("networkidle")
        assert _axe(page) == [], path


def test_every_page_has_landmarks_and_one_h1(panel, browser):
    base, drafts = panel
    page = browser.new_page()
    for url in _pages(base, drafts):
        page.goto(url)
        assert page.locator("main#main").count() == 1, url
        assert page.locator("h1").count() == 1, url
        assert page.locator("nav").count() >= 1, url
        assert page.locator("[aria-live='polite']#live").count() == 1, url


def test_skip_link_is_first_focus_and_targets_main(panel, browser):
    base, _ = panel
    page = browser.new_page()
    page.goto(f"{base}/")
    page.keyboard.press("Tab")
    focused = page.evaluate(
        "() => { const el = document.activeElement;"
        " return {cls: el.className, href: el.getAttribute('href')}; }"
    )
    assert "skip-link" in focused["cls"] and focused["href"] == "#main"
    assert page.evaluate("() => document.activeElement.getBoundingClientRect().height") > 0


def test_confirm_dialog_keyboard(panel, browser):
    base, drafts = panel
    page = browser.new_page()
    posts: list[str] = []
    page.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)
    page.goto(f"{base}/drafts/{drafts[0]}")
    page.wait_for_load_state("networkidle")
    trigger = page.get_by_role("button", name="Descartar borrador")
    trigger.focus()
    page.keyboard.press("Enter")
    page.locator("dialog[open]").wait_for(state="visible", timeout=3000)
    inside = "() => document.querySelector('dialog[open]').contains(document.activeElement)"
    assert page.evaluate(inside)
    for _ in range(6):  # focus stays trapped inside the modal
        page.keyboard.press("Tab")
        assert page.evaluate(inside)
    page.keyboard.press("Escape")
    page.wait_for_function("() => !document.querySelector('dialog[open]')", timeout=3000)
    assert page.evaluate("() => document.activeElement.textContent.trim()") == "Descartar borrador"
    page.wait_for_timeout(300)
    assert posts == []  # cancelling sends nothing


def test_confirm_dialog_accept_posts(panel, browser):
    base, drafts = panel
    page = browser.new_page()
    page.goto(f"{base}/drafts/{drafts[0]}")
    page.wait_for_load_state("networkidle")
    page.get_by_role("button", name="Descartar borrador").click()
    dialog = page.locator("dialog[open]")
    dialog.wait_for(state="visible", timeout=3000)
    assert "Descartar este borrador" in dialog.inner_text()
    with page.expect_request(lambda r: r.method == "POST", timeout=3000):
        dialog.get_by_role("button", name="Confirmar").click()


def test_reduced_motion_has_no_running_animations(panel, browser):
    base, drafts = panel
    context = browser.new_context(reduced_motion="reduce")
    page = context.new_page()
    for url in _pages(base, drafts):
        page.goto(url)
        page.wait_for_load_state("networkidle")
        page.wait_for_timeout(300)
        running = page.evaluate(
            "() => document.getAnimations().filter(a => a.playState === 'running').length"
        )
        assert running == 0, url
    context.close()


def test_tokens_css_comes_from_brand(panel, browser):
    base, _ = panel
    page = browser.new_page()
    resp = page.request.get(f"{base}/tokens.css")
    assert resp.status == 200
    assert resp.headers["content-type"].startswith("text/css")
    assert "--accent: #2f81f7" in resp.text()
    page.goto(f"{base}/")
    assert page.locator("link[rel=stylesheet][href='/tokens.css']").count() == 1
