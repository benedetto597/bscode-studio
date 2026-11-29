"""title_card: the hook. Big left-aligned headline, emphasis words in the accent color."""

from __future__ import annotations

import math

from manim import (
    BOLD,
    DOWN,
    LEFT,
    RIGHT,
    UP,
    FadeIn,
    GrowFromEdge,
    Rectangle,
    Scene,
    VGroup,
    config,
)

from bscode_studio.brand import Brand
from bscode_studio.render.kinds import _common as c
from bscode_studio.render.kinds._timing import plan_steps
from bscode_studio.storyboard.schema import TitleCardParams

MAX_LINES = 4
SIZES = (96, 88, 80, 72, 64, 56, 48)
CHAR_W_48 = 0.40  # Inter Bold average advance at font_size 48, in Manim units


def wrap(words: list[str], max_chars: int) -> list[str]:
    lines: list[str] = []
    for word in words:
        if lines and len(lines[-1]) + 1 + len(word) <= max_chars:
            lines[-1] += " " + word
        else:
            lines.append(word)
    return lines


def layout(text: str) -> tuple[list[str], int]:
    """Largest font size whose greedy wrap fits MAX_LINES lines in the content width."""
    words = text.split()
    for size in SIZES:
        max_chars = math.floor(c.CONTENT_W / (CHAR_W_48 * size / 48))
        lines = wrap(words, max_chars)
        if len(lines) <= MAX_LINES and all(len(w) <= max_chars for w in words):
            return lines, size
    return wrap(words, math.floor(c.CONTENT_W / (CHAR_W_48 * SIZES[-1] / 48))), SIZES[-1]


def emphasis_spans(text: str, emphasis: list[str]) -> list[tuple[int, int]]:
    lowered = text.lower()
    spans = []
    for term in emphasis:
        term = " ".join(term.split()).lower()
        start = lowered.find(term) if term else -1
        while start != -1:
            spans.append((start, start + len(term)))
            start = lowered.find(term, start + len(term))
    return spans


def build(scene: Scene, params: c.Params, duration: float, brand: Brand) -> None:
    p = c.typed(TitleCardParams, params)
    pal = c.palette(brand)
    lines, size = layout(p.text)
    joined = "\n".join(lines)  # same length as " ".join(words): spans carry over
    title = c.label(joined, brand.font_sans, size, pal.fg, weight=BOLD)
    for a, b in emphasis_spans(" ".join(p.text.split()), p.emphasis):
        title[a:b].set_color(pal.accent)
    c.fit(title, c.CONTENT_W, c.TOP - c.BOTTOM - 1.2)

    bar = Rectangle(width=0.9, height=0.14, stroke_width=0, fill_color=pal.accent, fill_opacity=1)
    handle = c.label(brand.handle, brand.font_mono, 28, pal.muted)
    kicker = VGroup(bar, handle).arrange(RIGHT, buff=0.3)
    card = VGroup(kicker, title).arrange(DOWN, buff=0.6, aligned_edge=LEFT)
    c.place(card, left=c.LEFT)

    line_groups, start = [], 0
    for line in lines:
        line_groups.append(title[start : start + len(line)])
        start += len(line) + 1  # skip the newline glyph

    factories = [lambda: [GrowFromEdge(bar, LEFT), FadeIn(handle, shift=0.15 * LEFT)]]
    factories += [lambda g=g: [FadeIn(g, shift=0.3 * UP)] for g in line_groups]
    plan = plan_steps(duration, config.frame_rate, [1.0] * len(factories))
    c.run(scene, plan, factories)
