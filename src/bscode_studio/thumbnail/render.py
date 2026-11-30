"""1080x1920 PNG cover (IG/FB/TikTok): brand background, frame card, big title, handle."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from bscode_studio.brand import Brand

WIDTH, HEIGHT = 1080, 1920


def apply_browsers_path(browsers_path: Path | None) -> None:
    """Point Playwright at our browsers dir unless the user already set the env var."""
    if browsers_path is not None and not os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip():
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(browsers_path)


def render_thumbnail(
    title: str,
    frame: Path,
    out: Path,
    brand: Brand,
    brand_dir: Path,
    *,
    browsers_path: Path | None = None,
) -> Path:
    from playwright.sync_api import sync_playwright  # lazy: heavy import, browser-only path

    apply_browsers_path(browsers_path)
    brand_dir = Path(brand_dir)
    fonts = brand_dir / "fonts" / "Inter"
    env = Environment(
        loader=FileSystemLoader(str(brand_dir)),
        autoescape=select_autoescape(["html", "xml", "j2"], default=True),
    )
    html = env.get_template("thumbnail.html.j2").render(
        title=title,
        handle=brand.handle,
        bg=brand.bg,
        fg=brand.fg,
        accent=brand.accent,
        font_sans=brand.font_sans,
        font_bold_url=(fonts / "Inter-Bold.ttf").resolve().as_uri(),
        font_regular_url=(fonts / "Inter-Regular.ttf").resolve().as_uri(),
        frame_url=Path(frame).resolve().as_uri(),
    )
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    # Chromium blocks file:// subresources from about:blank, so the page itself is a file.
    with tempfile.TemporaryDirectory(prefix="thumb-") as tmp:
        page_file = Path(tmp) / "thumbnail.html"
        page_file.write_text(html, encoding="utf-8")
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page()
                page.set_viewport_size({"width": WIDTH, "height": HEIGHT})
                page.goto(page_file.as_uri())
                page.evaluate("document.fonts.ready")
                page.screenshot(path=str(out), type="png")
            finally:
                browser.close()
    return out
