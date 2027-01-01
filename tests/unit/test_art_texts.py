"""A text never says a technique, a size or a date that his note does not say."""

from __future__ import annotations

import pytest

from bscode_studio.art.texts import clean_hashtags, invented, without_invented


@pytest.mark.parametrize(
    "text, note, found",
    [
        ("Retrato en acuarela", "", ["acuarela"]),
        ("Retrato en acuarela", "Acuarelas de enero", []),
        ("RETRATO EN OLEO", "óleo sobre tela", []),
        ("Lápices y paciencia", "dibujo a lápiz", []),
        ("Mide 30 x 40 cm", "30x40", []),
        ("Mide 30 × 40 cm", "40 por 30 centímetros", []),
        ("Mide 30 x 40 cm", "50x70", ["30 x 40 cm"]),
        ("Son 12 pulgadas", "", ["12 pulgadas"]),
        ("Óleo de 2024", "óleo", ["2024"]),
        ("Un encargo para Ana", "", ["encargo"]),
        ("Una comisión y un cliente feliz", "comisión", ["cliente"]),
        ("Acrílico y tinta sobre lienzo", "", ["acrílico", "tinta", "lienzo"]),
        ("Retrato al pastel", "", ["al pastel"]),
        ("Un marco digital", "", ["digital"]),
        # what only looks like it
        ("Tonos pastel", "", []),
        ("Una mirada distinta que pinta sola", "", []),
        ("3 horas, 20 trazos y 1 café", "", []),
        ("", "", []),
    ],
)
def test_what_the_note_does_not_say(text, note, found):
    assert invented(text, note) == found


@pytest.mark.parametrize(
    "tag, note, found",
    [
        ("#acuarela", "", ["acuarela"]),
        ("#retratoalacuarela", "", ["acuarela"]),
        ("#acuarelahonduras", "acuarela", []),
        ("#retratoaloleo", "", ["óleo"]),
        ("#arte2024", "", ["2024"]),
        ("#artehondureño", "", []),
    ],
)
def test_hashtags_have_no_spaces_to_hide_behind(tag, note, found):
    assert invented(tag, note) == found


def test_only_the_sentence_that_invents_goes_away():
    text = "Empezó con una sombra. La acuarela hizo el resto.\n\n¿Qué ves primero?"
    assert without_invented(text, "") == (
        "Empezó con una sombra.\n\n¿Qué ves primero?",
        ["acuarela"],
    )
    assert without_invented(text, "acuarela") == (text, [])
    assert without_invented("Acuarela de 30x40", "") == ("", ["acuarela", "30x40"])
    assert without_invented("Mide 1.5 m y crece.", "") == ("", ["1.5 m"])


def test_hashtags_are_clean_and_do_not_repeat():
    found = clean_hashtags(["arte", "#Arte", " #retrato a lápiz ", "#", "", "#niño!"])
    assert found == ["#arte", "#retratoalápiz", "#niño"]
