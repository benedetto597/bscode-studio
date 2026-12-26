"""Drawn scenes: the pieces, what an author may ask for and where everything goes."""

from __future__ import annotations

import itertools
import re
from importlib import resources

import pytest
from pydantic import ValidationError

from bscode_studio.render.html.art import Fill, resting
from bscode_studio.render.html.document import _jinja_env
from bscode_studio.render.html.kinds import REGISTRY
from bscode_studio.render.html.schedule import Timed
from bscode_studio.render.html.stage import ZONE_H, ZONE_W, layout, route
from bscode_studio.storyboard.art import ALIASES, FILLABLE, PIECES, piece
from bscode_studio.storyboard.schema import PARAM_MODELS

DRAWN = ("scene", "chart", "timeline", "versus")


def scene(**over) -> dict:
    return {
        "rows": [
            [{"id": "app", "art": "laptop", "label": "Tu app"}],
            [{"id": "ram", "art": "ram", "label": "RAM", "level": 0.2}],
        ],
        "steps": [
            {"do": "show", "who": ["app"]},
            {"do": "send", "who": "app", "to": "ram", "art": "file"},
            {"do": "fill", "who": "ram", "level": 1},
        ],
    } | over


def check(kind: str, params: dict):
    return PARAM_MODELS[kind].model_validate(params)


# --- pieces ------------------------------------------------------------------


def art_sources() -> dict[str, str]:
    folder = resources.files("bscode_studio.render.html").joinpath("templates", "art")
    return {f.name.split(".")[0]: f.read_text(encoding="utf-8") for f in folder.iterdir()}


def test_every_name_has_a_drawing_and_every_drawing_a_name():
    assert sorted(art_sources()) == sorted(PIECES)
    assert set(FILLABLE) <= set(PIECES) and set(ALIASES.values()) <= set(PIECES)
    assert not set(ALIASES) & set(PIECES)


def test_drawings_leave_the_colors_to_the_brand():
    for name, svg in art_sources().items():
        assert not re.search(r"#[0-9a-fA-F]{3,8}\b|\brgb|(fill|stroke)=", svg), name
        assert 'aria-hidden="true"' in svg, name


def test_only_the_fillable_pieces_change_with_their_level():
    env = _jinja_env()

    def draw(name: str, level: float) -> str:
        fill = Fill("t", level)
        return env.get_template(f"art/{name}.svg.j2").render(cell=fill.cell, needle=fill.needle)

    changing = {name for name in PIECES if draw(name, 0.0) != draw(name, 1.0)}
    assert changing == set(FILLABLE)


@pytest.mark.parametrize(
    ("asked", "found"),
    [("cpu", "cpu"), (" Robot ", "bot"), ("git_branch", "branch"), ("dragon", None), (None, None)],
)
def test_names_an_author_may_write(asked, found):
    assert piece(asked) == found


def test_a_level_lights_the_cells_in_order_and_puts_them_out_backwards():
    fill = Fill("t", 0.0)
    fill.to(Timed(1.0, 1.0), 1.0)
    fill.to(Timed(3.0, 1.0), 0.5)
    delays = [float(re.search(r"cell-on \S+ \S+ ([\d.]+)s", fill.cell(i, 4))[1]) for i in range(4)]
    assert delays == sorted(delays) and delays[0] == 1.0
    assert "cell-off" not in fill.cell(1, 4)
    assert "cell-off" in fill.cell(2, 4) and "cell-off" in fill.cell(3, 4)
    assert resting(None) is None


# --- what an author may ask for ------------------------------------------------


def test_the_four_scenes_can_be_asked_for_and_drawn():
    assert set(DRAWN) <= set(PARAM_MODELS) and set(DRAWN) <= set(REGISTRY)


def test_a_scene_accepts_one_name_or_a_list():
    params = check("scene", scene())
    assert [s.who for s in params.steps] == [["app"], ["app"], ["ram"]]


@pytest.mark.parametrize(
    ("over", "message"),
    [
        ({"steps": [{"do": "show", "who": "app"}] * 2}, "at least 3"),
        ({"steps": [{"do": "show", "who": "zzz"}] * 3}, "'zzz' is not an actor id"),
        ({"steps": [{"do": "link", "who": "app"}] * 3}, "link needs to"),
        ({"steps": [{"do": "link", "who": "app", "to": "app"}] * 3}, "two different actors"),
        ({"steps": [{"do": "fill", "who": "app", "level": 1}] * 3}, "'laptop' cannot fill"),
        ({"steps": [{"do": "fill", "who": "ram"}] * 3}, "fill needs level"),
        ({"steps": [{"do": "mark", "who": "app"}] * 3}, "ok, fail or warn"),
        ({"steps": [{"do": "focus", "who": ["app", "ram"]}] * 3}, "one actor"),
        ({"steps": [{"do": "say", "who": "app", "text": "x" * 19}] * 3}, "18 characters"),
        ({"steps": [{"do": "tag", "text": "ok"}] * 3}, "at most 2 tag"),
        ({"rows": [[{"id": "a", "art": "dragon", "label": "X"}]]}, "use one of: cpu"),
        ({"rows": [[{"id": "a", "art": "cpu", "label": "X"}] * 2]}, "must be different"),
        ({"hero": "zzz"}, "is not an actor"),
    ],
)
def test_a_wrong_scene_says_what_to_correct(over, message):
    with pytest.raises(ValidationError, match=re.escape(message)):
        check("scene", scene(**over))


def test_three_rows_leave_the_title_out_instead_of_failing():
    rows = [[{"id": i, "art": "cpu", "label": i}] for i in "abc"]
    steps = [{"do": "show", "who": i} for i in "abc"]
    assert check("scene", {"title": "Título", "rows": rows, "steps": steps}).title is None
    assert check("scene", scene(title="Título")).title == "Título"


def test_the_main_actor_is_the_named_one_then_the_one_in_focus_then_the_first():
    focus = {"do": "focus", "who": "ram"}
    steps = [*scene()["steps"], focus]
    assert check("scene", scene()).main.id == "app"
    assert check("scene", scene(steps=steps)).main.id == "ram"
    assert check("scene", scene(steps=steps, hero="app")).main.id == "app"


@pytest.mark.parametrize(
    ("params", "message"),
    [
        ({}, "either series or bars"),
        ({"series": [{"label": "a"}]}, "either shape or points"),
        ({"series": [{"label": "a", "shape": "log", "points": [1, 2, 3]}]}, "either shape"),
        (
            {"series": [{"label": "a", "shape": "log"}, {"label": "b", "points": [1, 2, 3]}]},
            "in every series",
        ),
        ({"series": [{"label": "a", "points": [1, -2, 3]}]}, "cannot be negative"),
        ({"bars": [{"label": "a", "value": 1}]}, "at least 2 bars"),
        ({"bars": [{"label": "a", "value": 0}, {"label": "b", "value": 0}]}, "over 0"),
    ],
)
def test_a_wrong_chart_says_what_to_correct(params, message):
    with pytest.raises(ValidationError, match=re.escape(message)):
        check("chart", params)


def test_a_decoration_that_does_not_exist_is_left_out():
    assert check("title_card", {"text": "Hola", "art": "dragon"}).art is None
    assert check("keyword", {"word": "Hola", "art": "robot"}).art == "bot"
    items = [{"value": 1, "label": "x", "art": "memory"}]
    assert check("stat", {"items": items}).items[0].art == "ram"


# --- where everything goes -----------------------------------------------------

SHAPES = [c for n in (1, 2, 3) for c in itertools.product((1, 2, 3), repeat=n) if sum(c) <= 6]


@pytest.mark.parametrize("counts", SHAPES)
@pytest.mark.parametrize("notes", [False, True])
@pytest.mark.parametrize("tags", [0, 1, 2])
def test_rows_fit_and_never_touch(counts, notes, tags):
    arcs = frozenset([0]) if counts[0] == 3 else frozenset()
    title = len(counts) < 3
    tags = min(tags, 1) if len(counts) == 3 else tags  # the plan shows them one at a time
    st = layout(counts, [notes] * len(counts), title=title, tags=tags, arcs=arcs)
    assert st.title_top >= 0 and st.bottom <= ZONE_H + 0.5
    assert min(s.size for s in st.spots) >= 48
    for s in st.spots:
        assert s.cx - s.width / 2 >= 0 and s.cx + s.width / 2 <= ZONE_W
    for row in range(1, len(counts)):
        above = max(s.bottom for s in st.spots if s.row == row - 1)
        assert min(s.top for s in st.spots if s.row == row) - above >= 34


def test_lines_leave_the_texts_alone():
    st = layout((3, 1), [True, False], title=False, tags=0, arcs=frozenset([0]))
    left, middle, right, low = st.spots
    side = route(left, middle)
    assert side.angle == 0 and side.end[0] < middle.cx - middle.size / 2
    assert route(middle, left).angle == 180
    down = route(middle, low)
    assert down.angle == 90 and middle.bottom < down.end[1] < low.top
    jump = route(left, right)
    ys = [float(y) for _, y in re.findall(r"([-\d.]+) ([-\d.]+)", jump.d)]
    assert max(ys) < middle.top
    assert (min(ys) + 3 * max(ys)) / 4 >= -40  # the curve reaches 3/4 of its handles
