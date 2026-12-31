"""AI backdrops in the scene document: where they go, how they move, and nothing without them."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from bscode_studio.brand import Brand
from bscode_studio.render.html.capture import Backdrop
from bscode_studio.render.html.document import build_document
from bscode_studio.storyboard.schema import Beat, Storyboard

DURS = [3.0, 4.0, 3.0]


def _beat(beat_id: str, kind: str, params: dict) -> Beat:
    return Beat.model_validate(
        {
            "id": beat_id,
            "kind": kind,
            "params": params,
            "narration_es": "uno dos tres",
            "narration_en": "one two three",
            "on_screen_text": "Texto",
            "est_seconds": 3.0,
        }
    )


def _board(second: str = "keyword") -> Storyboard:
    params = {"keyword": {"word": "B-tree"}, "title_card": {"text": "B-tree"}}[second]
    beats = [
        _beat("b1", "title_card", {"text": "Índices en SQL"}),
        _beat("b2", second, params),
        _beat("b3", "cta", {"repo_label": "github.com/x/y"}),
    ]
    return Storyboard.model_construct(beats=beats, accent="blue")


def _build(**backdrops: Backdrop) -> str:
    return build_document(_board(), DURS, Brand(), fps=30, backdrops=backdrops)


def _section(html: str, index: int) -> str:
    return html.split("<section")[index + 1].split("</section>")[0]


def test_without_backdrops_the_document_is_the_usual_one():
    plain = build_document(_board(), DURS, Brand(), fps=30)
    assert _build() == plain
    assert build_document(_board(), DURS, Brand(), fps=30, backdrops=None) == plain
    assert "has-backdrop" not in plain
    assert "bd-layer" not in plain.split("</style>")[1]


def test_a_picture_sits_behind_the_text_of_its_scene_only():
    html = _build(b1=Backdrop(Path("b1.jpg")))
    first, second = _section(html, 0), _section(html, 1)
    assert "has-backdrop" in first and "has-backdrop" not in second
    assert first.index("bd-layer") < first.index('class="zone')
    assert '<img class="bd-pic" src="bg/b1.jpg" alt=""' in first
    assert 'aria-hidden="true"' in first.split("bd-layer")[1].split(">")[0]


def _pills(html: str) -> list[tuple[str, float]]:
    found = re.findall(
        r'class="pill" style="animation: pop [^;]*? ([\d.]+)s both.*?<b>(\d+)<', html
    )
    return [(number, float(start)) for start, number in found]


def test_the_section_chip_does_not_cover_a_picture():
    assert _pills(_build()) == [("01", 0.0)]
    assert _pills(_build(b1=Backdrop(Path("b1.jpg")))) == [("01", 3.0)]  # it waits for the scene
    middle = {"b2": Backdrop(Path("b2.jpg"))}
    assert _pills(_build(**middle)) == [("01", 0.0)]  # there the picture is only a piece
    whole = build_document(_board("title_card"), DURS, Brand(), fps=30, backdrops=middle)
    assert _pills(whole) == [("01", 0.0), ("01", 7.0)]


def test_the_picture_pushes_in_on_the_clock_of_its_scene():
    html = _build(b2=Backdrop(Path("b2.jpg")))
    (push,) = re.findall(r"bdPush ([\d.]+)s linear ([\d.]+)s both", _section(html, 1))
    assert (float(push[0]), float(push[1])) == (4.0, 3.0)


def test_the_first_scene_shows_its_backdrop_at_once_and_later_ones_fade_in():
    pictures = {"b1": Backdrop(Path("b1.jpg")), "b2": Backdrop(Path("b2.jpg"))}
    html = build_document(_board("title_card"), DURS, Brand(), fps=30, backdrops=pictures)
    assert "bdIn" not in _section(html, 0)
    assert "bdIn 0.40s ease-out 3.0000s both" in _section(html, 1)


def test_a_clip_lists_its_frames_for_the_runtime():
    html = _build(b2=Backdrop(Path("b2"), frames=16, fps=16))
    layer = _section(html, 1).split("pic-frame")[1].split("kw-word")[0]
    assert "<canvas" in layer and "<img" not in layer
    for attr in ('data-clip="bg/b2/"', 'data-frames="16"', 'data-fps="16"', 'data-start="3.0000"'):
        assert attr in layer


def test_outside_the_opening_card_the_picture_is_a_framed_piece():
    second = _section(_build(b2=Backdrop(Path("b2.jpg"))), 1)
    assert "has-backdrop" not in second and "bd-layer" not in second
    assert second.index("pic-frame") < second.index("kw-word")
    assert 'aria-hidden="true"' in second.split("pic-frame")[1].split(">")[0]


@pytest.mark.parametrize("name", ["b3", "nope"])
def test_scenes_that_cannot_carry_one_are_left_alone(name):
    plain = build_document(_board(), DURS, Brand(), fps=30)
    assert _build(**{name: Backdrop(Path("x.jpg"))}) == plain
