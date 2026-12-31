"""The scenes that explain one thing, and the actions that change a drawn piece."""

from __future__ import annotations

import math
import re

import pytest
from pydantic import ValidationError

from bscode_studio.render.html.kinds import REGISTRY
from bscode_studio.render.html.stage import ZONE_H, ZONE_W
from bscode_studio.storyboard.art import ALIASES, GROUPS, PIECES
from bscode_studio.storyboard.explain import EXPLAIN_MODELS
from bscode_studio.storyboard.schema import PARAM_MODELS, Beat


def plan(kind: str, params: dict, duration: float = 6.0) -> dict:
    beat = Beat.model_validate(
        {
            "id": "b1",
            "kind": kind,
            "params": params,
            "narration_es": "uno",
            "narration_en": "one",
            "on_screen_text": "Texto",
            "est_seconds": duration,
        }
    )
    return REGISTRY[kind].plan(beat, 10.0, duration, 30, None)


def test_the_drawings_are_grouped_once():
    assert len(PIECES) == len(set(PIECES)) == 206
    assert all(GROUPS.values()) and not set(ALIASES) & set(PIECES)


PART = {"label": "Parte", "at": "top"}


@pytest.mark.parametrize(
    ("kind", "params", "message"),
    [
        ("anatomy", {"art": "nave", "parts": [PART, PART]}, "does not exist"),
        ("anatomy", {"art": "cpu", "parts": [PART, PART]}, "each part needs a different at"),
        ("cycle", {"stops": [{"art": "cpu", "label": "a"}] * 2}, "at least 3"),
        ("layers", {"items": [{"label": "a"}, {"label": "b"}], "focus": 2}, "out of range"),
        ("zoom", {"levels": [{"art": "cpu", "label": "a"}]}, "at least 2"),
    ],
)
def test_a_wrong_scene_says_what_to_correct(kind, params, message):
    with pytest.raises(ValidationError, match=re.escape(message)):
        PARAM_MODELS[kind].model_validate(params)
    assert kind in EXPLAIN_MODELS and kind in REGISTRY


def test_no_leader_crosses_another():
    corners = ("top-left", "top", "top-right", "bottom-left", "bottom")
    parts = [{"label": c, "at": c} for c in corners]
    view = plan("anatomy", {"art": "cpu", "parts": parts})
    rows = {p["label"]: p["row"] for p in view["parts"]}
    assert rows["top-left"] < rows["top"] < rows["top-right"]
    assert rows["top-right"] < rows["bottom"] < rows["bottom-left"]
    assert all(0 <= p["row"] <= ZONE_H for p in view["parts"])


@pytest.mark.parametrize("n", [3, 4, 5])
def test_the_ring_fits_and_closes(n):
    view = plan("cycle", {"title": "Vuelta", "stops": [{"art": "gear", "label": "Paso"}] * n})
    assert len(view["arrows"]) == n and view["arrows"][-1]["last"]
    for s in view["stops"]:
        assert 0 <= s["x"] - s["w"] / 2 and s["x"] + s["w"] / 2 <= ZONE_W
        assert 0 <= s["y"] - view["size"] / 2 and s["y"] + view["size"] / 2 + 28 <= ZONE_H + 0.5
    first, second = view["stops"][:2]
    assert math.dist((first["x"], first["y"]), (second["x"], second["y"])) > view["size"]


def test_layers_open_from_a_closed_block():
    view = plan("layers", {"items": [{"label": "a"}, {"label": "b"}, {"label": "c"}], "focus": 1})
    offsets = [i["from"] for i in view["items"]]
    assert offsets[0] > 0 > offsets[2] and offsets[1] == 0
    assert [i["lost"] for i in view["items"]] == [True, False, True]


def scene(*steps: dict) -> dict:
    actors = [{"id": i, "art": "tank", "label": i} for i in "abc"]
    return plan("scene", {"rows": [actors], "steps": list(steps)})


SHOW = {"do": "show", "who": ["a", "b", "c"]}


def test_after_a_swap_the_lines_go_to_the_new_places():
    view = scene(
        SHOW,
        {"do": "link", "who": "a", "to": "b"},
        {"do": "swap", "who": "a", "to": "c"},
        {"do": "link", "who": "a", "to": "b"},
    )
    before, after = view["lines"]
    assert before["gone"] is not None and after["gone"] is None
    assert before["angle"] == 0 and after["angle"] == 180  # it now comes from the other side


def test_a_piece_keeps_every_look_it_had():
    view = scene(
        SHOW,
        {"do": "multiply", "who": "a", "n": 40},
        {"do": "morph", "who": "a", "art": "cat", "text": "Gato"},
        {"do": "break", "who": "b"},
    )
    card = view["cards"][0]
    assert [f["copies"] for f in card["faces"]] == [1, 9, 1]
    assert [bool(f["gone"]) for f in card["faces"]] == [True, True, False]
    assert [v["text"] for v in card["labels"]] == ["a", "Gato"]
    assert card["numbers"][0]["text"] == "×40" and card["numbers"][0]["gone"] is not None
    assert view["cards"][1]["broken"] and not card["broken"]


@pytest.mark.parametrize(
    ("step", "message"),
    [
        ({"do": "morph", "who": "a"}, "morph needs art"),
        ({"do": "multiply", "who": "a", "n": 1}, "multiply needs n"),
        ({"do": "count", "who": "a"}, "count needs n"),
        ({"do": "swap", "who": "a"}, "swap needs to"),
    ],
)
def test_a_wrong_action_says_what_it_needs(step, message):
    with pytest.raises(ValidationError, match=message):
        scene(SHOW, step, SHOW)


def test_only_pieces_of_the_same_size_trade_places():
    actors = [{"id": i, "art": "cpu", "label": i} for i in "abc"]
    steps = [{"do": "show", "who": "a"}, {"do": "swap", "who": "a", "to": "b"}, SHOW]
    with pytest.raises(ValidationError, match="same row"):
        plan("scene", {"rows": [actors[:1], actors[1:]], "steps": steps})


def test_what_turned_into_something_else_cannot_be_filled():
    with pytest.raises(ValidationError, match="must come before the morph"):
        scene(
            SHOW, {"do": "morph", "who": "a", "art": "cat"}, {"do": "fill", "who": "a", "level": 1}
        )


def test_an_unknown_entrance_is_the_usual_one():
    view = scene(SHOW | {"how": "teleport"}, SHOW, SHOW)
    assert all("animation: pop" in c["enter"] for c in view["cards"])
