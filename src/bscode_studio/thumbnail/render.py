"""1080x1920 PNG cover (IG/FB/TikTok) in the motion style.

Grid + glow background, optional section pill, the video frame in a glass card with an
accent glow border, the title with its emphasis word as a glowing keyword, handle pill.
"""

from __future__ import annotations

import os
import re
import tempfile
import unicodedata
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from bscode_studio.brand import Brand
from bscode_studio.brand_tokens import css_tokens, font_faces

WIDTH, HEIGHT = 1080, 1920


def apply_browsers_path(browsers_path: Path | None) -> None:
    """Point Playwright at our browsers dir unless the user already set the env var."""
    if browsers_path is not None and not os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip():
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(browsers_path)


def _fold(text: str) -> tuple[str, list[int]]:
    """Accent- and case-folded text plus, per folded char, its index in ``text``."""
    chars: list[str] = []
    index: list[int] = []
    for i, ch in enumerate(text):
        base = "".join(c for c in unicodedata.normalize("NFKD", ch) if not unicodedata.combining(c))
        for c in base.casefold():
            chars.append(c)
            index.append(i)
    return "".join(chars), index


_CLOSING_PUNCT_RE = re.compile(r"[,.;:!?…)\]»”\"']+\s*")


def split_emphasis(title: str, emphasis: str | None) -> tuple[str, str, str] | None:
    """``(before, keyword, after)`` when ``emphasis`` is a whole word/phrase of ``title``
    (ignoring case and accents), else ``None``."""
    if not emphasis or not emphasis.strip():
        return None
    folded, index = _fold(title)
    needle, _ = _fold(emphasis.strip())
    m = re.search(rf"(?<!\w){re.escape(needle)}(?!\w)", folded)
    if m is None:
        return None
    start, end = index[m.start()], index[m.end() - 1] + 1
    return title[:start], title[start:end], title[end:]


def build_cover_html(
    title: str,
    frame: Path,
    brand: Brand,
    brand_dir: Path,
    *,
    emphasis: str | None = None,
    section: str | None = None,
) -> str:
    brand_dir = Path(brand_dir)
    env = Environment(
        loader=FileSystemLoader(str(brand_dir)),
        autoescape=select_autoescape(["html", "xml", "j2"], default=True),
    )
    logo = brand_dir / brand.logo
    parts = split_emphasis(title, emphasis)
    if parts:
        # Punctuation right after the keyword stays with it: the serif line is never a
        # bare "?" nor opens with ", ".
        before, keyword, after = parts
        lead = _CLOSING_PUNCT_RE.match(after.lstrip())
        if lead:
            parts = (before, keyword + lead.group().strip(), after.lstrip()[lead.end() :])
    return env.get_template("thumbnail.html.j2").render(
        title=title,
        parts=parts,
        section=(section or "").strip() or None,
        handle=brand.handle,
        # Trusted, generated from brand.toml: not user or LLM text.
        tokens_css=Markup(css_tokens(brand)),
        font_faces_css=Markup(font_faces(brand, (brand_dir / "fonts").resolve().as_uri())),
        frame_url=Path(frame).resolve().as_uri(),
        logo_url=logo.resolve().as_uri() if logo.is_file() else None,
    )


def render_thumbnail(
    title: str,
    frame: Path,
    out: Path,
    brand: Brand,
    brand_dir: Path,
    *,
    browsers_path: Path | None = None,
    emphasis: str | None = None,
    section: str | None = None,
) -> Path:
    from playwright.sync_api import sync_playwright  # lazy: heavy import, browser-only path

    apply_browsers_path(browsers_path)
    html = build_cover_html(title, frame, brand, brand_dir, emphasis=emphasis, section=section)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    # Chromium blocks file:// subresources from about:blank, so the page itself is a file.
    with tempfile.TemporaryDirectory(prefix="thumb-") as tmp:
        page_file = Path(tmp) / "thumbnail.html"
        page_file.write_text(html, encoding="utf-8")
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                context = browser.new_context(viewport={"width": WIDTH, "height": HEIGHT})
                context.route(
                    "**/*",
                    lambda route: (
                        route.continue_()
                        if route.request.url.startswith("file:")
                        else route.abort()
                    ),
                )
                page = context.new_page()
                page.goto(page_file.as_uri())
                page.evaluate("document.fonts.ready")
                page.screenshot(path=str(out), type="png")
            finally:
                browser.close()
    return out
