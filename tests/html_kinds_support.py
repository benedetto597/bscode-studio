"""Shared harness for HTML kind tests: render one beat in Chromium, measure its last frame.

Content zone (spec §4), in the 540x960 design space: x in [0, 0.9 W], y in [0.08 H, 0.58 H].
Decorative layers (glows, floors, shadows) must carry ``aria-hidden="true"``: they and their
descendants are left out of the zone check. Everything else inside the beat that is visible
on the last frame must fit in the zone and must not clip its own text.
"""

from __future__ import annotations

import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from bscode_studio.brand import DEFAULT_BRAND_DIR, load_brand
from bscode_studio.render.html.document import build_document
from bscode_studio.storyboard.schema import Beat, Storyboard
from bscode_studio.voice.transcribe import Word

W, H = 540, 960
ZONE = (0.0, 0.9 * W, 0.08 * H, 0.58 * H)  # x0, x1, y0, y1
TOLERANCE = 1.0

_MEASURE = """
() => {
  const beat = document.querySelector('section.beat');
  const out = [];
  const visible = (el) => {
    for (let e = el; e && e !== document.body; e = e.parentElement) {
      const cs = getComputedStyle(e);
      if (cs.display === 'none' || cs.visibility === 'hidden' || Number(cs.opacity) < 0.02) {
        return false;
      }
    }
    return true;
  };
  for (const el of beat.querySelectorAll('*')) {
    if (el.closest('[aria-hidden="true"]')) continue;
    if (!visible(el)) continue;
    const r = el.getBoundingClientRect();
    if (r.width < 0.5 || r.height < 0.5) continue;
    const own = Array.from(el.childNodes)
      .filter((n) => n.nodeType === 3)
      .map((n) => n.textContent)
      .join('')
      .trim();
    const cs = getComputedStyle(el);
    const clips = cs.overflowX !== 'visible' || cs.overflowY !== 'visible';
    out.push({
      tag: el.tagName.toLowerCase(),
      cls: typeof el.className === 'string' ? el.className : '',
      x: r.left, y: r.top, w: r.width, h: r.height,
      text: own,
      clipped: Boolean(own) && clips &&
        (el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1),
    });
  }
  return out;
}
"""


@dataclass(frozen=True)
class Box:
    tag: str
    cls: str
    x: float
    y: float
    w: float
    h: float
    text: str
    clipped: bool

    def label(self) -> str:
        where = f"({self.x:.0f},{self.y:.0f},{self.w:.0f}x{self.h:.0f})"
        return f"<{self.tag} class='{self.cls}'> {self.text[:30]!r} @{where}"


def one_beat(
    kind: str,
    params: dict[str, Any],
    *,
    on_screen_text: str = "Texto en pantalla",
    section: str | None = None,
    est_seconds: float = 4.0,
) -> Beat:
    return Beat.model_validate(
        {
            "id": "b1",
            "kind": kind,
            "params": params,
            "narration_es": "uno dos tres",
            "narration_en": "one two three",
            "on_screen_text": on_screen_text,
            "est_seconds": est_seconds,
            "section": section,
        }
    )


def render_last_frame(
    beat: Beat,
    *,
    duration: float = 4.0,
    fps: int = 30,
    words: list[Word] | None = None,
    accent: str = "blue",
    at: float | None = None,
    shot: Path | None = None,
) -> list[Box]:
    """Render ``beat`` alone and return the boxes of its visible elements on the last
    frame (or at ``at`` seconds). ``shot`` saves a 540x960 JPEG of that frame."""
    from playwright.sync_api import sync_playwright

    brand = load_brand(DEFAULT_BRAND_DIR / "brand.toml")
    # Single-beat storyboards break the whole-video rules (title first, cta last, word
    # count), so skip Storyboard validation; the beat itself is validated above.
    sb = Storyboard.model_construct(beats=[beat], accent=accent)
    html = build_document(sb, [duration], brand, fps=fps, words=words)
    t = (round(duration * fps) - 1) / fps if at is None else at
    with tempfile.TemporaryDirectory(prefix="kind-") as tmp:
        root = Path(tmp)
        (root / "index.html").write_text(html, encoding="utf-8")
        shutil.copytree(DEFAULT_BRAND_DIR / "fonts", root / "fonts")
        shutil.copy2(DEFAULT_BRAND_DIR / "logo.png", root / "logo.png")
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page(viewport={"width": W, "height": H})
                page.route(
                    "**/*",
                    lambda r: r.continue_() if r.request.url.startswith("file:") else r.abort(),
                )
                page.goto((root / "index.html").as_uri())
                page.evaluate("() => window.__ready")
                page.evaluate("(t) => window.__seek(t)", t)
                page.evaluate(
                    "() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))"
                )
                raw = page.evaluate(_MEASURE)
                if shot is not None:
                    shot.parent.mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=str(shot), type="jpeg", quality=80)
            finally:
                browser.close()
    return [Box(**b) for b in raw]


def assert_in_zone(boxes: list[Box]) -> None:
    """Every measured element sits in the content zone and none clips its own text."""
    assert boxes, "nothing visible on the last frame"
    x0, x1, y0, y1 = ZONE
    out = [
        b.label()
        for b in boxes
        if b.x < x0 - TOLERANCE
        or b.y < y0 - TOLERANCE
        or b.x + b.w > x1 + TOLERANCE
        or b.y + b.h > y1 + TOLERANCE
    ]
    assert not out, "outside the content zone:\n" + "\n".join(out)
    clipped = [b.label() for b in boxes if b.clipped]
    assert not clipped, "text clipped:\n" + "\n".join(clipped)


def texts(boxes: list[Box]) -> list[str]:
    return [b.text for b in boxes if b.text]
