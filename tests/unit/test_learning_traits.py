"""Traits read from a storyboard: fixed, reproducible, no LLM."""

from __future__ import annotations

from datetime import datetime

import pytest

from bscode_studio.authoring.fake import FakeAuthor
from bscode_studio.ideas.models import Idea
from bscode_studio.learning.traits import (
    TOPICS,
    VALUES,
    describe,
    describe_en,
    hook_of,
    slot_of,
    topic_of,
    traits_of,
)

IDEA = Idea("i", "", "youtube", "educacion", "es", "t", [], [], 0.0, "new", "manual")


@pytest.mark.parametrize(
    ("title", "topic"),
    [
        ("Cómo un agente de código demuestra que su trabajo funciona", "ia"),
        ("¿Cómo funciona Claude? Explicado en 60 segundos", "ia"),
        ("RAG o GraphRAG: cuál usar según tu pregunta", "ia"),
        ("Bogosort: ordenar barajando al azar", "algoritmos"),
        ("Cómo funciona un algoritmo de ordenamiento", "algoritmos"),
        ("Lista enlazada, árbol y grafo: la misma idea", "algoritmos"),
        ("TypeScript y Rust: por qué los tipos estáticos ganan terreno", "lenguajes"),
        ("Por qué la tarjeta gráfica es tan importante", "hardware"),
        ("Cómo funciona Arduino: setup y loop", "hardware"),
        ("Cómo sabe un enderman que lo miras", "juegos"),
        ("¿Cómo funciona bitcoin sin un banco?", "seguridad"),
        ("Un índice de SQL en 40 segundos", "datos"),
        ("¿Cómo decide un programa qué hacer primero?", "fundamentos"),
        ("How insertion vs quick works, explained in 60 seconds", "algoritmos"),
        ("How heap vs works, explained in 60 seconds", "algoritmos"),
        ("How computer vision works, explained in 60 seconds", "ia"),
        ("¿Cómo funciona la visión por computadora?", "ia"),
        ("¿Cómo funciona dessin anime?", "otros"),
        ("Memoria de un dia en la via", "otros"),  # «ia» inside another word is not a match
    ],
)
def test_topic_from_the_title(title, topic):
    assert topic_of(title) == topic
    assert topic in TOPICS


def test_keywords_only_decide_when_the_title_says_nothing():
    assert topic_of("Explicado en 60 segundos", ["postgres", "sql"]) == "datos"
    assert topic_of("Cómo funciona Arduino", ["sql", "postgres"]) == "hardware"
    assert topic_of("", []) == "otros"


@pytest.mark.parametrize(
    ("hook", "kind"),
    [
        ("¿Cómo demuestra un agente que acertó?", "como"),
        ("¿Por qué el ray tracing necesita DLSS?", "por_que"),
        ("¿Skill o agente: cuál es la diferencia?", "pregunta"),
        ("¿Y si ordenar fuera solo barajar?", "pregunta"),
        ("Bubble sort tiene un problema: las tortugas.", "afirmacion"),
        ("Como ingeniero, esto te va a servir.", "afirmacion"),  # «como» without a question
    ],
)
def test_hook(hook, kind):
    assert hook_of(hook) == kind


@pytest.mark.parametrize(
    ("hour", "slot"),
    [(1, "noche"), (4, "noche"), (5, "manana"), (12, "manana"), (13, "tarde"), (19, "tarde"),
     (20, "noche"), (23, "noche")],
)  # fmt: skip
def test_slot(hour, slot):
    assert slot_of(datetime(2026, 12, 1, hour, 30)) == slot


def test_traits_of_a_storyboard():
    sb = FakeAuthor().write_storyboard(IDEA)
    traits = traits_of(sb)
    assert set(traits) == {
        "tema",
        "gancho",
        "largo_gancho",
        "segunda_escena",
        "guion",
        "patron",
        "estilo",
        "acabado",
        "clip",
    }
    assert traits["segunda_escena"] == sb.beats[1].kind
    assert all(traits[t] in VALUES[t] for t in traits)


def test_length_and_style_limits():
    sb = FakeAuthor().write_storyboard(IDEA)
    beat = sb.beats[1]

    def with_words(n: int):
        per = [n - (len(sb.beats) - 1)] + [1] * (len(sb.beats) - 1)
        beats = [
            b.model_copy(update={"narration_es": " ".join(["uno"] * k), "section": None})
            for b, k in zip(sb.beats, per, strict=True)
        ]
        return traits_of(sb.model_copy(update={"beats": beats}))["guion"]

    assert [with_words(n) for n in (88, 89, 100, 101)] == ["corto", "medio", "medio", "largo"]
    hook = {"hook_es": "Uno dos tres cuatro cinco seis"}
    assert traits_of(sb.model_copy(update=hook))["largo_gancho"] == "corto"
    hook = {"hook_es": "Uno dos tres cuatro cinco seis siete"}
    assert traits_of(sb.model_copy(update=hook))["largo_gancho"] == "largo"
    old = [
        b.model_copy(update={"section": None, "kind": "concept_flow"})
        if b.kind not in ("title_card", "cta", "code_reveal", "array_steps")
        else b.model_copy(update={"section": None})
        for b in sb.beats
    ]
    assert traits_of(sb.model_copy(update={"beats": old}))["estilo"] == "cajas"
    new = [*old[:1], beat.model_copy(update={"section": "Idea"}), *old[2:]]
    assert traits_of(sb.model_copy(update={"beats": new}))["estilo"] == "movimiento"


def test_every_value_has_words_for_edgar_and_for_the_author():
    for trait, values in VALUES.items():
        for value in values:
            es, en = describe(trait, value), describe_en(trait, value)
            assert es and en and "_" not in es, (trait, value)
