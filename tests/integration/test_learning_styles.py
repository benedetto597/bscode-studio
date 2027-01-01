"""The style of the scenes is one more thing the studio learns from."""

from __future__ import annotations

from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest
from conftest import NOW
from learning_support import AFTERNOON, IA, NIGHT, publish_history, publish_short, storyboard
from sqlalchemy import select

from bscode_studio.db.models import Draft
from bscode_studio.db.session import record_event
from bscode_studio.learning import explain
from bscode_studio.learning.brief import AUTHOR_TRAITS, EXPERIMENTS
from bscode_studio.learning.plan import style_hints
from bscode_studio.learning.store import draft_traits, load_learned
from bscode_studio.learning.traits import TRAIT_LABELS, VALUES, describe, traits_of
from bscode_studio.pipeline.choice import AI_EVENT, STYLE_EVENT
from bscode_studio.visuals.spec import Engine
from bscode_studio.visuals.styles import keys

TZ = ZoneInfo("America/Tegucigalpa")


def _style(session, draft_id, scenes, clips="") -> None:
    record_event(session, draft_id, STYLE_EVENT, {"scenes": scenes, "clips": clips})
    session.flush()


def test_the_traits_say_how_the_scenes_and_the_clips_are():
    sb = storyboard(IA)
    usual, drawn = traits_of(sb), traits_of(sb, scenes="papel", clips="camara")
    assert (usual["acabado"], usual["clip"]) == ("catalogo", "sin_clip")
    assert (drawn["acabado"], drawn["clip"]) == ("papel", "camara")
    assert {k: v for k, v in usual.items() if k not in ("acabado", "clip")} == {
        k: v for k, v in drawn.items() if k not in ("acabado", "clip")
    }


def test_every_style_of_the_panel_has_its_value_and_its_words():
    assert set(VALUES["acabado"]) == {"catalogo", *keys(Engine.claude), *keys(Engine.gemini)}
    assert set(VALUES["clip"]) == {"sin_clip", *keys(Engine.huggingface)}
    assert TRAIT_LABELS["acabado"] == "Estilo de las escenas" and TRAIT_LABELS["clip"] == "Clips"
    assert describe("acabado", "catalogo") == "escenas con los dibujos del catálogo"
    assert describe("acabado", "maqueta_3d") == "escenas en estilo Maqueta 3D"
    assert describe("clip", "camara") == "clips de estilo Cámara"
    assert describe("clip", "sin_clip") == "sin clips de IA"


def test_the_script_author_is_never_asked_for_a_style():
    assert not {"acabado", "clip"} & {*AUTHOR_TRAITS, *(trait for trait, _ in EXPERIMENTS)}


@pytest.fixture
def session(make_svc):
    svc = make_svc()
    with svc.session_factory() as s:
        yield s


def test_the_style_comes_from_what_the_video_really_showed(session):
    publish_history(session, each=1)
    first, second = session.scalars(select(Draft).order_by(Draft.created_at, Draft.id))
    _style(session, first.id, "mixto")
    _style(session, first.id, "papel", "ambiente")  # the last one counts
    seen = {
        o.draft_id: (o.traits["acabado"], o.traits["clip"])
        for o in load_learned(session, TZ, NOW + timedelta(days=60)).observations
    }
    assert seen == {first.id: ("papel", "ambiente"), second.id: ("catalogo", "sin_clip")}
    assert draft_traits(session, first)["acabado"] == "papel"
    record_event(session, second.id, AI_EVENT, {"engines": ["claude"]})  # before the styles
    session.flush()
    assert draft_traits(session, second)["acabado"] == "maqueta_3d"


def test_a_draft_without_a_script_has_no_traits(session):
    draft = Draft(idea_id="a", idea_source="radar", content_line="terminal", storyboard_json="{}")
    session.add(draft)
    session.flush()
    assert draft_traits(session, draft) is None


def _mixed_wins(session) -> list[str]:
    ids = []
    for i in range(12):
        at, good = (NIGHT if i % 2 else AFTERNOON) + timedelta(days=i), i % 4 < 2
        ids.append(
            publish_short(session, f"v{i}", storyboard(IA), stayed=75 if good else 15, at=at)
        )
        _style(session, ids[i], "mixto" if good else "maqueta_3d")
    return ids


def test_a_style_that_holds_more_people_is_noticed(session):
    ids = _mixed_wins(session)
    learned = load_learned(session, TZ, NOW + timedelta(days=60))
    better = [row.text for row in explain.effect_rows(learned.model, better=True)]
    assert "Escenas en estilo Mixto" in better
    lines = explain.compare(learned, draft_traits(session, session.get(Draft, ids[0])))
    assert any(line.startswith("A favor: escenas en estilo Mixto") for line in lines)


def test_whoever_chooses_the_style_hears_only_about_what_is_offered(make_svc):
    svc, later = make_svc(), NOW + timedelta(days=60)

    def hints(*offered):
        return style_hints(svc.session_factory, svc.settings, later, offered)

    assert hints("mixto", "maqueta_3d") == ""  # nothing published yet
    with svc.session_factory() as s:
        _mixed_wins(s)
        s.commit()
    assert "`mixto` held viewers better than the rest" in hints("mixto", "ilustracion_2d")
    assert "maqueta_3d" not in hints("mixto", "ilustracion_2d")
    assert hints("ilustracion_2d") == ""
