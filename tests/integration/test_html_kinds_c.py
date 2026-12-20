"""Acceptance tests for kinds group C: stat, compare, list.

Protected: do not edit. Longest allowed strings; last frame must be the final state.
"""

from __future__ import annotations

import pytest
from html_kinds_support import assert_in_zone, one_beat, render_last_frame, texts

from bscode_studio.render.html.kinds import REGISTRY

pytestmark = pytest.mark.browser


def joined(boxes) -> str:
    return " ".join(texts(boxes))


@pytest.mark.parametrize("kind", ["stat", "compare", "list"])
def test_group_c_kinds_are_registered(kind):
    assert kind in REGISTRY


def test_stat_three_items_fit():
    items = [
        {"value": 976919, "unit": "consulta", "label": "Consultas por segundo (pico)", "bar": 0.9},
        {"value": 2.5, "unit": "ms", "label": "Latencia media con índice ok", "bar": 0.2},
        {"value": 100, "unit": "%", "label": "Cobertura de pruebas del ETL"},
    ]
    beat = one_beat("stat", {"items": items}, est_seconds=5)
    boxes = render_last_frame(beat, duration=5)
    assert_in_zone(boxes)
    assert "Latencia media con índice ok" in joined(boxes)


def test_stat_count_reaches_value_on_last_frame():
    items = [
        {"value": 976919, "label": "filas"},
        {"value": 2.5, "label": "segundos"},
        {"value": 1200.75, "label": "dólares"},
    ]
    beat = one_beat("stat", {"items": items}, est_seconds=4)
    text = joined(render_last_frame(beat, duration=4))
    assert "976.919" in text  # es thousands separator
    assert "2,5" in text  # es decimal comma, decimals as given
    assert "1.200,75" in text


def test_stat_count_starts_below_value():
    beat = one_beat("stat", {"items": [{"value": 976919, "label": "filas"}]}, est_seconds=4)
    text = joined(render_last_frame(beat, duration=4, at=0.4))
    assert "976.919" not in text


def test_compare_five_rows_fit():
    rows = [
        {"label": f"Criterio número {i} xx", "left": "✓ Sí, siempre", "right": "✗ Nunca jamás"}
        for i in range(1, 6)
    ]
    beat = one_beat(
        "compare",
        {"left": "PostgreSQL 17 ok", "right": "MongoDB Atlas 8x", "rows": rows},
        est_seconds=6,
    )
    boxes = render_last_frame(beat, duration=6)
    assert_in_zone(boxes)
    text = joined(boxes)
    assert "PostgreSQL 17 ok" in text
    assert "Criterio número 5 xx" in text


def test_list_six_items_fit():
    items = [
        {"label": f"Paso {i}: valida el esquema ok", "tag": "obligatorio"} for i in range(1, 7)
    ]
    beat = one_beat("list", {"title": "Checklist antes de producir", "items": items}, est_seconds=6)
    boxes = render_last_frame(beat, duration=6)
    assert_in_zone(boxes)
    text = joined(boxes)
    assert "Paso 6: valida el esquema ok" in text
    assert "Checklist antes de producir" in text
