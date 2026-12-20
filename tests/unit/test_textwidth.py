"""Typing reveals size lines in ``ch``: wide glyphs take two cells."""

from __future__ import annotations

import pytest

from bscode_studio.render.html.textwidth import display_width


@pytest.mark.parametrize(
    ("text", "width"),
    [
        ("SELECT 1;", 9),
        ("", 0),
        ("日本", 4),
        ("ok ✅", 5),
        ("cafe\u0301", 4),  # combining accent takes no cell
    ],
)
def test_display_width(text, width):
    assert display_width(text) == width
