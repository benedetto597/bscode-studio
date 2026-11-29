from __future__ import annotations

import copy
import json
from importlib import resources

import pytest
from pydantic import ValidationError

from bscode_studio.domain.enums import Platform
from bscode_studio.storyboard.schema import (
    ArrayStepsParams,
    CodeRevealParams,
    Storyboard,
    es_word_count,
    estimate_seconds,
    storyboard_json_schema,
)


def load_fixture() -> dict:
    text = (
        resources.files("bscode_studio.authoring")
        .joinpath("fake_storyboard.json")
        .read_text(encoding="utf-8")
    )
    return json.loads(text)


def test_fixture_validates():
    sb = Storyboard.model_validate(load_fixture())
    assert len(sb.beats) == 5
    assert [b.kind for b in sb.beats] == [
        "title_card",
        "concept_flow",
        "code_reveal",
        "array_steps",
        "cta",
    ]
    assert 75 <= es_word_count(sb) <= 115
    assert set(sb.platform_texts) == set(Platform)
    assert sb.example is not None and sb.example.run_command == "python main.py"
    assert isinstance(sb.beats[2].typed_params, CodeRevealParams)
    assert isinstance(sb.beats[3].typed_params, ArrayStepsParams)


def test_estimate_seconds():
    assert estimate_seconds("hola") == 1.5
    assert estimate_seconds(" ".join(["palabra"] * 10)) == 4.0
    # tokens without letters or digits (punctuation only) do not count
    assert estimate_seconds(" ".join(["palabra"] * 10) + " - ... ") == 4.0


# --- mutations ---------------------------------------------------------------


def _beat(d, idx):
    return d["beats"][idx]


def _extra_beats(d, n):
    while len(d["beats"]) < n:
        extra = copy.deepcopy(d["beats"][1])
        extra["id"] = f"x{len(d['beats'])}"
        extra["narration_es"] = "palabra"
        d["beats"].insert(1, extra)


def m_three_beats(d):
    d["beats"] = [d["beats"][0], d["beats"][1], d["beats"][-1]]


def m_nine_beats(d):
    _extra_beats(d, 9)


def m_first_not_title(d):
    _beat(d, 0)["kind"] = "concept_flow"
    _beat(d, 0)["params"] = {"boxes": ["a", "b"], "highlight": None}


def m_first_too_long(d):
    _beat(d, 0)["est_seconds"] = 3.5


def m_last_not_cta(d):
    _beat(d, 4)["kind"] = "title_card"
    _beat(d, 4)["params"] = {"text": "x"}


def _set_es_words(d, n):
    for b in d["beats"]:
        b["narration_es"] = "uno"
    d["beats"][1]["narration_es"] = " ".join(["palabra"] * (n - 4))


def m_words_74(d):
    _set_es_words(d, 74)


def m_words_116(d):
    _set_es_words(d, 116)


def m_on_screen_7(d):
    _beat(d, 1)["on_screen_text"] = "uno dos tres cuatro cinco seis siete"


def m_code_19_lines(d):
    _beat(d, 2)["params"]["code"] = "\n".join(["x = 1"] * 19)


def m_code_41_chars(d):
    _beat(d, 2)["params"]["code"] = "x" * 41


def m_op_out_of_range(d):
    _beat(d, 3)["params"]["ops"][0]["i"] = 6


def m_swap_j_out_of_range(d):
    _beat(d, 3)["params"]["ops"] = [{"op": "swap", "i": 0, "j": 99}]


def m_box_too_long(d):
    _beat(d, 1)["params"]["boxes"][0] = "x" * 19


def m_unknown_param_kind_mismatch(d):
    _beat(d, 4)["params"] = {"text": "wrong shape"}


def m_path_dotdot(d):
    d["example"]["files"][0]["path"] = "../x.py"


def m_path_drive(d):
    d["example"]["files"][0]["path"] = "C:/x.py"


def m_slug(d):
    d["example"]["slug"] = "Bad Slug"


def m_no_tiktok(d):
    del d["platform_texts"]["tiktok"]


@pytest.mark.parametrize(
    "mutate",
    [
        m_three_beats,
        m_nine_beats,
        m_first_not_title,
        m_first_too_long,
        m_last_not_cta,
        m_words_74,
        m_words_116,
        m_on_screen_7,
        m_code_19_lines,
        m_code_41_chars,
        m_op_out_of_range,
        m_swap_j_out_of_range,
        m_box_too_long,
        m_unknown_param_kind_mismatch,
        m_path_dotdot,
        m_path_drive,
        m_slug,
        m_no_tiktok,
    ],
    ids=lambda f: f.__name__,
)
def test_rejections(mutate):
    data = load_fixture()
    mutate(data)
    with pytest.raises(ValidationError):
        Storyboard.model_validate(data)


def test_word_boundaries_accepted():
    for n in (75, 115):
        data = load_fixture()
        _set_es_words(data, n)
        assert es_word_count(Storyboard.model_validate(data)) == n


def test_json_schema_is_serializable():
    schema = storyboard_json_schema()
    json.dumps(schema)
    assert "beats" in schema["properties"]
    assert "platform_texts" in schema["properties"]
