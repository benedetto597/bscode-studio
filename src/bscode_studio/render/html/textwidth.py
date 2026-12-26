"""How wide a line is: cells in a monospace font and ems in the brand's bold sans."""

from __future__ import annotations

import unicodedata

MONO_EM = 0.6  # advance of JetBrains Mono

# Advances of Inter Bold, rounded up to a tenth of an em; any other letter takes 0.65.
_SANS_EM = {
    0.3: " ijlíI.,:;!¡'|",
    0.42: "frt1()[]/\\-",
    0.52: "{}_",
    0.75: "ABCDHKRSTUVXYZÁÉÍÓÚ048<>+=&$",
    0.85: "wGNÑOQ",
    0.95: "mM✓✗",
    1.05: "W%@→…",
}
_SANS = {ch: em for em, chars in _SANS_EM.items() for ch in chars}


def display_width(text: str) -> int:
    """Cells ``text`` takes in a monospace font: wide and full-width glyphs (CJK, most
    emoji) take two, combining marks none, everything else one."""
    width = 0
    for ch in text:
        if unicodedata.combining(ch):
            continue
        width += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return width


def sans_em(text: str) -> float:
    """Width of ``text`` in ems of the bold sans; never less than what it takes."""
    return sum(
        _SANS.get(ch, 0.65 if display_width(ch) < 2 else 1.05)
        for ch in text
        if not unicodedata.combining(ch)
    )


def fit_px(text: str, avail: float, biggest: int, smallest: int, *, mono: bool = False) -> int:
    """Largest whole font size, within the limits, that keeps ``text`` on one line."""
    ems = display_width(text) * MONO_EM if mono else sans_em(text)
    size = int(avail / ems) if ems > 0 else biggest
    return max(smallest, min(biggest, size))
