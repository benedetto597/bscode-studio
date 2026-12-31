"""A mural: what an author may write, what is sent back and how it gets into the video."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError
from test_world import _board

from bscode_studio.brand import Brand
from bscode_studio.flat.kit import check_mural, part_box, tidy_mural
from bscode_studio.flat.schema import Mural, Stroke, mural_json_schema
from bscode_studio.render.html.document import build_document
from bscode_studio.render.html.world_view import FlatView, WorldView
from bscode_studio.world.canvas import CANVASES, PAPER, SPACE, canvas_of
from bscode_studio.world.schema import World

BOX = {"shape": "rect", "size": [3, 2], "at": [0, 1]}


def thing(thing_id="a", x=0.0, y=0.0, parts=(BOX,), **more) -> dict:
    return {"id": thing_id, "at": [x, y], "parts": list(parts), **more}


def mural(*things, actions=({"do": "glow", "who": "a"},), beats=("b1",)) -> Mural:
    shots = [{"beat_id": b, "look": ["a"], "actions": list(actions)} for b in beats]
    return Mural.model_validate({"things": list(things or (thing(),)), "shots": shots})


def test_a_good_mural_has_no_problems():
    good = mural(
        thing(),
        thing("b", 5, parts=[BOX | {"role": "lid"}], hidden=True),
        actions=[
            {"do": "draw", "who": "b"},
            {"do": "open", "who": "b", "word": "abre"},
            {"do": "link", "who": "b", "to": "a"},
        ],
    )
    assert check_mural(good, ["b1"]) == []


@pytest.mark.parametrize(
    ("part", "message"),
    [
        ({"shape": "rect"}, "need size"),
        ({"shape": "poly", "points": [[0, 0], [1, 1]]}, "3 points"),
        ({"shape": "line", "size": [1, 1]}, "need size"),
        ({"shape": "text", "size": [1, 1]}, "needs text"),
        (BOX | {"tone": "#ff0000"}, "tone"),
        (BOX | {"onclick": "x"}, "Extra inputs"),
        ({"shape": "svg", "size": [1, 1]}, "shape"),
    ],
)
def test_only_known_shapes_and_tones(part, message):
    with pytest.raises(ValidationError, match=message):
        Stroke.model_validate(part)


def test_what_cannot_be_seen_or_done_is_sent_back():
    over = mural(thing(), thing("b", 1))
    assert "one inside the other" in check_mural(over, ["b1"])[0]
    assert check_mural(tidy_mural(over), ["b1"]) == []
    assert "no lid" in check_mural(mural(actions=[{"do": "open", "who": "a"}]), ["b1"])[0]
    early = mural(thing(), thing("b", 6, hidden=True), actions=[{"do": "glow", "who": "b"}])
    assert "bring it in first" in check_mural(early, ["b1"])[0]
    assert "needs exactly one shot" in check_mural(mural(), ["b1", "b2"])[0]


def test_where_a_part_is():
    row = Stroke.model_validate(BOX | {"n": 3, "step": [2, 0]})
    assert part_box(row) == (-1.5, 0, 5.5, 2)
    turned = Stroke.model_validate({"shape": "rect", "size": [4, 1], "rot": 90})
    assert part_box(turned) == pytest.approx((-0.5, -2, 0.5, 2))
    ring = Stroke.model_validate({"shape": "arc", "size": [2, 0.5]})
    assert part_box(ring) == pytest.approx((-1.25, -1.25, 1.25, 1.25))


def test_the_answer_schema_has_no_references():
    raw = json.dumps(mural_json_schema())
    assert "$ref" not in raw and '"draw"' in raw and "prefixItems" not in raw


def test_each_scenery_knows_its_canvas():
    assert canvas_of(mural()) is PAPER
    world = {"things": [{"id": "a", "model": "server"}], "shots": [{"beat_id": "b", "look": ["a"]}]}
    assert canvas_of(World.model_validate(world)) is SPACE
    assert set(CANVASES) == {"3d", "2d"} and PAPER.file != SPACE.file


# --- in the video -------------------------------------------------------------------------


def _html(**views) -> str:
    sb = _board()
    return build_document(sb, [b.est_seconds for b in sb.beats], Brand(), fps=30, **views)


def _data(html: str, name: str) -> dict:
    return json.loads(html.split(f'id="{name}-data">')[1].split("</script>")[0])


def test_a_mural_alone_is_behind_the_whole_video():
    html = _html(flat=FlatView(mural(), frozenset({"b1"})))
    assert '<canvas id="flat"' in html and '<canvas id="world"' not in html
    assert "three.min.js" not in html
    data = _data(html, "flat")
    assert "spans" not in data and data["shots"][0]["safe"][1] == 640
    assert html.count('class="w-head') == 1 and 'class="w-dim"' in html


def test_in_a_mixed_video_the_mural_is_only_in_its_scenes():
    sb = _board()
    one, two = sb.beats[0], sb.beats[1]
    world = World.model_validate(
        {"things": [{"id": "a", "model": "server"}], "shots": [{"beat_id": one.id, "look": ["a"]}]}
    )
    html = _html(
        world=WorldView(world, frozenset({one.id})),
        flat=FlatView(mural(beats=(two.id,)), frozenset({two.id})),
    )
    start = one.est_seconds
    assert _data(html, "flat")["spans"] == [[start, start + two.est_seconds]]
    assert html.count('class="w-head') == 2


def test_a_text_cannot_close_its_script():
    evil = thing(parts=[{"shape": "text", "size": [1, 1], "text": "</script>"}])
    html = _html(flat=FlatView(mural(evil), frozenset({"b1"})))
    assert "</script>" not in html.split('id="flat-data">')[1].split("\n")[0][:-9]
