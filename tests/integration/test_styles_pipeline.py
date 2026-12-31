"""The style of a draft: chosen, kept, changed, mixed scene by scene, and what it cost."""

from __future__ import annotations

import pytest
from test_ai_draft_pipeline import Maker
from test_world_draft import ALL, CLAUDE, Author, _draft, _engines, studio  # noqa: F401

from bscode_studio.db.session import record_event
from bscode_studio.domain.enums import DraftState
from bscode_studio.pipeline import style_hints
from bscode_studio.pipeline.ai_draft import create_ai_draft
from bscode_studio.pipeline.batch import author_existing, duplicate_draft, regenerate
from bscode_studio.pipeline.choice import AI_EVENT, choice_of, free_styles, look_in
from bscode_studio.pipeline.cost import costs_of
from bscode_studio.pipeline.restyle import restyle
from bscode_studio.pipeline.visual_edits import redo_visual
from bscode_studio.pipeline.visuals import visual_notes
from bscode_studio.storyboard.schema import Beat
from bscode_studio.visuals.direct import Direction, direct, mix
from bscode_studio.visuals.spec import Engine, VisualError
from bscode_studio.visuals.store import load_visuals
from bscode_studio.world.store import load_world

MIXED = {"claude": "mixto"}


class Director(Author):
    """Chooses ``style`` when it may, and shows the scenes of ``flat`` with the catalogue."""

    def __init__(self, style="mixto", flat=("b2",), **kw):
        super().__init__(**kw)
        self.style, self.flat, self.offered, self.hints = style, flat, [], []

    def choose_look(self, sb, beats, styles, looks, error=None, hints=""):
        self.offered.append(tuple(styles))
        self.hints.append(hints)
        if self.style == "fails":
            raise RuntimeError("no answer")
        scenes = [
            {"beat_id": b.id, "look": "catalog" if b.id in self.flat else "3d"} for b in beats
        ]
        style = self.style if self.style in styles else styles[0]
        return Direction.model_validate({"style": style, "scenes": scenes})


def _look(svc, draft_id):
    with svc.session_factory() as s:
        look = look_in(s, draft_id)
    return look.scenes, look.clips


def _another(svc, idea, styles=None, engines=CLAUDE) -> str:
    draft_id = create_ai_draft(svc, idea, "radar", engines, styles)
    author_existing(svc, draft_id, None)
    return draft_id


# --- chosen and kept ----------------------------------------------------------------------


def test_automatic_is_decided_once_and_the_draft_keeps_it(studio):  # noqa: F811
    svc, draft_id = studio(Director("mixto"))
    choice = choice_of(svc, draft_id)
    assert (choice.asked, choice.used) == ({Engine.claude: "auto"}, {Engine.claude: "mixto"})
    assert _look(svc, draft_id) == ("mixto", "")
    svc.author.style = "maqueta_3d"
    regenerate(svc, draft_id, "otra")
    copy = duplicate_draft(svc, draft_id)
    author_existing(svc, copy, None)
    assert [choice_of(svc, d).style(Engine.claude) for d in (draft_id, copy)] == ["mixto"] * 2
    assert svc.author.offered[1:] == [("mixto",), ("mixto",)]  # only the scenes are decided again


def test_automatic_does_not_repeat_the_last_video(studio):  # noqa: F811
    svc, first = studio(Director("mixto"))
    second = _another(svc, "b")
    assert "mixto" not in svc.author.offered[1]
    assert _look(svc, second)[0] == "maqueta_3d"
    assert "maqueta_3d" not in free_styles(svc, "new", Engine.claude)
    assert free_styles(svc, second, Engine.claude) == ("ilustracion_2d",)  # nor the one it has


def test_whoever_chooses_hears_what_worked(studio, monkeypatch):  # noqa: F811
    monkeypatch.setattr(style_hints, "style_hints", lambda sf, s, now, styles: f"seen {styles[0]}")
    svc, _ = studio(Director("mixto"))
    assert svc.author.hints == ["seen maqueta_3d"]
    _another(svc, "b", {"claude": "mixto"})
    assert svc.author.hints[1:] == [""]  # there was nothing to choose


def test_a_chosen_style_is_not_asked_about(studio):  # noqa: F811
    svc, draft_id = studio(Director("mixto"), styles={"claude": "maqueta_3d"})
    assert svc.author.offered == []
    assert _look(svc, draft_id) == ("maqueta_3d", "")


def test_without_an_answer_there_is_a_video_anyway(studio):  # noqa: F811
    svc, draft_id = studio(Director("fails"))
    assert _draft(svc, draft_id).state == DraftState.awaiting_voice
    assert _look(svc, draft_id)[0] == "maqueta_3d"


def test_a_draft_from_before_the_styles_stays_as_it_was(studio):  # noqa: F811
    svc, draft_id = studio()
    with svc.session_factory() as s:
        record_event(s, draft_id, AI_EVENT, {"engines": ["claude", "gemini", "huggingface"]})
        s.commit()
    choice = choice_of(svc, draft_id)
    assert {e.value: choice.style(e) for e in Engine} == {
        "claude": "maqueta_3d",
        "gemini": "objeto_3d",
        "huggingface": "accion",
    }


def test_an_unknown_style_takes_no_idea(studio):  # noqa: F811
    svc, _ = studio()
    with pytest.raises(ValueError, match="unknown style"):
        create_ai_draft(svc, "b", "radar", CLAUDE, {"claude": "papel"})
    assert _another(svc, "b")


# --- mixed --------------------------------------------------------------------------------


def _beats(*kinds) -> list[Beat]:
    params = {"stat": {"value": 5}, "list": {"items": ["uno", "dos"]}}
    return [
        Beat.model_construct(id=f"b{i}", kind=k, params=params.get(k, {}))
        for i, k in enumerate(kinds, 1)
    ]


def test_a_mixed_video_opens_and_closes_in_3d_and_is_really_mixed():
    beats = _beats("title_card", "scene", "list", "scene", "keyword")
    looks = ("3d", "catalog")
    assert list(mix(beats, {}, looks).values()) == ["3d", "3d", "catalog", "3d", "3d"]
    everything_flat = {b.id: "catalog" for b in beats}
    assert list(mix(beats, everything_flat, looks).values()) == ["3d", *["catalog"] * 3, "3d"]
    everything_3d = {b.id: "3d" for b in beats}
    assert list(mix(beats, everything_3d, looks).values()).count("catalog") == 1


def test_a_script_too_short_to_be_mixed_is_one_world():
    beats = _beats("title_card", "scene")
    assert direct(Director("mixto"), None, beats, ("maqueta_3d", "mixto"), ("3d", "catalog")) == (
        "maqueta_3d",
        {},
    )


def test_the_scenes_left_out_are_the_usual_ones_over_the_same_world(studio):  # noqa: F811
    svc, draft_id = studio(Director(flat=("b2",)), styles=MIXED)
    drawn = _engines(svc, draft_id)
    assert "b2" not in drawn and {"b1", "b4"} <= set(drawn)
    assert "b2" not in {s.beat_id for s in load_world(svc.media_dir(draft_id)).shots}
    assert {v.style for v in load_visuals(svc.media_dir(draft_id)).values()} == {"3d"}


def test_one_scene_goes_from_3d_to_the_catalogue_and_back(studio):  # noqa: F811
    svc, draft_id = studio(Director(flat=("b2",)), styles=MIXED)
    redo_visual(svc, draft_id, "b2", look="3d")
    assert "b2" in _engines(svc, draft_id)
    assert "has no shot yet" in svc.author.requests[-1]
    redo_visual(svc, draft_id, "b2", look="catalog")
    assert "b2" not in _engines(svc, draft_id)
    assert _look(svc, draft_id) == ("mixto", "")


# --- changed ------------------------------------------------------------------------------


def test_changing_the_style_keeps_the_script_and_makes_the_scenes_again(studio):  # noqa: F811
    svc, draft_id = studio(Director("maqueta_3d"), engines=ALL)
    script, renders = _draft(svc, draft_id).storyboard_json, len(svc.render.calls)
    restyle(svc, draft_id, CLAUDE, MIXED)
    assert _draft(svc, draft_id).storyboard_json == script
    assert len(svc.render.calls) == renders + 1
    assert "b2" not in _engines(svc, draft_id)
    choice = choice_of(svc, draft_id)
    assert (choice.engines, choice.style(Engine.claude)) == (CLAUDE, "mixto")
    assert _look(svc, draft_id) == ("mixto", "")
    assert not list(svc.media_dir(draft_id).glob(".style-*"))


def test_from_claude_to_pictures_nothing_of_the_world_is_left(studio):  # noqa: F811
    svc, draft_id = studio(Director("maqueta_3d"), engines=ALL, maker=Maker())
    restyle(svc, draft_id, frozenset({Engine.gemini}), {"gemini": "papel"})
    assert set(_engines(svc, draft_id).values()) == {"gemini"}
    assert load_world(svc.media_dir(draft_id)) is None


def test_a_style_that_fails_leaves_everything_as_it_was(studio):  # noqa: F811
    svc, draft_id = studio(Director("maqueta_3d"), engines=ALL)
    before = (_engines(svc, draft_id), choice_of(svc, draft_id), len(svc.render.calls))
    svc.author.first = None  # Claude does not answer
    with pytest.raises(VisualError, match="no se pudo cambiar: Claude no pudo"):
        restyle(svc, draft_id, ALL, MIXED)
    after = (_engines(svc, draft_id), choice_of(svc, draft_id), len(svc.render.calls))
    assert after == before
    assert svc.visual_maker.calls == []  # no other engine takes over: he asked for this one
    assert visual_notes(svc, draft_id) == {}


# --- what it costs ------------------------------------------------------------------------


def test_every_time_something_is_made_its_cost_is_saved(studio):  # noqa: F811
    svc, draft_id = studio(Director("maqueta_3d"))
    redo_visual(svc, draft_id, "b2", "más grande")
    restyle(svc, draft_id, CLAUDE, MIXED)
    costs = costs_of(svc, draft_id)
    assert [c["what"] for c in costs] == ["draft", "scene", "style"]
    assert all(c["seconds"] >= 0 and "claude_out" in c for c in costs)
