"""Which ideas the nightly batch turns into drafts, with and without results to learn from."""

from __future__ import annotations

import json
import sqlite3

import pytest
from conftest import NOW, radar_status
from learning_support import publish_history
from sqlalchemy import select

from bscode_studio.authoring.base import AuthorError
from bscode_studio.db.models import Draft, LocalIdea
from bscode_studio.domain.enums import DraftState
from bscode_studio.ideas.local import add_local_idea
from bscode_studio.pipeline.batch import regenerate, run_batch

TITLE = "¿Cómo funciona {}? Explicado en 60 segundos"
TAGS = ["arduino tutorial", "beginner arduino project", "cartoon"]
VIDEOS = ["https://y/1", "https://y/2"]


def _radar(svc, *ideas: tuple[str, str, float, list[str], list[str]]) -> None:
    """Replace the radar queue with (id, title, score, keywords, urls)."""
    conn = sqlite3.connect(svc.settings.radar_db_path)
    conn.execute("DELETE FROM ideas")
    conn.executemany(
        "INSERT INTO ideas VALUES"
        " (?,'2026-11-24T00:00:00Z','youtube','educacion','es',?,?,?,?,'new')",
        [
            (
                i,
                title,
                json.dumps(kws),
                json.dumps([{"type": "url", "url": u} for u in urls]),
                score,
            )
            for i, title, score, kws, urls in ideas
        ],
    )
    conn.commit()
    conn.close()


def _manual(svc, title: str, keywords: list[str]) -> str:
    with svc.session_factory() as s:
        return add_local_idea(s, title, keywords).id


def _picked(svc, draft_ids: list[str]) -> list[str]:
    with svc.session_factory() as s:
        return [s.get(Draft, d).idea_id for d in draft_ids]


def _arduino() -> list[tuple[str, str, float, list[str], list[str]]]:
    """The noise of 2026-12-20: many tags of two videos from one channel, all with one score."""
    return [
        ("watch", TITLE.format("avec the watch"), 79.6, ["avec", "the", "watch", *TAGS], VIDEOS),
        ("cartoon", TITLE.format("cartoon"), 79.6, [*TAGS, "coding project"], VIDEOS),
        ("arduino", TITLE.format("beginner arduino project"), 79.6, ["beginner", *TAGS], VIDEOS),
        ("oled", TITLE.format("chain ia oled"), 79.6, ["chain", "ia", "oled", *TAGS], VIDEOS),
    ]


@pytest.fixture(params=["first nights", "with results"])
def svc(request, make_svc):
    """Both ways of choosing: before there is enough to learn from and after."""
    svc = make_svc({})
    if request.param == "with results":
        with svc.session_factory() as s:
            publish_history(s)
            s.commit()
    return svc


def test_a_new_manual_idea_enters_the_next_batch(svc):
    _radar(
        svc,
        ("gpu", "Qué hace una GPU", 100.0, ["gpu"], []),
        ("llm", "Cómo piensa un LLM", 100.0, ["llm"], []),
    )
    mine = _manual(svc, "estructuras de datos", ["lista enlazada", "nodo", "grafo", "arbol"])
    picked = _picked(svc, run_batch(svc, NOW))
    assert picked[0] == mine and len(picked) == 2


def test_a_manual_idea_enters_even_if_it_looks_like_a_recent_draft(svc):
    _radar(svc, ("gpu", "Qué hace una GPU", 90.0, ["gpu"], []))
    first = run_batch(svc, NOW)
    with svc.session_factory() as s:
        used = json.loads(s.get(Draft, first[0]).storyboard_json)["keywords"]
    mine = _manual(svc, "Otra vuelta al mismo tema", used)
    assert _picked(svc, run_batch(svc, NOW)) == [mine]


def test_one_night_never_repeats_a_subject(svc):
    svc.settings.drafts_per_batch = 3
    _radar(
        svc,
        *_arduino(),
        ("heap", "How heap sort works", 60.0, ["heap", "sort"], ["https://y/8"]),
        ("sql", "Un índice de SQL", 55.0, ["sql", "btree"], ["https://y/9"]),
    )
    picked = _picked(svc, run_batch(svc, NOW))
    assert len(picked) == 3 and {"heap", "sql"} < set(picked)


def test_a_short_batch_is_better_than_a_repeated_one(svc):
    svc.settings.drafts_per_batch = 3
    _radar(svc, *_arduino())
    assert len(run_batch(svc, NOW)) == 1


@pytest.mark.parametrize("share", [0.0, 1.0])
def test_ideas_without_a_theme_are_the_last_resort(svc, share):
    """Following what worked or trying something new, noise never goes before a real theme."""
    svc.settings.explore_share = share
    _radar(
        svc,
        ("noise1", TITLE.format("avec the watch"), 95.0, ["avec", "the", "watch"], []),
        ("noise2", TITLE.format("dessin anime"), 90.0, ["dessin", "anime"], []),
        ("sql", "Un índice de SQL", 60.0, ["sql", "btree"], []),
        ("gpu", "Qué hace una GPU", 20.0, ["gpu"], []),
    )
    assert set(_picked(svc, run_batch(svc, NOW))) == {"sql", "gpu"}
    assert set(_picked(svc, run_batch(svc, NOW))) == {"noise1", "noise2"}


@pytest.mark.parametrize("source", ["radar", "manual"])
def test_regenerating_a_failed_draft_takes_the_idea_off_the_queue(make_svc, source):
    svc = make_svc({"a": ["sql"]} if source == "radar" else {})
    if source == "manual":
        _manual(svc, "estructuras de datos", ["grafo"])

    def status() -> str:
        if source == "radar":
            return radar_status(svc.radar, "a")
        with svc.session_factory() as s:
            return s.scalars(select(LocalIdea)).one().status

    real = svc.author.write_storyboard

    def boom(idea, note=None, error=None):
        raise AuthorError("all authors failed: boom")

    svc.author.write_storyboard = boom
    (draft_id,) = run_batch(svc, NOW)
    assert status() == "new"
    regenerate(svc, draft_id, "otra vez")  # fails again: the idea is still free
    assert status() == "new"
    svc.author.write_storyboard = real
    regenerate(svc, draft_id, "otra vez")
    with svc.session_factory() as s:
        assert s.get(Draft, draft_id).state == DraftState.awaiting_voice
    assert status() == "selected"
