"""Acceptance tests for the HTML document builder (Task 3). Protected: do not edit."""

from __future__ import annotations

import re
from html.parser import HTMLParser
from importlib import resources

import pytest

from bscode_studio.brand import Brand
from bscode_studio.pipeline.services import load_storyboard
from bscode_studio.render.html import kinds as kinds_mod
from bscode_studio.render.html.document import build_document
from bscode_studio.storyboard.schema import Storyboard

DURS = [2.0, 3.0, 3.0, 3.0, 2.0]


def _fake() -> Storyboard:
    raw = (
        resources.files("bscode_studio.authoring")
        .joinpath("fake_storyboard.json")
        .read_text(encoding="utf-8")
    )
    return load_storyboard(raw)


class _Collect(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.sections: list[dict[str, str]] = []
        self.pills: list[dict[str, str]] = []
        self._in_pill = 0
        self.pill_text: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        classes = a.get("class", "").split()
        if tag == "section" and "beat" in classes:
            self.sections.append(a)
        if "pill" in classes:
            self.pills.append(a)
            self._in_pill += 1
        elif self._in_pill:
            self._in_pill += 1

    def handle_endtag(self, tag):
        if self._in_pill:
            self._in_pill -= 1

    def handle_data(self, data):
        if self._in_pill:
            self.pill_text.append(data)


def _parse(html: str) -> _Collect:
    c = _Collect()
    c.feed(html)
    return c


def test_document_has_one_section_per_beat_with_offsets():
    c = _parse(build_document(_fake(), DURS, Brand(), fps=30))
    assert len(c.sections) == 5
    assert [float(s["data-start"]) for s in c.sections] == pytest.approx([0, 2, 5, 8, 11])
    assert [float(s["data-end"]) for s in c.sections] == pytest.approx([2, 5, 8, 11, 13])
    assert [s["data-kind"] for s in c.sections] == [
        "title_card",
        "concept_flow",
        "code_reveal",
        "array_steps",
        "cta",
    ]


def test_document_escapes_llm_text():
    sb = _fake()
    sb.beats[1].on_screen_text = "<script>alert(1)</script>"
    html = build_document(sb, DURS, Brand(), fps=30)
    assert "<script>alert(1)</script>" not in html
    c = _parse(html)
    assert c.sections[1]["data-label"] == "<script>alert(1)</script>"  # parser unescapes


def test_old_storyboard_without_sections_has_single_pill_from_emphasis():
    c = _parse(build_document(_fake(), DURS, Brand(), fps=30))
    assert len(c.pills) == 1
    text = " ".join(t.strip() for t in c.pill_text if t.strip())
    assert "01" in text and "Pointers" in text


def test_unknown_kind_uses_fallback(monkeypatch):
    monkeypatch.delitem(kinds_mod.REGISTRY, "title_card", raising=False)
    c = _parse(build_document(_fake(), DURS, Brand(), fps=30))
    assert "kind-fallback" in c.sections[0]["class"].split()


def test_document_uses_brand_tokens_and_bundled_fonts():
    html = build_document(_fake(), DURS, Brand(), fps=30)
    assert "--accent: #2f81f7" in html
    assert 'url("fonts/Inter/Inter-Bold.ttf")' in html
    assert "window.__seek" in html


def test_beat_count_mismatch_raises():
    with pytest.raises(ValueError):
        build_document(_fake(), [1.0, 2.0], Brand(), fps=30)


@pytest.mark.parametrize("asked", ["blue", "green", "orange"])
def test_every_video_is_drawn_in_the_brand_blue(asked):
    """Four scripts in a row asked for orange and the brand color was gone."""
    from bscode_studio.authoring.fake import FakeAuthor

    sb = FakeAuthor().write_storyboard(None).model_copy(update={"accent": asked})
    html = build_document(sb, [3.0] * len(sb.beats), Brand(), fps=30)
    assert re.findall(r"--accent: (#\w+)", html)[-1] == Brand().accent
