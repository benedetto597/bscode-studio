"""Scripts take turns: patterns and drawings of the last videos are told to the author."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from bscode_studio.authoring.base import storyboard_prompt
from bscode_studio.authoring.fake import FakeAuthor
from bscode_studio.db.models import Draft, LocalIdea
from bscode_studio.domain.enums import DraftState
from bscode_studio.ideas.local import add_local_idea
from bscode_studio.ideas.models import Idea
from bscode_studio.learning.plan import guide
from bscode_studio.learning.variety import pieces_of, seen_lately
from bscode_studio.storyboard.patterns import PATTERNS, pattern_key
from bscode_studio.storyboard.schema import PARAM_MODELS, PatternName, Storyboard

NOW = datetime(2026, 12, 31, 12, tzinfo=UTC)
IDEA = Idea("i1", "", "youtube", "educacion", "es", "Índices", [], [], 0.0, "new", "manual")


def script(pattern: str | None, *art: str) -> Storyboard:
    sb = FakeAuthor().write_storyboard(IDEA)
    rows = [[{"id": f"a{i}", "art": a, "label": a[:14]} for i, a in enumerate(art)]]
    beat = sb.beats[1].model_copy(
        update={
            "kind": "scene",
            "params": {"rows": rows, "steps": [{"do": "show", "who": "a0"}] * 3},
        }
    )
    return sb.model_copy(update={"pattern": pattern, "beats": [sb.beats[0], beat, *sb.beats[2:]]})


@pytest.fixture
def svc(make_svc):
    svc = make_svc({})
    drafts = [
        ("d1", script("trucos", "server", "cat"), DraftState.awaiting_voice, 1),
        ("d2", script("invisible", "server", "duck"), DraftState.awaiting_voice, 2),
        ("d3", script("trucos", "server", "duck"), DraftState.awaiting_voice, 3),
        ("bad", script("escala", "moon", "duck"), DraftState.rejected, 4),
        ("now", script("escala", "moon"), DraftState.authoring, 5),
    ]
    with svc.session_factory() as s:
        for ident, sb, state, day in drafts:
            s.add(
                Draft(
                    id=ident,
                    idea_id=ident,
                    idea_source="manual",
                    content_line="educacion",
                    state=state,
                    storyboard_json=sb.model_dump_json(),
                    created_at=datetime(2026, 12, day, tzinfo=UTC),
                )
            )
        s.commit()
    return svc


def test_what_the_last_videos_share(svc):
    with svc.session_factory() as s:
        art, patterns = seen_lately(s, "now")
    assert {"server", "duck"} <= set(art) and art[0] == "server"
    assert "cat" not in art and "moon" not in art
    assert patterns == ("trucos", "invisible")  # newest first, without repeats
    assert "server" in pieces_of(script(None, "server"))


def test_the_author_is_told_what_to_vary(svc):
    idea = guide(svc.session_factory, svc.settings, "now", IDEA, NOW)
    prompt = storyboard_prompt(idea, None, None)
    assert "Seen a lot in the last videos" in prompt and "duck" in prompt
    assert "The last videos used `trucos`, `invisible`" in prompt
    for key in PATTERNS:
        assert f"- `{key}`" in prompt
    assert "$pattern" not in prompt and "$art" not in prompt


def test_edgar_can_choose_how_it_is_told(svc):
    with svc.session_factory() as s:
        idea = add_local_idea(s, "Memoria", [], pattern="por_dentro")
        assert s.scalar(select(LocalIdea.id)) == idea.id
    assert idea.pattern == "por_dentro"
    prompt = storyboard_prompt(
        guide(svc.session_factory, svc.settings, "now", idea, NOW), None, None
    )
    assert "Edgar asked for `por_dentro`" in prompt and "The last videos used" not in prompt
    assert IDEA.pattern is None


def test_the_list_is_closed_and_every_scene_exists():
    assert set(PATTERNS) == set(PatternName.__args__)
    for p in PATTERNS.values():
        assert set(p.scenes) <= set(PARAM_MODELS)
    assert pattern_key("Por dentro") == "por_dentro" and pattern_key("otro") is None
    sb = FakeAuthor().write_storyboard(IDEA).model_dump(mode="json")
    assert Storyboard.model_validate(sb | {"pattern": "desconocido"}).pattern is None
    assert Storyboard.model_validate(sb | {"pattern": "escala"}).pattern == "escala"
