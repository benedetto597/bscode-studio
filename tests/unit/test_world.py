"""The 3D world as data: what an author may write, what is sent back, and the times it gets."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from bscode_studio.brand import Brand
from bscode_studio.render.html.document import build_document
from bscode_studio.render.html.world_view import WorldView, plan_headline
from bscode_studio.storyboard.schema import Beat, Storyboard
from bscode_studio.voice.transcribe import Word
from bscode_studio.world.kit import bounds, check_world, footprint, load_kit, tidy
from bscode_studio.world.schema import World, world_json_schema
from bscode_studio.world.stills import seen_problems
from bscode_studio.world.store import WORLD_JSON, load_world, save_world
from bscode_studio.world.timeline import plan_world, tones

BRAND = Brand()


def _world(things=None, actions=None, **shot) -> dict:
    things = things or [
        {"id": "server", "model": "server"},
        {"id": "db", "model": "database", "at": [0, -5], "hidden": True},
    ]
    actions = [{"do": "drop", "who": "db"}] if actions is None else actions
    return {
        "things": things,
        "shots": [{"beat_id": "b1", "look": ["server"], "actions": actions} | shot],
    }


def _beat(beat_id: str, kind: str, params: dict, text: str = "Texto corto") -> Beat:
    return Beat.model_validate(
        {
            "id": beat_id,
            "kind": kind,
            "params": params,
            "narration_es": "uno dos tres",
            "narration_en": "one two three",
            "on_screen_text": text,
            "est_seconds": 4.0,
        }
    )


def _board() -> Storyboard:
    beats = [
        _beat("b1", "title_card", {"text": "¿Aguanta tu servidor?", "emphasis": ["servidor"]}),
        _beat("b2", "terminal", {"lines": [{"cmd": "ls"}]}),
        _beat("b3", "cta", {"repo_label": "github.com/x/y"}),
    ]
    return Storyboard.model_construct(beats=beats, accent="blue")


# --- the kit -----------------------------------------------------------------


def test_every_model_of_the_kit_stands_on_the_table_and_fits():
    for name, model in load_kit().items():
        x0, y0, z0, x1, y1, z1 = bounds(model.parts)
        assert -0.06 <= y0 <= 0.4, name
        assert max(x1 - x0, z1 - z0) <= 4.4 and y1 <= 4.2, name
        assert max(x1 - x0, y1 - y0, z1 - z0) >= 0.7, name
        assert abs(x0 + x1) < 1.4 and abs(z0 + z1) < 1.4, name  # it turns around its middle


def test_the_kit_never_paints_a_meaning_by_itself():
    """Orange says wrong and green says it works: only the author may say that."""
    for name, model in load_kit().items():
        painted = {p.tone for p in model.parts if p.finish != "glow"}
        assert not painted & {"warn", "green"}, name


# --- what an author may write ------------------------------------------------


def test_a_good_world_has_no_problems():
    assert check_world(World.model_validate(_world()), ["b1"]) == []


@pytest.mark.parametrize(
    ("actions", "message"),
    [
        ([{"do": "flow", "who": "server"}], "needs to"),
        ([{"do": "fill", "who": "server"}], "needs level"),
        ([{"do": "paint", "who": "server"}], "needs tone"),
        ([{"do": "drop", "who": "ghost"}], "is not a thing id"),
        ([{"do": "dance", "who": "server"}], "do"),
        ([{"do": "multiply", "who": "server", "n": 5000}], "between 2 and"),
    ],
)
def test_wrong_actions_say_what_is_wrong(actions, message):
    with pytest.raises(ValidationError, match=message):
        World.model_validate(_world(actions=actions))


@pytest.mark.parametrize(
    ("world", "message"),
    [
        (_world(things=[{"id": "server", "model": "unicorn"}], actions=[]), "does not exist"),
        (_world(actions=[{"do": "shake", "who": "db"}]), "bring it in first"),
        (_world(actions=[{"do": "open", "who": "server"}, {"do": "drop", "who": "db"},
                         {"do": "open", "who": "db"}]), "no lid"),  # fmt: skip
        (_world(actions=[], look=["db"]), "which is hidden"),
        (_world(things=[{"id": "server", "model": "server"},
                        {"id": "db", "model": "rack", "at": [0.5, 0]}]), "inside the other"),
    ],
)  # fmt: skip
def test_worlds_that_cannot_be_drawn_are_sent_back(world, message):
    assert message in "; ".join(check_world(World.model_validate(world), ["b1"]))


def test_every_beat_gets_exactly_one_shot():
    world = World.model_validate(_world())
    assert "beat b2 needs exactly one shot" in check_world(world, ["b1", "b2"])
    assert "there is no such beat" in "; ".join(check_world(world, ["b9"]))


def test_things_left_one_inside_the_other_are_moved_apart():
    crowded = _world(
        things=[
            {"id": "server", "model": "server"},
            {"id": "db", "model": "rack", "at": [0.5, 0]},
        ],
        actions=[],
    )
    fixed = tidy(World.model_validate(crowded))
    a, b = (footprint(t) for t in fixed.things)
    assert b[0] >= a[2] - 0.13


def test_own_parts_are_only_basic_shapes_without_colours():
    part = {"shape": "box", "size": [1, 1, 1], "tone": "#ff0000"}
    with pytest.raises(ValidationError):
        World.model_validate(_world(things=[{"id": "server", "parts": [part]}], actions=[]))
    with pytest.raises(ValidationError):
        World.model_validate(_world(things=[{"id": "server"}], actions=[]))


def test_the_answer_schema_has_no_references():
    raw = json.dumps(world_json_schema())
    assert "$ref" not in raw and len(raw) < 9000
    assert "prefixItems" not in raw  # the claude CLI refuses the whole schema because of it


# --- times and colours -------------------------------------------------------


def test_actions_happen_on_their_words_and_inside_their_scene():
    actions = [{"do": "drop", "who": "db", "word": "memoria"}, {"do": "shake", "who": "server"}]
    words = [Word("la", 0.2, 0.4, 1), Word("Memoria,", 2.0, 2.4, 1)]
    plan = plan_world(
        World.model_validate(_world(actions=actions)), _board(), [4, 4, 4], BRAND, fps=30,
        words=words,
    )  # fmt: skip
    drop, shake = plan["shots"][0]["actions"]
    assert drop["t"] == pytest.approx(1.85, abs=0.04)
    assert drop["t"] <= shake["t"] and shake["t"] + shake["d"] <= 4.0
    assert "word" not in drop


def test_a_world_only_has_the_colours_of_the_brand():
    palette = tones(BRAND)
    assert palette["blue"] == BRAND.accent
    assert (palette["warn"], palette["green"]) == (BRAND.warn, BRAND.accent2)
    for name, color in palette.items():  # everything else is blue or almost black
        r, g, b = (int(color[i : i + 2], 16) for i in (1, 3, 5))
        assert name in ("warn", "green") or b >= max(r, g), name


# --- inside the document -----------------------------------------------------


def _html(**kw) -> str:
    return build_document(_board(), [4.0, 4.0, 4.0], BRAND, fps=30, **kw)


def test_without_a_world_the_document_does_not_change():
    assert _html(world=None) == _html()
    assert "world" not in _html().split("</style>")[1].split("</head>")[1]


def test_a_world_scene_is_its_headline_and_the_rest_go_over_it():
    view = WorldView(World.model_validate(_world()), frozenset({"b1"}), samples=5, scale=0.5)
    html = _html(world=view)
    first, second, _ = html.split("<section")[1:]
    assert 'data-samples="5"' in html and 'src="world/three.min.js"' in html
    assert "w-key" in first and "w-dim" not in first
    assert "w-dim" in second
    raw = html.split('id="world-data">')[1].split("</script>")[0]
    data = json.loads(raw)
    assert data["shots"][0]["safe"][0] > 150  # the world stays under the headline
    assert data["dims"] == [[4.4, 8.0], [8.4, 12.0]]


def test_text_in_a_world_cannot_close_its_script():
    label = "</script><b>"
    world = _world(things=[{"id": "server", "model": "server", "label": label}], actions=[])
    view = WorldView(World.model_validate(world), frozenset({"b1"}))
    assert label not in _html(world=view)


def test_the_hook_can_be_read_from_the_first_frame():
    ctx = plan_headline(_board().beats[0], 0.0, 3.0, 30)
    assert ctx["opening"] and all(w["at"] == 0 for w in ctx["words"])


def test_a_long_hook_leaves_room_for_the_world():
    text = "¿Por qué tu computadora se pone lenta cuando abres muchas pestañas del navegador?"
    ctx = plan_headline(_beat("b1", "title_card", {"text": text}), 0.0, 3.0, 30)
    assert ctx["free"][1] - ctx["free"][0] >= 260


# --- on disk and review ------------------------------------------------------


def test_a_world_survives_the_disk_and_a_broken_one_is_ignored(tmp_path):
    world = World.model_validate(_world())
    save_world(tmp_path, world)
    assert load_world(tmp_path) == world
    (tmp_path / WORLD_JSON).write_text('{"things": []}', encoding="utf-8")
    assert load_world(tmp_path) is None
    assert load_world(tmp_path / "nothing") is None


def test_the_review_says_what_cannot_be_seen():
    seen = {"beat_id": "b1", "id": "bot", "hidden": 73, "by": "cache", "width": 30, "height": 20}
    fine = seen | {"id": "db", "hidden": 10}
    small = seen | {"id": "key", "hidden": 0, "by": None, "width": 4, "height": 5}
    problems = seen_problems([seen, fine, small])
    assert problems[0] == "scene b1: bot is 73% behind cache"
    assert len(problems) == 2 and "tiny" in problems[1]
