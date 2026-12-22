"""Every scene is centred, uses the screen and is readable on a phone (spec 2026-12-22).

Protected: do not edit. Sizes are CSS px of the 540x960 design space (the video is 2x), as
painted on the last frame. "Typical" cases are the ones a real storyboard produces; the longest
strings the schema allows may shrink to the smaller limit but never clip.
"""

from __future__ import annotations

from importlib import resources

import pytest
from html_kinds_support import Box, assert_in_zone, one_beat, render_last_frame

from bscode_studio.render.html.probe import check_custom_fragment
from bscode_studio.render.html.sanitize import UnsafeFragment

pytestmark = pytest.mark.browser

CENTER_X, CENTER_Y = 270, 400
FLOOR = 15  # nothing readable is smaller than this


def _flow(*labels: str, highlight: int | None = None, subs: tuple[str, ...] = ()) -> dict:
    icons = ["help-circle", "search", "database", "link", "check"]
    boxes = []
    for i, label in enumerate(labels):
        box = {"label": label, "icon": icons[i]}
        if i < len(subs):
            box["sub"] = subs[i]
        boxes.append(box)
    return {"boxes": boxes} | ({} if highlight is None else {"highlight": highlight})


LABELS18 = (
    "Normalizar tablas",
    "Índice compuesto",
    "Clave foránea únic",
    "Plan de ejecución",
    "Caché de consultas",
)
SUBS24 = (
    "Evita datos duplicados",
    "Búsquedas en O(log n)!",
    "Integridad referencial",
    "EXPLAIN antes de optimi",
    "Menos idas a la base",
)
CODE = (
    "from neo4j import GraphDatabase\n"
    "\n"
    "q = 'MATCH (a)-[r]->(b) RETURN b'\n"
    "with driver.session() as s:\n"
    "    rows = s.run(q, name='BSCode')\n"
    "    ctx = [r['b'] for r in rows]\n"
    "print(llm(pregunta, ctx))"
)
CODE_18x40 = "\n".join(
    [f"total_{i:02d} = compute(values[{i:02d}], key='ab')" for i in range(17)]
    + ["return {'ok': True, 'n': len(values)} ##"]
)

# name: (kind, params, extra, {class: min font size}, min height of the content, min width)
CASES: dict[str, tuple[str, dict, dict, dict[str, float], int, int]] = {
    "title": (
        "title_card",
        {
            "text": "¿RAG o GraphRAG para tu app?",
            "emphasis": ["GraphRAG"],
            "kicker": "Cuál usar según tu pregunta",
            "ribbon": "en 40 s",
        },
        {"on_screen_text": "RAG o GraphRAG"},
        {"tc-kicker": 18, "tc-affix": 44, "tc-key": 80, "tc-post": 36, "tc-ribbon": 20},
        250,
        380,
    ),
    "title-longest": (
        "title_card",
        {
            "text": "¿Cómo ordena datos una computadora en menos de un seg",
            "emphasis": ["ordena"],
            "kicker": "Lo que nadie te explica de bases de dato",
            "ribbon": "SQL en serio",
        },
        {"on_screen_text": "Texto"},
        {"tc-kicker": 16, "tc-affix": 40, "tc-post": 34, "tc-ribbon": 18},
        300,
        380,
    ),
    "keyword": (
        "keyword",
        {"word": "GraphRAG", "chips": ["Grafo de entidades", "Relaciones", "Más contexto"]},
        {"section": "GraphRAG"},
        {"kw-word": 90, "kw-chip-text": 26},
        330,
        400,
    ),
    "keyword-longest": (
        "keyword",
        {
            "word": "Desnormalizada",
            "chips": [
                "Más rápida para leer!!!!",
                "Más espacio en disco ok!",
                "Riesgo de inconsistencia",
            ],
        },
        {},
        {"kw-word": 50, "kw-chip-text": 24},
        290,
        400,
    ),
    "flow-converge": (
        "concept_flow",
        _flow(
            "Pregunta",
            "GraphRAG",
            "Entidades",
            "Relaciones",
            highlight=1,
            subs=("compleja", "une los datos", "personas, cosas", "cómo se unen"),
        ),
        {},
        {"cf-label": 22, "cf-sub": 17, "cf-kicker": 17},
        450,
        440,
    ),
    "flow-converge-longest": (
        "concept_flow",
        _flow(*LABELS18, highlight=2, subs=SUBS24),
        {"est_seconds": 5},
        {"cf-label": 20, "cf-sub": 16, "cf-kicker": 16},
        450,
        440,
    ),
    "flow-zigzag-3": (
        "concept_flow",
        _flow(
            "Documento", "Fragmentos", "Vectores", subs=("PDF o web", "trozos cortos", "números")
        ),
        {},
        {"cf-label": 26, "cf-sub": 18},
        400,
        440,
    ),
    "flow-zigzag-longest": (
        "concept_flow",
        _flow(*LABELS18, subs=SUBS24),
        {"est_seconds": 5},
        {"cf-label": 20, "cf-sub": 16},
        450,
        440,
    ),
    "code": (
        "code_reveal",
        {
            "language": "python",
            "code": CODE,
            "highlight_lines": [3],
            "filename": "graphrag.py",
            "note": "El grafo da el contexto",
        },
        {"est_seconds": 6},
        {
            "b-code-raw": 19,
            "b-gutter": 15,
            "b-tab-name": 16,
            "b-lang-tag": 15,
            "b-note-chip": 18,
        },
        290,
        440,
    ),
    "code-short": (
        "code_reveal",
        {"language": "sql", "code": "SELECT id, name\nFROM users\nWHERE active = 1;"},
        {},
        {"b-code-raw": 24, "b-lang-tag": 15},
        170,
        440,
    ),
    "code-longest": (
        "code_reveal",
        {
            "language": "python",
            "code": CODE_18x40,
            "highlight_lines": [3, 18],
            "filename": "src/pipeline/compute_tot.py",
            "note": "Una sola pasada sobre values!!",
        },
        {"est_seconds": 9},
        {"b-code-raw": 16, "b-gutter": 15, "b-tab-name": 15, "b-note-chip": 16},
        440,
        440,
    ),
    "terminal": (
        "terminal",
        {
            "title": "bash",
            "lines": [
                {"cmd": "docker compose up -d"},
                {"out": "✓ neo4j listo"},
                {"cmd": "python graphrag.py"},
                {"out": "3 entidades, 5 relaciones"},
            ],
        },
        {"est_seconds": 5},
        {"b-cmd-text": 24, "b-out-text": 24, "b-term-title": 16},
        200,
        440,
    ),
    "terminal-longest": (
        "terminal",
        {
            "title": "bash — bscode-studio/src",
            "lines": [
                line
                for i in range(5)
                for line in (
                    {"cmd": f"python -m etl.run --batch {i:02d} --dry-run"},
                    {"out": f"✓ lote {i:02d}: 1.234 filas procesadas 0.8s"},
                )
            ],
        },
        {"est_seconds": 8},
        {"b-cmd-text": 16, "b-out-text": 16, "b-term-title": 15},
        300,
        440,
    ),
    "array": (
        "array_steps",
        {
            "values": [5, 2, 8, 1, 9],
            "title": "Compara vecinos",
            "tagline": "y empuja el mayor",
            "ops": [
                {"op": "highlight", "i": 0, "j": 1, "label": "compara"},
                {"op": "swap", "i": 0, "j": 1},
                {"op": "pointer", "i": 4, "label": "ordenado"},
            ],
        },
        {"est_seconds": 6},
        {"as-title": 38, "as-tagline": 26, "b-cell-val": 34, "b-slot-idx": 16, "b-ptr-chip": 17},
        280,
        420,
    ),
    "array-longest": (
        "array_steps",
        {
            "values": [-99999, 12345, 0, 7, 88888, -1, 42, 31415, 2718, 100000],
            "title": "Ordena los elementos y",
            "tagline": "y empuja siempre a mayor",
            "ops": [
                {"op": "pointer", "i": 0, "label": "izquierda"},
                {"op": "pointer", "i": 9, "label": "derecha"},
                {"op": "set", "i": 5, "value": -77777, "label": "nuevo valor"},
            ],
        },
        {"est_seconds": 7},
        {"as-title": 30, "as-tagline": 24, "b-cell-val": 17, "b-slot-idx": 15, "b-ptr-chip": 15},
        360,
        420,
    ),
    "stat-1": (
        "stat",
        {"items": [{"value": 72, "unit": "%", "label": "Menos errores", "bar": 0.72}]},
        {},
        {"c-stat-num": 96, "c-stat-unit": 32, "c-stat-label": 20},
        180,
        440,
    ),
    "stat-2": (
        "stat",
        {
            "items": [
                {"value": 2.5, "unit": "ms", "label": "Con índice", "bar": 0.1},
                {"value": 480, "unit": "ms", "label": "Sin índice", "bar": 0.95},
            ]
        },
        {"est_seconds": 5},
        {"c-stat-num": 72, "c-stat-unit": 28, "c-stat-label": 18},
        320,
        440,
    ),
    "stat-longest": (
        "stat",
        {
            "items": [
                {
                    "value": 976919,
                    "unit": "consulta",
                    "label": "Consultas por segundo (pico)",
                    "bar": 0.9,
                },
                {
                    "value": 2.5,
                    "unit": "ms",
                    "label": "Latencia media con índice ok",
                    "bar": 0.2,
                },
                {"value": 100, "unit": "%", "label": "Cobertura de pruebas del ETL"},
            ]
        },
        {"est_seconds": 5},
        {"c-stat-num": 52, "c-stat-unit": 24, "c-stat-label": 16},
        390,
        440,
    ),
    "compare": (
        "compare",
        {
            "left": "RAG",
            "right": "GraphRAG",
            "winner": "right",
            "rows": [
                {"label": "Preguntas simples", "left": "✓", "right": "✓"},
                {"label": "Une varios datos", "left": "✗", "right": "✓"},
                {"label": "Costo", "left": "Bajo", "right": "Alto"},
                {"label": "Montaje", "left": "Rápido", "right": "Lento"},
            ],
        },
        {"est_seconds": 6},
        {"c-cmp-col-title": 26, "c-cmp-row-label": 18, "c-cmp-text": 24, "c-cmp-mark": 30},
        420,
        440,
    ),
    "compare-longest": (
        "compare",
        {
            "left": "PostgreSQL 17 ok",
            "right": "MongoDB Atlas 8x",
            "rows": [
                {
                    "label": f"Criterio número {i} xx",
                    "left": "✓ Sí, siempre",
                    "right": "✗ Nunca jamás",
                }
                for i in range(1, 6)
            ],
        },
        {"est_seconds": 6},
        {"c-cmp-col-title": 22, "c-cmp-row-label": 17, "c-cmp-text": 20, "c-cmp-mark": 20},
        430,
        440,
    ),
    "list": (
        "list",
        {
            "title": "Usa GraphRAG si…",
            "items": [
                {"label": "Unes varios documentos", "tag": "sí"},
                {"label": "Preguntas de relación", "tag": "sí"},
                {"label": "Un solo PDF", "tag": "no"},
            ],
        },
        {"est_seconds": 5},
        {"c-list-title": 38, "c-list-label": 24, "c-list-tag": 16, "c-list-num": 20},
        290,
        440,
    ),
    "list-longest": (
        "list",
        {
            "title": "Checklist antes de producir",
            "items": [
                {"label": f"Paso {i}: valida el esquema ok", "tag": "obligatorio"}
                for i in range(1, 7)
            ],
        },
        {"est_seconds": 6},
        {"c-list-title": 30, "c-list-label": 20, "c-list-tag": 15, "c-list-num": 18},
        430,
        440,
    ),
    "cta": (
        "cta",
        {"repo_label": "bscode-examples/graphrag"},
        {},
        {"cta-brand": 76, "cta-handle": 28, "cta-repo-text": 19, "cta-label-after": 28},
        430,
        320,
    ),
    "cta-longest": (
        "cta",
        {"repo_label": "bscode-examples/2026/indices-compuestos1"},
        {},
        {"cta-brand": 70, "cta-handle": 26, "cta-repo-text": 17, "cta-label-after": 26},
        430,
        320,
    ),
}


def _solid(boxes: list[Box]) -> list[Box]:
    """What the eye sees: text, images and cards (not full-width layout wrappers)."""
    return [b for b in boxes if b.text or b.tag == "img" or "card" in b.cls.split()]


def _bounds(boxes: list[Box]) -> tuple[float, float, float, float]:
    return (
        min(b.x for b in boxes),
        min(b.y for b in boxes),
        max(b.x + b.w for b in boxes),
        max(b.y + b.h for b in boxes),
    )


@pytest.mark.parametrize("name", list(CASES))
def test_scene_is_large_centred_and_complete(name):
    kind, params, extra, sizes, min_h, min_w = CASES[name]
    beat = one_beat(kind, params, **extra)
    boxes = render_last_frame(beat, duration=beat.est_seconds)
    assert_in_zone(boxes)

    # Everything outside the section pill belongs to the scene.
    scene = [b for b in boxes if b.y + b.h > 122]
    small = [(b.cls, b.text[:24], b.fs) for b in scene if b.text and b.fs < FLOOR]
    assert not small, f"under {FLOOR} px: {small}"
    for cls, minimum in sizes.items():
        got = [b for b in scene if cls in b.cls.split() and b.text]
        assert got, f"no visible text in .{cls}"
        worst = min(got, key=lambda b: b.fs)
        assert worst.fs >= minimum - 0.05, f".{cls} is {worst.fs} px, needs {minimum}"

    x0, y0, x1, y1 = _bounds(_solid(scene))
    assert abs((x0 + x1) / 2 - CENTER_X) <= 8, f"off-centre: x {x0:.0f}..{x1:.0f}"
    assert abs((y0 + y1) / 2 - CENTER_Y) <= 26, f"off-centre: y {y0:.0f}..{y1:.0f}"
    assert y1 - y0 >= min_h, f"only {y1 - y0:.0f} px tall, needs {min_h}"
    assert x1 - x0 >= min_w, f"only {x1 - x0:.0f} px wide, needs {min_w}"


def test_converge_hero_is_the_biggest_text():
    kind, params, extra, *_ = CASES["flow-converge"]
    boxes = render_last_frame(one_beat(kind, params, **extra))
    labels = {b.text: b.fs for b in boxes if "cf-label" in b.cls.split()}
    assert labels["GraphRAG"] >= 40
    assert labels["GraphRAG"] > max(v for k, v in labels.items() if k != "GraphRAG")


def test_closing_card_logo_and_button_are_big():
    boxes = render_last_frame(one_beat("cta", {"repo_label": "bscode-examples/graphrag"}))
    logo = next(b for b in boxes if "cta-logo" in b.cls.split())
    button = next(b for b in boxes if "cta-btn" in b.cls.split())
    assert logo.w >= 160 and logo.h >= 160
    assert button.w >= 300 and button.h >= 70
    for box in (logo, button):
        assert abs(box.x + box.w / 2 - CENTER_X) <= 4


def test_section_pill_is_readable_and_centred():
    from bscode_studio.brand import DEFAULT_BRAND_DIR, load_brand
    from bscode_studio.render.html.document import build_document
    from bscode_studio.storyboard.schema import Storyboard

    beat = one_beat("keyword", {"word": "Grafo"}, section="GraphRAG")
    sb = Storyboard.model_construct(beats=[beat], accent="blue")
    html = build_document(sb, [4.0], load_brand(DEFAULT_BRAND_DIR / "brand.toml"), fps=30)
    assert "GraphRAG" in html
    css = (
        resources.files("bscode_studio.render.html")
        .joinpath("static", "base.css")
        .read_text(encoding="utf-8")
    )
    rule = css[css.index(".pill > span {") :].split("}", 1)[0]
    assert "font-size: 15px" in rule


def test_custom_fragment_with_tiny_text_is_refused():
    beat = one_beat("custom", {"description": "una onda"}, on_screen_text="Una onda")
    tiny = '<div class="card" style="padding: 20px"><p style="font-size: 11px">Onda</p></div>'
    with pytest.raises(UnsafeFragment, match="too small"):
        check_custom_fragment(beat, tiny)


def test_custom_prompt_describes_the_new_box():
    prompt = (
        resources.files("bscode_studio.authoring")
        .joinpath("prompts", "custom_scene.md")
        .read_text(encoding="utf-8")
    )
    assert "468 x 528" in prompt
    assert "448" not in prompt and "428" not in prompt


def test_lyrics_window_is_centred_and_readable():
    import re

    css = (
        resources.files("bscode_studio.render.html")
        .joinpath("static", "lyrics.css")
        .read_text(encoding="utf-8")
    )
    scene = css[css.index(".ly-scene {") :].split("}", 1)[0]
    assert "left: 42px" in scene and "width: 456px" in scene
    small = [float(v) for v in re.findall(r"font-size:\s*([\d.]+)px", css) if float(v) < FLOOR]
    assert not small, small


def test_lyrics_file_name_never_runs_over_the_badge():
    css = (
        resources.files("bscode_studio.render.html")
        .joinpath("static", "lyrics.css")
        .read_text(encoding="utf-8")
    )
    rule = css[css.index(".ly-filename {") :].split("}", 1)[0]
    assert "text-overflow: ellipsis" in rule and "min-width: 0" in rule
