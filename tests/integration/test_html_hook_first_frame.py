"""The hook (opening title card) is readable on the very first frame, and still moves in.

Protected: do not edit. In the feed, people decide to stay during the first second, so frame 0
must already show the hook. "Readable" is measured on the painted pixels: hidden, faded or
blurred text leaves far less ink than the settled text does.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from html_kinds_support import Box, assert_in_zone, one_beat, render_last_frame
from PIL import Image

from bscode_studio.brand import DEFAULT_BRAND_DIR, load_brand
from bscode_studio.render.html.capture import capture
from bscode_studio.render.html.document import build_document
from bscode_studio.storyboard.schema import Beat, Storyboard
from bscode_studio.voice.transcribe import Word

pytestmark = pytest.mark.browser

HOOK = ("tc-affix", "tc-key", "tc-post")  # the words of params.text, in reading order
MIN_INK = 0.6  # of the settled ink: allows a smaller starting scale, not a fade or a blur
FPS = 30

FULL = {
    "text": "¿RAG o GraphRAG para tu app?",
    "emphasis": ["GraphRAG"],
    "kicker": "Cuál usar según tu pregunta",
    "ribbon": "en 40 s",
}
LONGEST = {
    "text": "¿Cómo ordena datos una computadora en menos de un seg",
    "emphasis": ["ordena"],
    "kicker": "Lo que nadie te explica de bases de dato",
    "ribbon": "SQL en serio",
}
# The keyword is spoken late: its accent may wait for the voice, the text may not.
LATE = [Word("¿RAG", 0.1, 0.4, 0.9), Word("o", 0.5, 0.6, 0.9), Word("GraphRAG", 2.0, 2.6, 0.9)]

CASES: dict[str, tuple[dict, list[Word] | None]] = {
    "full": (FULL, None),
    "keyword-spoken-late": (FULL, LATE),
    "longest": (LONGEST, None),
    "keyword-only": ({"text": "Async", "emphasis": ["Async"]}, None),
    "no-emphasis": ({"text": "Two Pointers"}, None),
}


def _title(params: dict) -> Beat:
    return one_beat("title_card", params, on_screen_text="Texto", est_seconds=3.0)


def _by_class(boxes: list[Box]) -> dict[str, Box]:
    return {cls: b for b in boxes for cls in b.cls.split() if cls in HOOK and b.text}


def _ink(shot: Path, box: Box, settled: tuple[Path, Box]) -> float:
    """Painted text in ``box`` as a share of the settled text: pixels as far from the
    background as the settled letters are."""

    def distance(path: Path, b: Box) -> np.ndarray:
        img = np.asarray(Image.open(path).convert("RGB"), dtype=np.int16)
        crop = img[round(b.y) : round(b.y + b.h), round(b.x) : round(b.x + b.w)]
        return np.abs(crop - img[700, 270]).max(axis=2)

    final = distance(*settled)
    level = 0.7 * np.percentile(final, 99.5)
    return float((distance(shot, box) >= level).sum() / (final >= level).sum())


@pytest.mark.parametrize("name", list(CASES))
def test_hook_is_readable_on_the_first_frame(name, tmp_path):
    params, words = CASES[name]
    beat = _title(params)
    first_shot, last_shot = tmp_path / "first.jpg", tmp_path / "last.jpg"
    first = render_last_frame(beat, duration=3.0, words=words, at=0.0, shot=first_shot)
    last = _by_class(render_last_frame(beat, duration=3.0, words=words, shot=last_shot))

    assert_in_zone(first)
    shown = _by_class(first)
    assert list(shown) == list(last), "part of the hook is missing on frame 0"
    for cls, box in shown.items():
        assert box.text == last[cls].text
        ink = _ink(first_shot, box, (last_shot, last[cls]))
        assert ink >= MIN_INK, f".{cls} is faint on frame 0: {ink:.0%} of its final ink"

    def gaps(parts: dict[str, Box]) -> list[float]:
        stack = [parts[cls] for cls in HOOK if cls in parts]
        return [b.y - (a.y + a.h) for a, b in zip(stack, stack[1:], strict=False)]

    for at_start, settled in zip(gaps(shown), gaps(last), strict=True):
        assert at_start >= settled - 1, "two lines of the hook run into each other on frame 0"


@pytest.mark.parametrize("words", [None, LATE], ids=["no-voice", "keyword-spoken-late"])
def test_hook_still_moves_in(words):
    """Readable at once does not mean static: every part of the hook is already moving a
    tenth of a second in, and ends somewhere else."""
    beat = _title(FULL)

    def boxes(at: float | None) -> dict[str, Box]:
        return _by_class(render_last_frame(beat, duration=3.0, words=words, at=at))

    first, soon, last = boxes(0.0), boxes(3 / FPS), boxes(None)
    assert set(first) == set(soon) == set(last) == set(HOOK)
    for cls in HOOK:

        def moved(a: Box, b: Box) -> float:
            return max(abs(a.y - b.y), abs(a.w - b.w))

        assert moved(first[cls], soon[cls]) >= 2, f".{cls} does not move at the start"
        assert moved(first[cls], last[cls]) >= 8, f".{cls} has no entrance"


def test_the_rest_of_the_card_still_enters_later():
    boxes = render_last_frame(_title(FULL), duration=3.0, at=0.0)
    assert not [b for b in boxes if b.cls in ("tc-kicker", "tc-ribbon")]


def test_a_later_title_card_does_not_cover_the_scene_that_leaves(tmp_path):
    """Only the opening card starts readable. A card further on begins while the previous
    scene is still fading out, so it must keep fading in."""
    from playwright.sync_api import sync_playwright

    beats = [one_beat("keyword", {"word": "Grafo"}), _title(FULL)]
    beats[1] = beats[1].model_copy(update={"id": "b2"})
    html = build_document(
        Storyboard.model_construct(beats=beats, accent="blue"),
        [2.0, 3.0],
        load_brand(DEFAULT_BRAND_DIR / "brand.toml"),
        fps=FPS,
    )
    page_file = tmp_path / "index.html"
    page_file.write_text(html, encoding="utf-8")
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 540, "height": 960})
            page.goto(page_file.as_uri())
            page.evaluate("() => window.__ready")
            page.evaluate("(t) => window.__seek(t)", 2.0)
            opacity = page.evaluate(
                "(sels) => sels.map((s) => Number(getComputedStyle("
                "document.querySelector(s)).opacity))",
                [f".{cls}" for cls in HOOK],
            )
        finally:
            browser.close()
    assert opacity == [0, 0, 0]


@pytest.mark.render
def test_first_frame_of_the_video_file_shows_the_hook(tmp_path):
    """Same check on the encoded mp4: it is what the platforms show first."""
    import subprocess

    brand = load_brand(DEFAULT_BRAND_DIR / "brand.toml")
    beat = _title(FULL)
    html = build_document(
        Storyboard.model_construct(beats=[beat], accent="blue"), [3.0], brand, fps=10
    )
    video = capture(
        html,
        DEFAULT_BRAND_DIR,
        tmp_path / "v.mp4",
        width=540,
        height=960,
        fps=10,
        frames=30,
        timeout=120,
        logo=brand.logo,
    )
    shots = {}
    for name, frame in (("first", 0), ("last", 29)):
        shots[name] = tmp_path / f"{name}.png"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(video), "-vf", f"select=eq(n\\,{frame})"]
            + ["-frames:v", "1", str(shots[name])],
            check=True,
        )
    first = _by_class(render_last_frame(beat, duration=3.0, fps=10, at=0.0))
    last = _by_class(render_last_frame(beat, duration=3.0, fps=10))
    assert set(first) == set(HOOK)
    for cls in HOOK:
        ink = _ink(shots["first"], first[cls], (shots["last"], last[cls]))
        assert ink >= MIN_INK, f".{cls} is faint in the video: {ink:.0%} of its final ink"
