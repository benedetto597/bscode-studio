"""Phone accessibility of the panel: reflow, touch targets, visible focus, field borders, names.

Widths: 360 CSS px is a Galaxy S23 at its default display size, 412 the larger phones, and
320 the WCAG 1.4.10 reflow width (also a 360 px phone with the display size turned up).
"""

from __future__ import annotations

import json
import socket
import threading
import time
from datetime import timedelta
from types import SimpleNamespace

import pytest
import uvicorn
from ai_support import add_picture, mark_ai
from conftest import NOW
from learning_support import publish_history
from sqlalchemy import delete

from bscode_studio.db.models import Draft, Publication
from bscode_studio.doctor import Check
from bscode_studio.domain.enums import DraftState, Platform, PubStatus
from bscode_studio.jobs.queue import JobQueue
from bscode_studio.pipeline import ai_draft
from bscode_studio.pipeline.batch import run_batch
from bscode_studio.web import app as web_app

pytestmark = pytest.mark.browser

MIN_TARGET = 44
MIN_NON_TEXT_CONTRAST = 3.0


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _make_ready(svc, draft_id: str) -> None:
    """Ready for review, with three decided platforms (glyph in the tab) and TikTok open."""
    beats = [
        {"start": i * 6.0, "end": i * 6.0 + 6.0, "confidence": c, "words": []}
        for i, c in enumerate([0.95, 0.5, 0.9, 0.85, 0.79])
    ]
    alignment = json.dumps({"words": [], "beats": beats})
    mdir = svc.media_dir(draft_id)
    for name in ("final.mp4", "thumb.png", "captions.es.vtt"):
        (mdir / name).write_bytes(b"x" * 64)
    (mdir / "alignment.json").write_text(alignment, encoding="utf-8")
    decided = {
        Platform.youtube: (PubStatus.published, "https://example.com/v"),
        Platform.instagram: (PubStatus.manual, None),
        Platform.facebook: (PubStatus.scheduled, "https://example.com/r"),
    }
    with svc.session_factory() as s:
        d = s.get(Draft, draft_id)
        d.state = DraftState.ready_for_review
        d.alignment_json = alignment
        for platform, (status, url) in decided.items():
            s.add(
                Publication(
                    draft_id=draft_id,
                    platform=platform,
                    status=status,
                    url=url,
                    scheduled_at=NOW + timedelta(days=1),
                )
            )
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
    # The batch took both ideas, and the form with the engines and styles only shows with one.
    idea = SimpleNamespace(id="i", source="manual", title_hint="Por qué tarda tu consulta")
    monkeypatch.setattr(ai_draft, "usable_ideas", lambda svc: [idea])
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


def _paths(drafts: list[str]) -> list[str]:
    created = ["/create", "/create/ai", "/create/art", "/create/lyrics", "/create/idea"]
    steps = [f"/drafts/{drafts[1]}?paso={step}" for step in ("grabar", "revisar", "publicar")]
    drafted = [f"/drafts/{drafts[0]}", *steps]
    return [
        "/",
        *created,
        *drafted,
        "/publications",
        "/publications?falta=tiktok",
        "/status",
        "/aprendizaje",
    ]


def _phone(browser, width: int = 360):
    context = browser.new_context(viewport={"width": width, "height": 780}, reduced_motion="reduce")
    return context.new_page()


def _goto(page, url: str) -> None:
    page.goto(url)
    page.wait_for_load_state("networkidle")
    page.evaluate("() => document.fonts.ready")


@pytest.mark.parametrize("width", [320, 360, 412])
def test_no_horizontal_scroll(panel, browser, width):
    base, _, drafts = panel
    page = _phone(browser, width)
    wide = {}
    for path in _paths(drafts):
        _goto(page, base + path)
        scroll_width = page.evaluate("() => document.documentElement.scrollWidth")
        if scroll_width > width:
            wide[path] = scroll_width
    assert wide == {}


def test_state_in_the_action_bar_is_not_cut_off(panel, browser):
    base, _, drafts = panel
    page = _phone(browser)
    for path in (p for p in _paths(drafts) if p.startswith("/drafts/")):
        _goto(page, base + path)
        cut = page.evaluate(
            "() => { const e = document.querySelector('.action-bar-label');"
            " return e.scrollWidth > e.clientWidth; }"
        )
        assert not cut, path


def test_stepper_labels_are_not_broken_mid_word(panel, browser):
    base, _, drafts = panel
    page = _phone(browser, 320)
    _goto(page, f"{base}/drafts/{drafts[0]}")
    lines = page.evaluate(
        "() => [...document.querySelectorAll('.step-label')].map(e => { const r ="
        " document.createRange(); r.selectNodeContents(e);"
        " return [e.textContent, r.getClientRects().length]; })"
    )
    assert len(lines) == 3
    assert [label for label, n in lines if n != 1] == []


# Links inside a sentence are exempt (WCAG 2.5.8); a checkbox or file input is its label.
_SMALL_TARGETS = """(min) => [...document.querySelectorAll(
    'a[href], button, input:not([type=hidden]), select, textarea, summary')]
  .filter(e => e.checkVisibility() && !e.matches('.skip-link') && !e.closest('dialog'))
  .filter(e => !(getComputedStyle(e).display === 'inline'
    && [...e.parentElement.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())))
  .map(e => {
    const box = (e.matches('[type=checkbox], [type=file]') && e.closest('label')) || e;
    const r = box.getBoundingClientRect();
    return [e.tagName, e.className, e.textContent.trim().slice(0, 30), r.width, r.height];
  })
  .filter(([, , , w, h]) => w < min || h < min)"""


def test_touch_targets_are_at_least_44px(panel, browser):
    base, _, drafts = panel
    page = _phone(browser)
    small = {}
    for path in _paths(drafts):
        _goto(page, base + path)
        page.evaluate("() => document.querySelectorAll('details').forEach(d => { d.open = true; })")
        found = page.evaluate(_SMALL_TARGETS, MIN_TARGET)
        for tab in page.locator('[role="tab"]').all():
            tab.click()
            found += page.evaluate(_SMALL_TARGETS, MIN_TARGET)
        if found:
            small[path] = found
    assert small == {}


# Where the focus ring is drawn, and what hides it: an ancestor that clips, the viewport edge,
# a transparent control, or one of the bars fixed to the bottom.
_FOCUS_PROBLEMS = """() => {
  const el = document.activeElement;
  if (!el || el === document.body) return null;
  const holder = [el, el.closest('.file-btn'), el.closest('.stage')].find(
    e => e && getComputedStyle(e).outlineStyle !== 'none'
      && parseFloat(getComputedStyle(e).outlineWidth) >= 2
      && parseFloat(getComputedStyle(e).opacity) > 0);
  const id = [el.tagName, el.className, el.name || el.textContent.trim().slice(0, 30)].join(' ');
  if (!holder) return [id, 'no visible ring'];
  const c = getComputedStyle(holder);
  const grow = Math.max(0, parseFloat(c.outlineWidth) + parseFloat(c.outlineOffset));
  const r = holder.getBoundingClientRect();
  const ring = {l: r.left - grow, t: r.top - grow, r: r.right + grow, b: r.bottom + grow};
  for (let p = holder.parentElement; p && p !== document.body; p = p.parentElement) {
    if (getComputedStyle(p).overflowX === 'visible') continue;
    const q = p.getBoundingClientRect();
    if (ring.l < q.left - .5 || ring.r > q.right + .5
        || ring.t < q.top - .5 || ring.b > q.bottom + .5) return [id, 'clipped by .' + p.className];
  }
  if (ring.l < 0 || ring.r > innerWidth) return [id, 'cut by the screen edge'];
  if (el.closest('.tabbar, .action-bar')) return ring.b > innerHeight ? [id, 'off screen'] : [];
  const bars = [...document.querySelectorAll('.tabbar, .action-bar')]
    .map(b => b.getBoundingClientRect().top);
  const floor = Math.min(innerHeight, ...bars);
  // Chromium scrolls a textarea to its caret line, not to its whole box; and a control taller
  // than the gap cannot show whole. For those, the top line has to be in view.
  const whole = el.tagName !== 'TEXTAREA' && ring.b - ring.t <= floor;
  if ((whole ? ring.b : ring.t + 44) > floor) return [id, 'under the bottom bars'];
  return [];
}"""


def test_keyboard_focus_is_always_visible(panel, browser):
    base, _, drafts = panel
    page = _phone(browser)
    problems = {}
    for path in _paths(drafts):
        _goto(page, base + path)
        stops = 0
        for _ in range(80):
            page.keyboard.press("Tab")
            page.evaluate("() => new Promise(requestAnimationFrame)")
            found = page.evaluate(_FOCUS_PROBLEMS)
            if found is None:
                break
            stops += 1
            if found:
                problems.setdefault(path, []).append(found)
        assert stops >= 4, path  # skip link and the sections
    assert problems == {}


# Border of each field against its own fill and against the surface around it, in sRGB.
_FIELD_BORDERS = """() => {
  const ctx = Object.assign(document.createElement('canvas'), {width: 1, height: 1})
    .getContext('2d', {willReadFrequently: true});
  const paint = (...colors) => {
    ctx.clearRect(0, 0, 1, 1);
    for (const c of colors) { ctx.fillStyle = c; ctx.fillRect(0, 0, 1, 1); }
    return [...ctx.getImageData(0, 0, 1, 1).data].slice(0, 3);
  };
  const lum = rgb => rgb.map(v => v / 255)
    .map(v => v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4)
    .reduce((s, v, i) => s + v * [.2126, .7152, .0722][i], 0);
  const ratio = (a, b) => {
    const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x);
    return (hi + .05) / (lo + .05);
  };
  return [...document.querySelectorAll('input:not([type=hidden], [type=file], [type=checkbox]),'
      + 'select, textarea')].map(e => {
    const layers = [];
    for (let p = e.parentElement; p; p = p.parentElement)
      layers.unshift(getComputedStyle(p).backgroundColor);
    const around = paint(...layers);
    const c = getComputedStyle(e);
    const fill = paint(...layers, c.backgroundColor);
    const border = paint(...layers, c.backgroundColor, c.borderTopColor);
    return [e.name, ratio(border, fill), ratio(border, around)];
  });
}"""


def test_form_field_borders_have_non_text_contrast(panel, browser):
    base, _, drafts = panel
    page = _phone(browser)
    for path in ("/create/art", "/create/lyrics", f"/drafts/{drafts[1]}?paso=publicar"):
        _goto(page, base + path)
        fields = page.evaluate(_FIELD_BORDERS)
        assert fields, path
        weak = [f for f in fields if min(f[1], f[2]) < MIN_NON_TEXT_CONTRAST]
        assert weak == [], path


def test_terse_buttons_say_what_they_act_on(panel, browser):
    base, svc, drafts = panel
    page = _phone(browser)

    _goto(page, f"{base}/drafts/{drafts[0]}")
    sizes = page.get_by_role("group", name="Tamaño del guion")
    for name in ("S, pequeño", "M, mediano", "L, grande"):
        assert sizes.get_by_role("button", name=name, exact=True).count() == 1, name

    with svc.session_factory() as s:  # cuts can be nudged only while nothing is published
        s.execute(delete(Publication))
        s.commit()
    _goto(page, f"{base}/drafts/{drafts[1]}?paso=revisar")
    for name in ("−0,25 s, corte entre los tramos 1 y 2", "+0,25 s, corte entre los tramos 4 y 5"):
        assert page.get_by_role("button", name=name, exact=True).count() == 1, name

    with svc.session_factory() as s:
        s.get(Draft, drafts[0]).state = DraftState.failed
        s.commit()
    _goto(page, f"{base}/")
    title = page.locator("#group-failed .draft-title").inner_text()
    for action in ("Descartar", "Eliminar"):
        button = page.get_by_role("button", name=f"{action} «{title}»", exact=True)
        assert button.count() == 1, action


def test_character_counters_do_not_speak_on_every_key(panel, browser):
    """<output> is a live region by default: a screen reader would read "13/100" per key."""
    base, _, drafts = panel
    page = _phone(browser)
    _goto(page, f"{base}/drafts/{drafts[1]}?paso=publicar")
    counters = page.locator("output.counter")
    assert counters.count() > 0
    assert page.locator('output.counter:not([aria-live="off"])').count() == 0
