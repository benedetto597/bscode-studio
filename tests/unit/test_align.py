"""Alignment of storyboard narration against whisper words (synthetic Word lists)."""

from __future__ import annotations

import pytest

from bscode_studio.voice.align import LOW_CONFIDENCE, Word, align, normalize, nudge


def words(text: str, start: float = 0.0, step: float = 0.4) -> list[Word]:
    return [
        Word(text=t, start=start + i * step, end=start + (i + 1) * step, prob=0.9)
        for i, t in enumerate(text.split())
    ]


BEATS = ["hola mundo esto es", "una prueba de alineacion", "gracias por ver todo"]
SPOKEN = " ".join(BEATS)


def _contiguous(t, total):
    assert t[0].start == 0
    assert t[-1].end == pytest.approx(total)
    for a, b in zip(t, t[1:], strict=False):
        assert a.end == b.start
    assert all(x.end - x.start > 0 for x in t)


def test_normalize():
    assert normalize("¿Árbol,") == "arbol"
    assert normalize("O(n") == "on"
    assert normalize("SQL.") == "sql"


def test_exact_match():
    w = words(SPOKEN)
    total = 12 * 0.4 + 0.5
    t = align(BEATS, w, total)
    assert [x.confidence for x in t] == [1.0, 1.0, 1.0]
    assert t[0].start == 0
    assert t[1].start == pytest.approx(w[4].start)
    assert t[2].start == pytest.approx(w[8].start)
    _contiguous(t, total)
    assert [len(x.words) for x in t] == [4, 4, 4]


def test_adlib_stays_in_beat():
    spoken = "hola mundo bueno la verdad esto es una prueba de alineacion gracias por ver todo"
    w = words(spoken)
    t = align(BEATS, w, 6.0)
    assert t[0].confidence >= LOW_CONFIDENCE
    assert {"bueno", "verdad"} <= {x.text for x in t[0].words}


def test_number_spoken_as_words_is_low_confidence():
    beats = ["hola mundo esto es", "estamos en 2026 ya", "gracias por ver todo"]
    spoken = "hola mundo esto es estamos en dos mil veintiseis ya gracias por ver todo"
    w = words(spoken)
    total = len(w) * 0.4
    t = align(beats, w, total)
    assert t[1].confidence < LOW_CONFIDENCE
    assert t[1].end - t[1].start > 0
    _contiguous(t, total)


def test_missing_beat_gets_proportional_duration():
    beats = [
        "hola mundo esto es",
        "palabras que nunca se dijeron aqui jamas",
        "gracias por ver todo",
    ]
    w = words("hola mundo esto es gracias por ver todo")
    t = align(beats, w, 8.0)
    assert t[1].confidence == 0
    assert t[1].end - t[1].start > 0
    _contiguous(t, 8.0)


def test_fuzzy_variant_counts_as_match():
    t = align(["el arbol grande"], words("el árbol grandee"), 2.0)
    assert t[0].confidence == 1.0


def test_empty_beat_text_and_no_words():
    t = align(["", "uno dos tres"], words("uno dos tres"), 3.0)
    assert t[0].confidence == 1.0
    _contiguous(t, 3.0)
    t = align(["uno dos", "tres cuatro cinco y seis"], [], 6.0)
    assert [x.confidence for x in t] == [0, 0]
    assert t[0].end == pytest.approx(6.0 * 2 / 7)
    _contiguous(t, 6.0)


def test_min_span_enforced_when_words_collide():
    w = [Word("a", 0.0, 0.0, 0.9), Word("b", 0.0, 0.0, 0.9), Word("c", 0.0, 0.1, 0.9)]
    t = align(["a", "b", "c"], w, 5.0)
    assert all(x.end - x.start >= 1.0 for x in t)
    _contiguous(t, 5.0)


def test_nudge_moves_boundary_and_clamps():
    w = words(SPOKEN)
    t = align(BEATS, w, 5.0)
    b = t[0].end
    n = nudge(t, 0, 0.5)
    assert n[0].end == pytest.approx(b + 0.5) == n[1].start
    assert n[2] == t[2]
    far = nudge(t, 0, -100.0)
    assert far[0].end - far[0].start == pytest.approx(1.0)
    far = nudge(t, 0, 100.0)
    assert far[1].end - far[1].start == pytest.approx(1.0)


def test_missing_beat_starts_after_previous_beats_last_word():
    beats = ["el modelo de datos es simple", "una tabla de usuarios con indices", "gracias por ver"]
    t = align(beats, words("el modelo de datos es simple gracias por ver"), 6.0)
    assert len(t[0].words) == 6
    assert t[0].end == pytest.approx(6 * 0.4)
    _contiguous(t, 6.0)


def test_stray_match_does_not_anchor_beat():
    beats = ["uno dos tres cuatro", "cinco seis siete ocho de nueve", "fin del video"]
    spoken = "uno dos tres cuatro de fin del video"
    t = align(beats, words(spoken), 6.0)
    assert t[1].confidence < 0.3
    assert t[2].start == pytest.approx(2.6)  # min span pushes it past the word at 2.0
    assert t[1].start == pytest.approx(1.6)
    _contiguous(t, 6.0)
