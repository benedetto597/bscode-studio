"""Schema additions for the motion style: sections, accent and the new kinds."""

from __future__ import annotations

import json
from importlib import resources

import pytest
from pydantic import ValidationError

from bscode_studio.storyboard.schema import (
    ICONS,
    ArrayStepsParams,
    CompareParams,
    ConceptBox,
    ConceptFlowParams,
    KeywordParams,
    ListParams,
    StatParams,
    Storyboard,
    TerminalParams,
    storyboard_json_schema,
)


def _fixture() -> dict:
    raw = (
        resources.files("bscode_studio.authoring")
        .joinpath("fake_storyboard.json")
        .read_text(encoding="utf-8")
    )
    return json.loads(raw)


def _swap_beat(data: dict, idx: int, kind: str, params: dict) -> dict:
    data["beats"][idx]["kind"] = kind
    data["beats"][idx]["params"] = params
    return data


def test_old_storyboard_defaults():
    sb = Storyboard.model_validate(_fixture())
    assert sb.accent == "blue"
    assert all(b.section is None for b in sb.beats)


def test_section_and_accent_accepted():
    data = _fixture()
    data["accent"] = "green"
    data["beats"][0]["section"] = "  El problema "
    data["beats"][2]["section"] = ""
    sb = Storyboard.model_validate(data)
    assert sb.accent == "green"
    assert sb.beats[0].section == "El problema"
    assert sb.beats[2].section is None


def test_section_too_long_rejected():
    data = _fixture()
    data["beats"][1]["section"] = "x" * 19
    with pytest.raises(ValidationError):
        Storyboard.model_validate(data)


def test_unknown_accent_rejected():
    data = _fixture()
    data["accent"] = "purple"
    with pytest.raises(ValidationError):
        Storyboard.model_validate(data)


def test_concept_flow_accepts_strings_and_objects():
    p = ConceptFlowParams.model_validate(
        {"boxes": ["Lista", {"label": "Hash", "sub": "SHA-256", "icon": "lock"}], "highlight": 1}
    )
    assert p.items == [
        ConceptBox(label="Lista"),
        ConceptBox(label="Hash", sub="SHA-256", icon="lock"),
    ]
    assert p.boxes[0] == "Lista"  # stored as given (old renderers read strings)


def test_concept_box_unknown_icon_becomes_none():
    assert ConceptBox(label="A", icon="rocket-ship-3000").icon is None
    assert "database" in ICONS and len(ICONS) == 26


def test_array_steps_title_and_tagline_limits():
    base = {"values": [3, 1, 2], "ops": [{"op": "highlight", "i": 0}]}
    p_none = ArrayStepsParams.model_validate(base)
    assert p_none.title is None and p_none.tagline is None

    p_blank = ArrayStepsParams.model_validate({**base, "title": "   ", "tagline": ""})
    assert p_blank.title is None and p_blank.tagline is None

    p_ok = ArrayStepsParams.model_validate(
        {**base, "title": "  " + "a" * 22 + "  ", "tagline": "b" * 24}
    )
    assert p_ok.title == "a" * 22 and p_ok.tagline == "b" * 24

    with pytest.raises(ValidationError):
        ArrayStepsParams.model_validate({**base, "title": "a" * 23})
    with pytest.raises(ValidationError):
        ArrayStepsParams.model_validate({**base, "tagline": "b" * 25})


def test_concept_box_label_limit():
    with pytest.raises(ValidationError):
        ConceptFlowParams.model_validate({"boxes": [{"label": "x" * 19}]})


def test_title_card_and_code_reveal_optional_params():
    data = _fixture()
    data["beats"][0]["params"].update({"kicker": "Algoritmos", "ribbon": "en 30 seg"})
    data["beats"][2]["params"].update({"filename": "two_sum.py", "note": "O(n) en una pasada"})
    sb = Storyboard.model_validate(data)
    assert sb.beats[0].typed_params.ribbon == "en 30 seg"
    assert sb.beats[2].typed_params.filename == "two_sum.py"


@pytest.mark.parametrize(
    "params",
    [
        {"text": "x", "ribbon": "uno dos tres cuatro"},
        {"text": "x", "kicker": "k" * 41},
    ],
)
def test_title_card_limits(params):
    with pytest.raises(ValidationError):
        Storyboard.model_validate(_swap_beat(_fixture(), 0, "title_card", params))


def test_new_kinds_validate_inside_a_storyboard():
    data = _fixture()
    _swap_beat(data, 1, "keyword", {"word": "Hash", "chips": ["huella única", "SHA-256"]})
    _swap_beat(
        data,
        2,
        "stat",
        {"items": [{"value": 10, "unit": "min", "label": "por bloque", "bar": 0.6}]},
    )
    _swap_beat(
        data, 3, "terminal", {"lines": [{"cmd": "git log --oneline"}, {"out": "a1b2c3 fix"}]}
    )
    sb = Storyboard.model_validate(data)
    assert isinstance(sb.beats[1].typed_params, KeywordParams)
    assert isinstance(sb.beats[2].typed_params, StatParams)
    assert isinstance(sb.beats[3].typed_params, TerminalParams)
    assert sb.beats[3].typed_params.title == "terminal"


@pytest.mark.parametrize(
    ("model", "params"),
    [
        (KeywordParams, {"word": "x" * 15}),
        (KeywordParams, {"word": "ok", "chips": ["a", "b", "c", "d"]}),
        (KeywordParams, {"word": "ok", "chips": ["c" * 25]}),
        (StatParams, {"items": []}),
        (StatParams, {"items": [{"value": 1, "label": "a"}] * 4}),
        (StatParams, {"items": [{"value": 1, "label": "a", "bar": 1.5}]}),
        (StatParams, {"items": [{"value": 1, "label": "l" * 29}]}),
        (StatParams, {"items": [{"value": 1, "unit": "u" * 9, "label": "a"}]}),
        (CompareParams, {"left": "A", "right": "B", "rows": []}),
        (
            CompareParams,
            {"left": "A" * 17, "right": "B", "rows": [{"label": "x", "left": "1", "right": "2"}]},
        ),
        (
            CompareParams,
            {"left": "A", "right": "B", "rows": [{"label": "x" * 23, "left": "1", "right": "2"}]},
        ),
        (
            CompareParams,
            {"left": "A", "right": "B", "rows": [{"label": "x", "left": "1", "right": "2"}] * 6},
        ),
        (ListParams, {"title": "t", "items": [{"label": "solo uno"}]}),
        (ListParams, {"title": "t", "items": [{"label": "a"}] * 7}),
        (ListParams, {"title": "t" * 29, "items": [{"label": "a"}, {"label": "b"}]}),
        (ListParams, {"title": "t", "items": [{"label": "a", "tag": "g" * 13}, {"label": "b"}]}),
        (TerminalParams, {"lines": []}),
        (TerminalParams, {"lines": [{}]}),
        (TerminalParams, {"lines": [{"cmd": "c" * 41}]}),
        (TerminalParams, {"lines": [{"out": "o"}] * 11}),
    ],
)
def test_new_kind_limits(model, params):
    with pytest.raises(ValidationError):
        model.model_validate(params)


def test_json_schema_lists_new_kinds_and_fields():
    schema = storyboard_json_schema()
    kinds = schema["$defs"]["Beat"]["properties"]["kind"]["enum"]
    for k in ("keyword", "stat", "compare", "list", "terminal"):
        assert k in kinds
    assert "footage" not in kinds
    assert "section" in schema["$defs"]["Beat"]["properties"]
    assert "accent" in schema["properties"]


@pytest.mark.parametrize("value", ["Infinity", "-Infinity", "NaN", 1e15])
def test_stat_values_are_finite_and_bounded(value):
    from pydantic import ValidationError

    from bscode_studio.storyboard.schema import StatItem

    with pytest.raises(ValidationError):
        StatItem.model_validate_json(
            '{"value": %s, "label": "x"}' % (value if isinstance(value, str) else repr(value))
        )
