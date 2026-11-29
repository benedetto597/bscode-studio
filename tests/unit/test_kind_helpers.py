"""Pure helpers of the scene kinds (no Manim render needed)."""

from __future__ import annotations

import pytest

from bscode_studio.brand import DEFAULT_BRAND_DIR, load_brand
from bscode_studio.render.kinds.array_steps import ArrayView
from bscode_studio.render.kinds.title_card import MAX_LINES, SIZES, emphasis_spans, layout, wrap
from bscode_studio.storyboard.schema import ArrayOp


def test_wrap_greedy_and_never_splits_words():
    assert wrap("uno dos tres cuatro".split(), 8) == ["uno dos", "tres", "cuatro"]
    assert wrap(["extraordinario"], 4) == ["extraordinario"]  # overlong word gets its own line
    assert wrap([], 10) == []


def test_layout_short_text_uses_largest_size_one_line():
    lines, size = layout("Hola")
    assert lines == ["Hola"]
    assert size == SIZES[0]


def test_layout_long_text_shrinks_and_respects_max_lines():
    lines, size = layout("¿Dos punteros en 60 segundos?")
    assert len(lines) <= MAX_LINES
    assert size < SIZES[0]
    assert " ".join(lines) == "¿Dos punteros en 60 segundos?"


def test_layout_falls_back_to_smallest_size_when_nothing_fits():
    lines, size = layout(" ".join(["palabra"] * 40))
    assert size == SIZES[-1]
    assert " ".join(lines) == " ".join(["palabra"] * 40)


def test_emphasis_spans_case_insensitive_all_occurrences():
    text = "Dos punteros: punteros rapidos"
    assert emphasis_spans(text, ["PUNTEROS"]) == [(4, 12), (14, 22)]
    assert [text[a:b] for a, b in emphasis_spans(text, ["rapidos"])] == ["rapidos"]


def test_emphasis_spans_ignores_missing_empty_and_normalizes_spaces():
    assert emphasis_spans("hola mundo", ["nada", ""]) == []
    assert emphasis_spans("hola mundo", ["hola   mundo"]) == [(0, 10)]


@pytest.fixture(scope="module")
def brand():
    return load_brand(DEFAULT_BRAND_DIR / "brand.toml")


def test_array_view_swap_permutes_values_and_set_updates(brand):
    view = ArrayView([1, 2, 3, 4], brand)
    assert [v.text for v in view.values] == ["1", "2", "3", "4"]
    view.swap(ArrayOp(op="swap", i=0, j=3))
    assert [v.text for v in view.values] == ["4", "2", "3", "1"]
    view.swap(ArrayOp(op="swap", i=2, j=2))  # no-op swap
    assert [v.text for v in view.values] == ["4", "2", "3", "1"]
    view.set(ArrayOp(op="set", i=1, value=25))
    assert [v.text for v in view.values] == ["4", "25", "3", "1"]


def test_array_view_marks_only_current_cells(brand):
    view = ArrayView([1, 2, 3], brand)
    view.highlight(ArrayOp(op="highlight", i=0))
    assert view.active == {0}
    view.highlight(ArrayOp(op="highlight", i=2))
    assert view.active == {2}


def test_array_view_pointers_sharing_a_cell_stack_upward(brand):
    view = ArrayView([1, 2, 3], brand)
    view.pointer(ArrayOp(op="pointer", i=1, label="i"))
    view.pointer(ArrayOp(op="pointer", i=1, label="j"))
    view.pointer(ArrayOp(op="pointer", i=2, label="k"))
    spots = view._pointer_spots()
    assert spots["i"][0] == spots["j"][0] == view.cells[1].get_x()
    assert spots["j"][1] > spots["i"][1]  # newer pointer sits above the older one
    assert spots["k"][1] == pytest.approx(spots["i"][1])  # alone in its cell: bottom level
    view.pointer(ArrayOp(op="pointer", i=2, label="i"))  # i moves on top of k
    spots = view._pointer_spots()
    assert spots["i"][1] > spots["k"][1]
    assert spots["j"][1] == pytest.approx(spots["k"][1])  # j fell back to level 0
    assert len(view.pointers) == 3  # moved pointer reuses its mobject
