"""Measure one beat's last frame in Chromium: what is visible, where, and whether it
clips its text. Used to accept LLM ``custom`` fragments and by the kind tests.

Content zone in the 540x960 design space (including the 1.035 camera drift on the last
frame): x in [24, 516], y in [120, 672]. Elements under ``aria-hidden="true"`` are
decorative and left out.
"""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from bscode_studio.brand import load_brand
from bscode_studio.render.html.capture import Backdrop, stage_backdrops, stage_logo, staged_url
from bscode_studio.render.html.document import build_document
from bscode_studio.render.html.sanitize import UnsafeFragment, sanitize_fragment
from bscode_studio.storyboard.schema import Beat, Storyboard
from bscode_studio.voice.transcribe import Word

W, H = 540, 960
ZONE = (24, 516, 120, 672)  # x0, x1, y0, y1
MIN_FONT_PX = 15.0
TOLERANCE = 1.0
TIMEOUT_MS = 20_000

MEASURE_JS = """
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
    let fs = parseFloat(cs.fontSize) || 0;
    if (el instanceof SVGElement && typeof el.getScreenCTM === 'function') {
      const ctm = el.getScreenCTM();
      if (ctm) fs *= ctm.a;
    }
    out.push({
      tag: el.tagName.toLowerCase(),
      cls: typeof el.className === 'string' ? el.className : '',
      x: r.left, y: r.top, w: r.width, h: r.height,
      text: own,
      clipped: Boolean(own) && clips &&
        (el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1),
      fs,
    });
  }
  return out;
}
"""


def measure_beat(
    beat: Beat,
    brand_dir: Path,
    *,
    duration: float,
    fps: int = 30,
    words: Sequence[Word] | None = None,
    accent: str = "blue",
    custom_html: dict[str, str] | None = None,
    backdrops: Mapping[str, Backdrop] | None = None,
    at: float | None = None,
    shot: Path | None = None,
) -> list[dict[str, Any]]:
    """Render ``beat`` alone and return the boxes of its visible elements on the last
    frame (or at ``at`` seconds). ``shot`` saves a 540x960 JPEG of that frame."""
    from playwright.sync_api import sync_playwright  # lazy: heavy, browser-only

    brand_dir = Path(brand_dir)
    brand = load_brand(brand_dir / "brand.toml")
    # One beat breaks the whole-video rules (title first, cta last, word count): skip
    # Storyboard validation; the beat itself is already validated.
    sb = Storyboard.model_construct(beats=[beat], accent=accent)
    html = build_document(
        sb,
        [duration],
        brand,
        fps=fps,
        words=words,
        custom_html=custom_html,
        backdrops=backdrops,
    )
    t = (round(duration * fps) - 1) / fps if at is None else at
    with tempfile.TemporaryDirectory(prefix="beat-probe-") as tmp:
        root = Path(tmp)
        (root / "index.html").write_text(html, encoding="utf-8")
        shutil.copytree(brand_dir / "fonts", root / "fonts")
        stage_logo(brand_dir, brand.logo, root)
        stage_backdrops(backdrops or {}, root)
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page(viewport={"width": W, "height": H})
                page.set_default_timeout(TIMEOUT_MS)
                page.route(
                    "**/*",
                    lambda r: r.continue_() if staged_url(r.request.url, root) else r.abort(),
                )
                page.goto((root / "index.html").as_uri())
                page.evaluate("() => window.__ready")
                page.evaluate("(t) => window.__seek(t)", t)
                page.evaluate(
                    "() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))"
                )
                boxes: list[dict[str, Any]] = page.evaluate(MEASURE_JS)
                if shot is not None:
                    shot.parent.mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=str(shot), type="jpeg", quality=80)
            finally:
                browser.close()
    return boxes


def describe(box: dict[str, Any]) -> str:
    where = f"({box['x']:.0f},{box['y']:.0f},{box['w']:.0f}x{box['h']:.0f})"
    return f"<{box['tag']} class='{box['cls']}'> {box['text'][:30]!r} @{where}"


def zone_violations(boxes: Sequence[dict[str, Any]]) -> list[str]:
    """Human-readable problems: nothing visible, elements outside the zone, clipped text."""
    if not boxes:
        return ["nothing visible on the last frame"]
    x0, x1, y0, y1 = ZONE
    problems = [
        "outside the content zone: " + describe(b)
        for b in boxes
        if b["x"] < x0 - TOLERANCE
        or b["y"] < y0 - TOLERANCE
        or b["x"] + b["w"] > x1 + TOLERANCE
        or b["y"] + b["h"] > y1 + TOLERANCE
    ]
    problems += ["text clipped: " + describe(b) for b in boxes if b["clipped"]]
    return problems


def check_custom_fragment(
    beat: Beat,
    code: str,
    *,
    brand_dir: Path | None = None,
    browsers_path: Path | None = None,
) -> None:
    """Accept an LLM ``custom`` fragment only if it is safe and its last frame fits the
    content zone without clipped text. Raises :class:`UnsafeFragment` with the reasons."""
    from bscode_studio.brand import DEFAULT_BRAND_DIR
    from bscode_studio.thumbnail.render import apply_browsers_path

    sanitize_fragment(code)
    apply_browsers_path(browsers_path)
    boxes = measure_beat(
        beat,
        brand_dir or DEFAULT_BRAND_DIR,
        duration=beat.est_seconds,
        custom_html={beat.id: code},
    )
    problems = zone_violations(boxes)
    problems += [
        f"text too small ({b['fs']:.1f}px): " + describe(b)
        for b in boxes
        if b["text"] and b.get("fs", MIN_FONT_PX) < MIN_FONT_PX
    ]
    if problems:
        raise UnsafeFragment("; ".join(problems[:6]))
