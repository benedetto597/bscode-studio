"""What Claude is asked about the strokes that move, and how its answers are read."""

from __future__ import annotations

import copy
import json

import pytest

from bscode_studio.art.framing import Area
from bscode_studio.art.life import (
    MAX_STROKES,
    STRENGTHS,
    check_prompt,
    check_schema,
    from_dict,
    life_prompt,
    life_schema,
    parse_check,
    parse_life,
    to_dict,
)
from bscode_studio.art.motion import Life, Stroke

FULL = Area(0.0, 0.0, 1.0, 1.0)
SQUARE = [{"x": 10, "y": 20}, {"x": 30, "y": 20}, {"x": 30, "y": 60}, {"x": 10, "y": 60}]


def piece(**changes) -> dict:
    return {
        "name": "cabello largo",
        "move": "sway",
        "outline": copy.deepcopy(SQUARE),
        "anchor": {"x": 20, "y": 20},
        "toward": {"x": 20, "y": 60},
        "why": "lo mueve el viento",
    } | changes


def answer(*pieces, still=()) -> dict:
    return {"idea": "Una brisa suave", "pieces": list(pieces), "still": list(still)}


def test_the_marks_become_shares_of_the_photo():
    life = parse_life(answer(piece(), still=[{"name": "cara", "outline": SQUARE}]), FULL)
    (hair,) = life.strokes
    assert hair.name == "cabello largo" and hair.move == "sway"
    assert hair.outline[0] == pytest.approx((0.1, 0.2)) and len(hair.outline) == 4
    assert hair.anchor == pytest.approx((0.2, 0.2)) and hair.toward == pytest.approx((0.2, 0.6))
    assert hair.gain == 1 and hair.on
    assert life.still[0][2] == pytest.approx((0.3, 0.6))


def test_claude_sees_only_the_work_and_its_percents_are_of_that_part():
    life = parse_life(answer(piece()), Area(0.2, 0.4, 0.6, 0.9))
    assert life.strokes[0].outline[0] == pytest.approx((0.24, 0.5))
    assert life.strokes[0].toward == pytest.approx((0.28, 0.7))


def test_nothing_to_move_is_a_good_answer():
    assert parse_life(answer(), FULL) == Life(())


@pytest.mark.parametrize(
    "bad",
    [
        {"outline": SQUARE[:2]},
        {"outline": [{"x": 10, "y": 10}] * 5},
        {"outline": [{"x": float("nan"), "y": 1}, *SQUARE[:2]]},
        {"outline": [{"x": 300, "y": 300}, {"x": 310, "y": 300}, {"x": 310, "y": 320}]},
        {"move": "explode"},
        {"anchor": {"x": "a", "y": 2}},
        {"name": "  "},
        {
            "outline": [
                {"x": 0, "y": 0},
                {"x": 100, "y": 0},
                {"x": 100, "y": 100},
                {"x": 0, "y": 100},
            ]
        },
    ],
    ids=["line", "dot", "nan", "outside", "move", "anchor", "nameless", "everything"],
)
def test_a_bad_mark_is_left_out_and_the_rest_stays(bad):
    life = parse_life(answer(piece(**bad), piece(name="estrella")), FULL)
    assert [s.name for s in life.strokes] == ["estrella"]


def test_too_many_pieces_and_long_names_are_cut():
    life = parse_life(answer(*(piece(name=f"hoja {n} " + "x" * 90) for n in range(12))), FULL)
    assert len(life.strokes) == MAX_STROKES == 8
    assert all(len(s.name) <= 40 for s in life.strokes)


@pytest.mark.parametrize("raw", [None, [], {}, {"pieces": "no"}, {"pieces": [1, 2]}])
def test_an_answer_that_cannot_be_read_is_asked_again(raw):
    with pytest.raises(ValueError):
        parse_life(raw, FULL)
    with pytest.raises(ValueError):
        parse_life(answer(piece(move="explode")), FULL)  # it marked something, all of it wrong


def test_the_question_says_what_never_moves():
    asked = life_prompt(None)
    for word in ("faces", "hands", "bodies", "signature", "notebook lines", "rulers", "Spanish"):
        assert word in asked
    assert "$" not in asked and "refused: falta" in life_prompt("falta el contorno")
    schema = life_schema()
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == {"idea", "pieces", "still"}
    one = schema["properties"]["pieces"]["items"]
    assert set(one["properties"]["move"]["enum"]) == {
        "sway", "pulse", "twinkle", "fall", "rise", "turn",
    }  # fmt: skip


def life() -> Life:
    return parse_life(answer(*(piece(name=n) for n in ("cabello", "humo", "gota"))), FULL)


def test_the_second_look_softens_or_stops_a_piece():
    raw = {
        "pieces": [
            {"number": 1, "verdict": "softer", "seen": "roza la oreja"},
            {"number": 3, "verdict": "remove", "seen": "dobla la mejilla"},
        ]
    }
    checked = parse_check(raw, life(), (0, 1, 2))
    assert [(s.name, s.gain) for s in checked.strokes] == [("cabello", 0.5), ("humo", 1.0)]


def test_the_second_look_only_judges_what_moved():
    raw = {"pieces": [{"number": 2, "verdict": "remove", "seen": ""}]}
    checked = parse_check(raw, life(), (0, 2))  # the second did not move: it is not shown either
    assert [s.name for s in checked.strokes] == ["cabello", "gota"]
    for bad in (None, {}, {"pieces": 3}, {"pieces": [{"number": "a"}]}):
        with pytest.raises(ValueError):
            parse_check(bad, life(), (0, 1, 2))


def test_the_second_question_names_each_piece():
    asked = check_prompt(life(), (0, 2), None)
    assert "1. cabello" in asked and "3. gota" in asked and "humo" not in asked
    assert "$" not in asked and "refused: mal" in check_prompt(life(), (0, 2), "mal")
    one = check_schema((0, 2))["properties"]["pieces"]["items"]["properties"]
    assert one["number"]["enum"] == [1, 3]
    assert one["verdict"]["enum"] == ["good", "softer", "remove"]


def test_it_is_kept_as_plain_data():
    before = Life(
        (Stroke("humo", "sway", ((0.1, 0.1), (0.2, 0.1), (0.2, 0.3)), (0.1, 0.1), (0.2, 0.3), 0.5,
                False),),
        (((0.5, 0.5), (0.6, 0.5), (0.6, 0.7)),),
    )  # fmt: skip
    assert from_dict(json.loads(json.dumps(to_dict(before)))) == before
    for bad in (None, 3, {}, {"strokes": "x"}, {"strokes": [{"name": "x"}], "still": []}):
        assert from_dict(bad) is None
    assert STRENGTHS == {"soft": 0.6, "normal": 1.0, "strong": 1.5}
