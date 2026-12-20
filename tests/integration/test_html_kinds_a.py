"""Acceptance tests for kinds group A: title_card, keyword, concept_flow, cta.

Protected: do not edit. Longest allowed strings; last frame must be the final state.
"""

from __future__ import annotations

import pytest
from html_kinds_support import assert_in_zone, one_beat, render_last_frame, texts

from bscode_studio.render.html.kinds import REGISTRY
from bscode_studio.voice.transcribe import Word

pytestmark = pytest.mark.browser

LABELS18 = [
    "Normalizar tablas",
    "Índice compuesto",
    "Clave foránea únic",
    "Plan de ejecución",
    "Caché de consultas",
]
SUBS24 = [
    "Evita datos duplicados",
    "Búsquedas en O(log n)!",
    "Integridad referencial",
    "EXPLAIN antes de optimi",
    "Menos idas a la base",
]
ICONS = ["database", "search", "link", "zap", "server"]


def joined(boxes) -> str:
    return " ".join(texts(boxes))


@pytest.mark.parametrize("kind", ["title_card", "keyword", "concept_flow", "cta"])
def test_group_a_kinds_are_registered(kind):
    assert kind in REGISTRY


def test_title_card_stays_in_content_zone():
    beat = one_beat(
        "title_card",
        {
            "text": "Índices compuestos",
            "emphasis": ["compuestos"],
            "kicker": "Lo que nadie te explica de bases de dato",
            "ribbon": "SQL en serio",
        },
        on_screen_text="Índices compuestos en SQL",
    )
    boxes = render_last_frame(beat)
    assert_in_zone(boxes)
    text = joined(boxes)
    assert "compuestos" in text
    assert "Lo que nadie te explica" in text


def test_keyword_stays_in_content_zone():
    beat = one_beat(
        "keyword",
        {
            "word": "Desnormalizada",
            "chips": [
                "Más rápida para leer!!",
                "Más espacio en disco ok",
                "Riesgo de inconsistenc",
            ],
        },
    )
    boxes = render_last_frame(beat)
    assert_in_zone(boxes)
    text = joined(boxes)
    assert "Desnormalizada" in text
    assert "Riesgo de inconsistenc" in text


def test_concept_flow_five_boxes_fit():
    boxes_param = [
        {"label": label, "sub": sub, "icon": icon}
        for label, sub, icon in zip(LABELS18, SUBS24, ICONS, strict=True)
    ]
    beat = one_beat("concept_flow", {"boxes": boxes_param, "highlight": 2})
    boxes = render_last_frame(beat)
    assert_in_zone(boxes)
    text = joined(boxes)
    for label, sub in zip(LABELS18, SUBS24, strict=True):
        assert label in text
        assert sub in text


def test_concept_flow_plain_string_boxes_still_render():
    beat = one_beat("concept_flow", {"boxes": LABELS18[:3]})
    boxes = render_last_frame(beat)
    assert_in_zone(boxes)
    for label in LABELS18[:3]:
        assert label in joined(boxes)


def test_short_beat_still_ends_in_final_state():
    """1.5 s for five boxes: the last frame shows all of them, not a half-built flow."""
    beat = one_beat("concept_flow", {"boxes": LABELS18}, est_seconds=1.5)
    boxes = render_last_frame(beat, duration=1.5)
    for label in LABELS18:
        assert label in joined(boxes)


def test_concept_flow_box_waits_for_its_spoken_word():
    words = [
        Word("primero", 0.2, 0.6, 0.9),
        Word("normalizar", 0.7, 1.2, 0.9),
        Word("luego", 1.4, 1.7, 0.9),
        Word("caché", 3.2, 3.6, 0.9),
    ]
    beat = one_beat("concept_flow", {"boxes": ["Normalizar", "Caché"]}, est_seconds=4.5)
    early = render_last_frame(beat, duration=4.5, words=words, at=2.4)
    assert "Normalizar" in joined(early)
    assert "Caché" not in joined(early)
    late = render_last_frame(beat, duration=4.5, words=words)
    assert "Caché" in joined(late)


def test_cta_shows_handle_not_url():
    beat = one_beat("cta", {"repo_label": "bscode-examples/2026/indices-sql"})
    boxes = render_last_frame(beat)
    assert_in_zone(boxes)
    text = joined(boxes)
    assert "@bscodedev" in text
    assert "Siguiendo" in text
    for banned in ("http", "www.", ".com", "youtube", "tiktok", "instagram"):
        assert banned not in text.lower()


def test_text_is_escaped_not_parsed():
    beat = one_beat("keyword", {"word": "<b>x</b>", "chips": ["<script>1</script>"]})
    boxes = render_last_frame(beat)
    assert not [b for b in boxes if b.tag in ("b", "script")]
    assert "<b>x</b>" in joined(boxes)


@pytest.mark.parametrize("accent", ["green", "orange"])
def test_accent_variants_render(accent):
    beat = one_beat("title_card", {"text": "Async", "emphasis": ["Async"]}, on_screen_text="Async")
    assert_in_zone(render_last_frame(beat, accent=accent))
