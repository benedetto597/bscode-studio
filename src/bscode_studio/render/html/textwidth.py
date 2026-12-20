"""Monospace cell width of a line, for typing reveals sized in ``ch``."""

from __future__ import annotations

import unicodedata


def display_width(text: str) -> int:
    """Cells ``text`` takes in a monospace font: wide and full-width glyphs (CJK, most
    emoji) take two, combining marks none, everything else one."""
    width = 0
    for ch in text:
        if unicodedata.combining(ch):
            continue
        width += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return width
