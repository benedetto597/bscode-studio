"""The kind-test harness itself, exercised on the fallback beat."""

from __future__ import annotations

import pytest
from html_kinds_support import Box, assert_in_zone, one_beat, render_last_frame, texts

pytestmark = pytest.mark.browser


def test_fallback_headline_is_measured_in_zone():
    boxes = render_last_frame(
        one_beat("custom", {"description": "x"}, on_screen_text="Un solo while")
    )
    assert "Un solo while" in texts(boxes)
    assert_in_zone(boxes)


@pytest.mark.parametrize(
    "box",
    [
        Box("div", "a", 300, 200, 220, 40, "x", False),  # past the right margin
        Box("div", "a", 10, 200, 200, 40, "x", False),  # past the left margin
        Box("div", "a", 40, 90, 100, 40, "x", False),  # over the section pill
        Box("div", "a", 40, 640, 100, 40, "x", False),  # over the captions
        Box("p", "a", 40, 200, 100, 40, "long text", True),  # clips its own text
    ],
)
def test_zone_check_rejects(box):
    with pytest.raises(AssertionError):
        assert_in_zone([box])
