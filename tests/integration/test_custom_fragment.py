"""``custom`` beats end to end: sanitized fragment rendered, or refused and replaced."""

from __future__ import annotations

import json
from importlib import resources

import pytest
from html_kinds_support import one_beat, render_last_frame, texts

from bscode_studio.db.models import Draft, Event
from bscode_studio.domain.enums import DraftState
from bscode_studio.pipeline.batch import resolve_scenes
from bscode_studio.render.html.probe import check_custom_fragment
from bscode_studio.render.html.sanitize import UnsafeFragment
from bscode_studio.storyboard.schema import Storyboard

pytestmark = pytest.mark.browser

FITS = (
    '<div class="card" style="padding: 20px; animation: rise 0.5s ease 0.2s both">'
    "<p>Onda senoidal</p></div>"
)
TOO_WIDE = '<div style="width: 2000px; padding: 20px">Demasiado ancho</div>'


def _custom():
    return one_beat("custom", {"description": "una onda"}, on_screen_text="Una onda")


def test_custom_fragment_renders_with_absolute_delays():
    boxes = render_last_frame(_custom(), custom_html={"b1": FITS})
    assert "Onda senoidal" in texts(boxes)


def test_custom_fragment_hidden_before_its_delay():
    early = render_last_frame(_custom(), custom_html={"b1": FITS}, at=0.05)
    assert "Onda senoidal" not in texts(early)


def test_probe_accepts_fitting_fragment():
    check_custom_fragment(_custom(), FITS)


def test_probe_refuses_overflowing_fragment():
    with pytest.raises(UnsafeFragment, match="outside the content zone"):
        check_custom_fragment(_custom(), TOO_WIDE)


def test_unsafe_cached_code_renders_keyword_fallback():
    old_manim = "from manim import *\n\ndef build(scene, duration):\n    scene.wait(duration)\n"
    boxes = render_last_frame(_custom(), custom_html={"b1": old_manim})
    assert any("onda" in t.lower() for t in texts(boxes))


class OverflowAuthor:
    name = "overflow"

    def __init__(self, inner):
        self.inner = inner

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def write_custom_scene(self, beat, error=None):
        return TOO_WIDE


def test_fallback_when_fragment_overflows(make_svc):
    svc = make_svc({})
    svc.author = OverflowAuthor(svc.author)
    data = json.loads(
        resources.files("bscode_studio.authoring")
        .joinpath("fake_storyboard.json")
        .read_text("utf-8")
    )
    data["beats"][1] = {
        **data["beats"][1],
        "id": "wave",
        "kind": "custom",
        "params": {"description": "una onda"},
    }
    sb = Storyboard.model_validate(data)
    draft_id = "d-custom"
    with svc.session_factory() as s:
        s.add(
            Draft(
                id=draft_id,
                idea_id="i1",
                idea_source="manual",
                content_line="edu",
                state=DraftState.authoring,
                storyboard_json=sb.model_dump_json(),
            )
        )
        s.commit()
    sb2, codes = resolve_scenes(svc, draft_id, sb)
    assert codes == {}
    assert next(b for b in sb2.beats if b.id == "wave").kind == "keyword"
    with svc.session_factory() as s:
        events = [e.type for e in s.query(Event).filter_by(draft_id=draft_id)]
    assert "custom_fallback" in events
