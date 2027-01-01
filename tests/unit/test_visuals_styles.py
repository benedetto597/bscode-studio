"""The catalogue of styles, what "Automático" may choose and the meter of what is spent."""

import pytest

from bscode_studio.visuals.meter import metered, spend, spend_tokens
from bscode_studio.visuals.spec import Engine
from bscode_studio.visuals.styles import AUTO, FIRST, STYLES, keys, name_of, options, parse_styles

CLAUDE, GEMINI, HF = Engine.claude, Engine.gemini, Engine.huggingface


def test_every_engine_has_its_styles_and_no_name_is_repeated():
    assert keys(CLAUDE) == ("maqueta_3d", "ilustracion_2d", "mixto")
    assert keys(GEMINI) == ("objeto_3d", "plana", "isometrico", "papel")
    assert keys(HF) == ("camara", "accion", "ambiente")
    every = [s for styles in STYLES.values() for s in styles]
    assert len({s.key for s in every}) == len({s.name for s in every}) == len(every)
    assert all(s.name and s.fits and len(s.line) <= 60 for s in every)
    assert all(FIRST[e] in keys(e) for e in Engine)
    assert name_of("papel") == "Papel recortado" and name_of("") == ""


def test_a_style_that_is_not_said_is_automatic_and_only_the_chosen_engines_have_one():
    assert parse_styles({CLAUDE, HF}, {"claude": "mixto", "gemini": "papel"}) == {
        CLAUDE: "mixto",
        HF: AUTO,
    }
    assert parse_styles({GEMINI}, {"gemini": ""}) == {GEMINI: AUTO}


@pytest.mark.parametrize("wrong", ["papel", "3d", "MIXTO"])
def test_a_style_of_another_engine_is_refused(wrong):
    with pytest.raises(ValueError, match="unknown style"):
        parse_styles({CLAUDE}, {"claude": wrong})


def test_automatic_leaves_out_the_last_ones():
    assert options(CLAUDE, []) == keys(CLAUDE)
    assert options(CLAUDE, ["mixto", "maqueta_3d"]) == ("maqueta_3d", "ilustracion_2d")
    assert options(GEMINI, ["papel", "papel", "", "plana", "objeto_3d"]) == (
        "objeto_3d",
        "isometrico",
    )
    assert options(HF, ["maqueta_3d"]) == keys(HF)


def test_the_meter_adds_what_is_spent_inside_even_after_an_error():
    spend(hf_clips=1)  # nobody is counting
    with pytest.raises(RuntimeError), metered() as cost:
        spend(gemini_pictures=1)
        spend(gemini_pictures=1, hf_clips=1)
        spend_tokens({"input_tokens": 5, "cache_read_input_tokens": 100, "output_tokens": 7})
        spend_tokens(None)
        raise RuntimeError
    assert (cost.gemini_pictures, cost.hf_clips, cost.hf_pictures) == (2, 1, 0)
    assert (cost.claude_calls, cost.claude_in, cost.claude_out) == (2, 105, 7)
    assert cost.seconds >= 0 and cost.payload()["claude_out"] == 7
