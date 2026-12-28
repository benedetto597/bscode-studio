"""Render the PWA PNG icons from ``src/bscode_studio/web/static/app/icon.svg``.

Usage:
    python scripts/make_app_icons.py
"""

from __future__ import annotations

import io
import xml.etree.ElementTree as ET
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

APP_DIR = Path(__file__).resolve().parent.parent / "src/bscode_studio/web/static/app"
SOURCE_SVG = APP_DIR / "icon.svg"
SVG_NS = "http://www.w3.org/2000/svg"
BRAND_BLUE = "#016ec4"
MASKABLE_TRANSFORM = "translate(512 512) scale(0.84) translate(-501.4 -516.5)"


def _maskable_svg(svg_text: str) -> str:
    """Derive the full-bleed maskable SVG: square background and scaled, centered paths."""
    ET.register_namespace("", SVG_NS)
    root = ET.fromstring(svg_text)
    rect_tag = f"{{{SVG_NS}}}rect"
    group = ET.Element(f"{{{SVG_NS}}}g", {"transform": MASKABLE_TRANSFORM})
    for child in list(root):
        if child.tag == rect_tag:
            child.attrib.pop("rx", None)
            child.attrib.pop("ry", None)
            continue
        root.remove(child)
        group.append(child)
    root.append(group)
    return ET.tostring(root, encoding="unicode")


def _html_doc(svg_markup: str, background: str) -> str:
    return (
        "<!doctype html><style>"
        f"html,body{{margin:0;width:100%;height:100%;overflow:hidden;background:{background}}}"
        "svg{display:block;width:100%;height:100%}"
        f"</style>{svg_markup}"
    )


def _render_icon(page, svg_markup: str, size: int, dest: Path, *, transparent: bool) -> None:
    page.set_viewport_size({"width": size, "height": size})
    bg = "transparent" if transparent else BRAND_BLUE
    page.set_content(_html_doc(svg_markup, bg))
    raw = page.screenshot(type="png", omit_background=transparent)
    if transparent:
        dest.write_bytes(raw)
        return
    with Image.open(io.BytesIO(raw)) as im:
        im.convert("RGB").save(dest, format="PNG")


def main() -> None:
    regular = SOURCE_SVG.read_text(encoding="utf-8")
    maskable = _maskable_svg(regular)
    targets = (
        ("icon-192.png", regular, 192, True),
        ("icon-512.png", regular, 512, True),
        ("icon-maskable-512.png", maskable, 512, False),
        ("apple-touch-icon.png", maskable, 180, False),
    )
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page(device_scale_factor=1)
            for name, svg, size, transparent in targets:
                _render_icon(page, svg, size, APP_DIR / name, transparent=transparent)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
