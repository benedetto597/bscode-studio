"""The panel can be installed as an application on the phone and on the computer.

Installing needs a manifest that the content policy lets through, icons and a service worker.
The worker only answers when the PC does not: it never keeps drafts, videos or forms.
"""

from __future__ import annotations

import io
import json
import math
import threading
import time

import pytest
import uvicorn
from PIL import Image
from test_panel_behavior import _free_port, browser, panel  # noqa: F401 - fixtures

from bscode_studio.jobs.queue import JobQueue
from bscode_studio.web import app as web_app
from bscode_studio.web import pin as pin_mod

pytestmark = pytest.mark.browser

BRAND_BLUE = (1, 110, 196)
OFFLINE_TITLE = "El estudio no responde"


class Gate:
    """The panel behind a proxy that can say 502, as tailscale serve does when it is closed."""

    def __init__(self, app):
        self.app = app
        self.closed = False

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and self.closed:
            await send({"type": "http.response.start", "status": 502, "headers": []})
            await send({"type": "http.response.body", "body": b"bad gateway"})
            return
        await self.app(scope, receive, send)


@pytest.fixture
def gated(make_svc, monkeypatch):
    monkeypatch.setattr(web_app, "run_checks", lambda settings: [])
    svc = make_svc({})
    gate = Gate(web_app.create_app(svc, JobQueue(svc.session_factory)))
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(gate, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started:
        assert time.monotonic() < deadline, "panel did not start"
        time.sleep(0.05)

    def stop():
        server.should_exit = True
        thread.join(timeout=10)
        assert not thread.is_alive()

    yield f"http://127.0.0.1:{port}", svc, gate, stop
    stop()


def _controlled(page, url):
    """Open the page and wait until the service worker answers for it."""
    page.goto(url)
    page.evaluate("async () => { await navigator.serviceWorker.ready; }")
    page.wait_for_function("() => navigator.serviceWorker.controller !== null")


def _get(page, url):
    r = page.request.get(url)
    assert r.status == 200, url
    return r


def test_chromium_reads_the_manifest(panel, browser):  # noqa: F811
    base, _, _ = panel
    page = browser.new_page()
    page.goto(base)
    page.wait_for_load_state("networkidle")
    cdp = page.context.new_cdp_session(page)
    # The URL comes back empty when the content policy blocks the manifest.
    manifest = cdp.send("Page.getAppManifest")
    assert manifest["url"] == f"{base}/manifest.webmanifest"
    assert manifest["errors"] == []

    data = json.loads(manifest["data"])
    assert (data["id"], data["start_url"], data["scope"]) == ("/", "/", "/")
    assert data["display"] == "standalone"
    assert data["lang"] == "es"
    assert data["name"] == "BSCode Studio"
    assert len(data["short_name"]) <= 12  # Android cuts longer names under the icon
    assert data["background_color"] == data["theme_color"] == "#0d1117"


def test_the_shell_is_served_with_its_type_and_is_never_stale(panel, browser):  # noqa: F811
    base, svc, _ = panel
    pin_mod.set_pin(svc.settings.secrets_dir, "493817")  # a locked device can install it too
    page = browser.new_page()
    manifest = _get(page, f"{base}/manifest.webmanifest")
    assert manifest.headers["content-type"].startswith("application/manifest+json")
    worker = _get(page, f"{base}/sw.js")
    assert worker.headers["content-type"].startswith("text/javascript")
    for r in (manifest, worker):
        assert r.headers["cache-control"] == "no-cache"


def test_icons_are_real_and_the_maskable_one_survives_a_circle(panel, browser):  # noqa: F811
    base, _, _ = panel
    page = browser.new_page()
    page.goto(base)
    icons = _get(page, f"{base}/manifest.webmanifest").json()["icons"]
    found = {(i["purpose"], i["sizes"]) for i in icons}
    assert found == {("any", "192x192"), ("any", "512x512"), ("maskable", "512x512")}
    for icon in icons:
        assert icon["type"] == "image/png"
        im = Image.open(io.BytesIO(_get(page, base + icon["src"]).body()))
        assert im.format == "PNG"
        assert f"{im.width}x{im.height}" == icon["sizes"]
        rgba = im.convert("RGBA")
        if icon["purpose"] == "any":
            assert rgba.getpixel((0, 0))[3] == 0, "rounded corners"
            continue
        # Android crops to any shape that contains the central circle of 40 % radius.
        half = im.width / 2
        for y in range(im.height):
            for x in range(im.width):
                *color, alpha = rgba.getpixel((x, y))
                assert alpha == 255
                if math.dist((x + 0.5, y + 0.5), (half, half)) > 0.4 * im.width:
                    off = max(abs(c - b) for c, b in zip(color, BRAND_BLUE, strict=True))
                    assert off <= 3, (x, y)

    apple = page.locator('link[rel="apple-touch-icon"]').get_attribute("href")
    touch = Image.open(io.BytesIO(_get(page, base + apple).body()))
    assert touch.size == (180, 180)
    assert touch.convert("RGBA").getextrema()[3] == (255, 255), "iOS paints transparency black"
    favicon = page.locator('link[rel="icon"]').get_attribute("href")
    assert _get(page, base + favicon).headers["content-type"].startswith("image/svg+xml")


def test_without_the_pc_a_page_says_what_to_check_and_can_retry(gated, browser):  # noqa: F811
    base, _, gate, stop = gated
    page = browser.new_page(viewport={"width": 412, "height": 915})
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    _controlled(page, base)

    gate.closed = True
    page.goto(f"{base}/status")
    assert page.get_by_role("heading", level=1).inner_text() == OFFLINE_TITLE
    assert "Tailscale" in page.locator("main").inner_text()
    # Its style and its icon come from the worker, because nothing else answers.
    background = "() => getComputedStyle(document.body).backgroundColor"
    assert page.evaluate(background) == "rgb(13, 17, 23)"
    assert page.evaluate("() => [...document.images].every(i => i.naturalWidth > 0)")
    assert page.evaluate("() => document.images.length") >= 1
    assert page.evaluate("() => document.documentElement.scrollWidth <= innerWidth")

    gate.closed = False
    page.get_by_role("link", name="Reintentar").click()
    page.wait_for_function("() => document.querySelector('.tabbar') !== null")
    assert page.url == f"{base}/status"  # back to the page that was asked for

    stop()
    page.goto(f"{base}/publications")
    assert page.get_by_role("heading", level=1).inner_text() == OFFLINE_TITLE
    assert errors == []


def test_the_worker_keeps_only_the_offline_page(gated, browser):  # noqa: F811
    base, svc, _, _ = gated
    pin_mod.set_pin(svc.settings.secrets_dir, "493817")
    page = browser.new_page()
    _controlled(page, base)
    # A form still works behind the worker, and nothing of the panel is stored.
    page.goto(f"{base}/unlock?next=/status")
    page.locator('input[name="pin"]').fill("493817")
    page.keyboard.press("Enter")
    page.wait_for_url(f"{base}/status")
    assert page.locator("#panel-locked").count() == 0
    kept = page.evaluate(
        """async () => {
          const names = await caches.keys();
          const lists = await Promise.all(names.map(async n => (await caches.open(n)).keys()));
          return lists.flat().map(r => new URL(r.url).pathname).sort();
        }"""
    )
    assert "/static/app/offline.html" in kept
    assert all(p.startswith("/static/app/") for p in kept), kept
