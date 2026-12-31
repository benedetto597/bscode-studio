"""Kinds groups D and E in Chromium: legible, inside the frame and moving with the voice."""

from __future__ import annotations

import pytest
from html_kinds_support import assert_in_zone, one_beat, render_last_frame, texts

from bscode_studio.voice.transcribe import Word

pytestmark = pytest.mark.browser

WIDE = "MICROSERVICIOS"


def actor(i: str, art: str = "server", **over) -> dict:
    return {
        "id": i,
        "art": art,
        "label": f"Etiqueta {i} okm"[:14],
        "note": "nota de 18 letras",
    } | over


def rows(*counts: int) -> list[list[dict]]:
    names = iter("abcdef")
    return [[actor(next(names)) for _ in range(n)] for n in counts]


SCENE_STEPS = [
    {"do": "show", "who": ["a", "b"]},
    {"do": "link", "who": "a", "to": "b"},
    {"do": "mark", "who": "a", "mark": "fail"},
    {"do": "say", "who": "b", "text": "¡Ya no puedo más!!"},
    {"do": "focus", "who": "a"},
    {"do": "fill", "who": "b", "level": 1},
    {"do": "tag", "text": "La conclusión de la escena", "mark": "ok"},
    {"do": "tag", "text": "Y otra más por si acaso ok", "mark": "fail"},
]
ACTS = [
    {"do": "show", "who": ["a", "b"], "how": "fall"},
    {"do": "multiply", "who": "a", "n": 1000000},
    {"do": "swap", "who": "a", "to": "b"},
    {"do": "morph", "who": "a", "art": "rabbit", "text": "Catorce letras"},
    {"do": "drop", "who": "b", "art": "coin"},
    {"do": "count", "who": "b", "n": 1000000, "text": "consulta"},
    {"do": "orbit", "who": "b", "art": "satellite"},
    {"do": "break", "who": "a"},
]
NAMED = {"label": "Una etiqueta ok1", "note": "Una nota de 24 letras ok"}
CASES: dict[str, tuple[str, dict]] = {
    **{
        f"acts-{'-'.join(map(str, c))}": ("scene", {"rows": rows(*c), "steps": ACTS})
        for c in ((2,), (3,), (2, 1), (3, 3), (1, 1, 1))
    },
    "anatomy": (
        "anatomy",
        {
            "title": "Un título de 24 letras m",
            "art": "motherboard",
            "parts": [
                NAMED | {"at": at}
                for at in ("top-left", "top-right", "center", "bottom-left", "bottom")
            ],
        },
    ),
    **{
        f"cycle-{n}": (
            "cycle",
            {
                "title": "Un título de 24 letras m",
                "center": "Y otra vez m",
                "stops": [NAMED | {"art": "gear"}] * n,
            },
        )
        for n in (3, 4, 5)
    },
    **{
        f"layers-{n}": (
            "layers",
            {
                "title": "Un título de 24 letras m",
                "items": [NAMED | {"label": "Una etiqueta de 20 m", "art": "cpu"}] * n,
                "focus": n - 1,
            },
        )
        for n in (2, 5)
    },
    "zoom": (
        "zoom",
        {"title": "Un título de 24 letras m", "levels": [NAMED | {"art": "city"}] * 4},
    ),
    **{
        f"scene-{'-'.join(map(str, c))}": (
            "scene",
            {"title": "Un título de 24 letras m", "rows": rows(*c), "steps": SCENE_STEPS},
        )
        for c in ((2,), (3,), (1, 2), (3, 3), (1, 1, 1), (3, 2, 1), (2, 2, 2))
    },
    "scene-wide": (
        "scene",
        {
            "rows": [[actor("a", label=WIDE, note="M" * 18), actor("b", label=WIDE), actor("c")]],
            "steps": SCENE_STEPS[:4],
        },
    ),
    "chart-lines": (
        "chart",
        {
            "title": "Cuánto tarda en encontrar",
            "x": "cantidad de datos",
            "y": "tiempo de espera",
            "series": [
                {"label": "Cuadrática ok1", "shape": "quadratic", "tone": "orange"},
                {"label": "Exponencial ok", "shape": "exponential"},
                {"label": "Ordenar rápido", "shape": "nlogn", "tone": "green"},
            ],
            "note": "La conclusión en treinta letra",
        },
    ),
    "chart-points": (
        "chart",
        {"series": [{"label": "Ventas", "points": [3, 5, 4, 9, 12]}], "x": "meses"},
    ),
    "chart-bars": (
        "chart",
        {
            "title": "Cuánto tarda en encontrar",
            "bars": [
                {"label": "Una etiqueta de 20 m", "value": 1000000, "unit": "consulta"},
                *({"label": f"Barra número {i}", "value": i, "unit": "ms"} for i in range(1, 5)),
            ],
            "x": "milisegundos ok",
            "note": "La conclusión en treinta letra",
        },
    ),
    "timeline": (
        "timeline",
        {
            "title": "Un título de 24 letras m",
            "events": [
                {"when": "1.200 ms m", "label": "Una etiqueta de 24 letra", "art": "server"}
                for _ in range(5)
            ],
        },
    ),
    "versus": (
        "versus",
        {
            "title": "Un título de 24 letras m",
            "left": {
                "title": WIDE,
                "art": "ram",
                "level": 1,
                "value": "1.000.000x",
                "points": ["Micro a milisegundos ok", "Un punto de 24 letras m"],
                "mark": "fail",
            },
            "right": {
                "title": "Generador",
                "art": "rocket",
                "level": 0.4,
                "value": "8 KB",
                "points": ["Punto de 18 letras"],
                "mark": "ok",
            },
        },
    ),
}


@pytest.mark.parametrize("name", list(CASES))
def test_longest_texts_stay_legible_and_inside(name):
    kind, params = CASES[name]
    boxes = render_last_frame(one_beat(kind, params, est_seconds=7), duration=7)
    assert_in_zone(boxes)
    scene = [b for b in boxes if b.y + b.h > 122 and b.text]
    assert scene and min(b.fs for b in scene) >= 15


def test_each_action_leaves_its_result_on_screen():
    params = {
        "rows": rows(2),
        "steps": [
            {"do": "show", "who": ["a", "b"]},
            {"do": "count", "who": "a", "n": 12.5, "text": "GB"},
            {"do": "multiply", "who": "b", "n": 1200},
            {"do": "morph", "who": "a", "art": "cat", "text": "Un gato"},
        ],
    }
    shown = " ".join(texts(render_last_frame(one_beat("scene", params), duration=4.0)))
    assert "×1.200" in shown and "Un gato" in shown
    assert "Etiqueta a" not in shown and "GB" not in shown  # what it was before is gone


def test_a_zoom_ends_in_the_smallest_thing():
    levels = [{"art": "city", "label": "Ciudad"}, {"art": "cpu", "label": "Chip"}]
    beat = one_beat("zoom", {"levels": levels})
    assert "Ciudad" in " ".join(texts(render_last_frame(beat, at=0.9)))
    last = " ".join(texts(render_last_frame(beat)))
    assert "Chip" in last and "Ciudad" not in last


def test_a_short_scene_still_ends_complete():
    params = {"rows": rows(1, 2), "steps": SCENE_STEPS}
    shown = " ".join(texts(render_last_frame(one_beat("scene", params), duration=2.0)))
    for text in ("Etiqueta a", "Etiqueta b", "Etiqueta c", "¡Ya no puedo más!!", "La conclusión"):
        assert text in shown


def test_a_step_waits_for_its_word():
    steps = [
        {"do": "show", "who": "a"},
        {"do": "show", "who": "b", "on": "atacante"},
        {"do": "tag", "text": "Fin"},
    ]
    beat = one_beat("scene", {"rows": rows(2), "steps": steps})
    words = [Word("la", 0.2, 0.4, 1), Word("atacante", 2.0, 2.6, 1), Word("llega", 2.7, 3.0, 1)]
    seen = {at: " ".join(texts(render_last_frame(beat, words=words, at=at))) for at in (1.6, 2.7)}
    assert "Etiqueta a" in seen[1.6] and "Etiqueta b" not in seen[1.6]
    assert "Etiqueta b" in seen[2.7]


@pytest.mark.parametrize(
    ("kind", "params"),
    [
        (
            "title_card",
            {
                "text": "¿Por qué Python es tan lento comparado con otros lenguajes?",
                "emphasis": ["Python"],
                "kicker": "Rendimiento",
                "ribbon": "En 30 segundos",
                "art": "gauge",
            },
        ),
        (
            "keyword",
            {
                "word": "Concurrencia",
                "chips": ["Una etiqueta de 24 letra"] * 3,
                "art": "neural",
            },
        ),
        (
            "stat",
            {
                "items": [
                    {
                        "value": 976919,
                        "unit": "consulta",
                        "label": "Consultas por segundo (pico)",
                        "bar": 0.9,
                        "art": "server",
                    },
                    {
                        "value": 2.5,
                        "unit": "ms",
                        "label": "Latencia media con índice ok",
                        "bar": 0.2,
                        "art": "clock",
                    },
                    {
                        "value": 100,
                        "unit": "%",
                        "label": "Cobertura de pruebas del ETL",
                        "art": "shield",
                    },
                ]
            },
        ),
    ],
)
def test_the_optional_piece_leaves_room_for_the_text(kind, params):
    boxes = render_last_frame(one_beat(kind, params, est_seconds=5), duration=5)
    assert_in_zone(boxes)
    assert min(b.fs for b in boxes if b.text) >= 15


def test_the_same_second_is_always_the_same_picture(tmp_path):
    """Frames are captured by several browsers at once: fans, eyes and packets must agree."""
    params = {
        "rows": [
            [actor("a", "gpu"), actor("b", "bot")],
            [actor("c", "gauge"), actor("d", "clock")],
        ],
        "steps": [
            {"do": "show", "who": ["a", "b", "c", "d"]},
            {"do": "send", "who": "a", "to": "d"},
            {"do": "fill", "who": "c", "level": 0.9},
            {"do": "focus", "who": "c"},
        ],
    }
    beat, shots = one_beat("scene", params), [tmp_path / "1.jpg", tmp_path / "2.jpg"]
    for shot in shots:
        render_last_frame(beat, at=2.3, shot=shot)
    assert shots[0].read_bytes() == shots[1].read_bytes()


SIDES = {"left": {"title": "RAM", "art": "ram"}, "right": {"title": "Disco", "art": "disk"}}
MOMENTS = [{"when": "RAM", "label": "Primero"}, {"when": "Disco", "label": "Después"}]
LATE = [
    ("versus", SIDES, "RAM"),
    ("versus", SIDES | {"title": "Velocidad"}, "RAM"),
    ("timeline", {"events": MOMENTS}, "Primero"),
    ("timeline", {"title": "Orden", "events": MOMENTS}, "Primero"),
    (
        "scene",
        {
            "rows": rows(2),
            "steps": [
                {"do": "show", "who": "a", "on": "RAM"},
                {"do": "show", "who": "b", "on": "disco"},
                {"do": "tag", "text": "Fin"},
            ],
        },
        "Etiqueta a",
    ),
]


@pytest.mark.parametrize(("kind", "params", "first"), LATE)
def test_a_scene_never_opens_empty_while_its_first_word_is_awaited(kind, params, first):
    """Seen in a real script: two seconds of bare background before the first side."""
    words = [Word("El", 0.1, 0.4, 1), Word("RAM", 2.2, 2.6, 1), Word("disco", 3.0, 3.4, 1)]
    beat = one_beat(kind, params)
    assert first in " ".join(texts(render_last_frame(beat, words=words, at=0.9)))


def test_the_points_of_both_sides_share_one_size():
    sides = {
        "left": {"title": "Antes", "art": "disk", "points": ["Corto", "Menos carga en la base"]},
        "right": {"title": "Ahora", "art": "ram", "points": ["Rápido"]},
    }
    boxes = render_last_frame(one_beat("versus", sides), duration=5)
    sizes = {b.fs for b in boxes if b.text in ("Corto", "Menos carga en la base", "Rápido")}
    assert len(sizes) == 1
