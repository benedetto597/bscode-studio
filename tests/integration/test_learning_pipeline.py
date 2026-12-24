"""What was learned reaches the batch: which idea, how it is written and why."""

from __future__ import annotations

import logging
from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest
from conftest import NOW
from learning_support import (
    AFTERNOON,
    DATA,
    IA,
    NIGHT,
    publish_history,
    publish_short,
    storyboard,
    timings,
)
from sqlalchemy import select

from bscode_studio.authoring.base import storyboard_prompt
from bscode_studio.authoring.fake import FakeAuthor
from bscode_studio.db.models import Draft, Event
from bscode_studio.domain.enums import DraftState
from bscode_studio.ideas.local import add_local_idea
from bscode_studio.ideas.models import Idea
from bscode_studio.learning import plan
from bscode_studio.learning.brief import ASKED, EXPLOIT, EXPLORE
from bscode_studio.learning.store import load_learned
from bscode_studio.pipeline.batch import author_existing, duplicate_draft, regenerate, run_batch

TZ = ZoneInfo("America/Tegucigalpa")


class RecordingAuthor(FakeAuthor):
    """Keeps every idea it was asked to write and gives it the idea's own title."""

    def __init__(self) -> None:
        self.ideas: list[Idea] = []
        self.notes: list[str | None] = []

    def write_storyboard(self, idea, note=None, error=None):
        self.ideas.append(idea)
        self.notes.append(note)
        sb = super().write_storyboard(idea, note, error)
        return sb.model_copy(update={"title_es": idea.title_hint or sb.title_es})


def _radar(svc, *ideas: tuple[str, str, float]) -> None:
    """Replace the radar queue with (id, title, score)."""
    import sqlite3

    conn = sqlite3.connect(svc.settings.radar_db_path)
    conn.execute("DELETE FROM ideas")
    conn.executemany(
        "INSERT INTO ideas VALUES (?,'2026-11-24T00:00:00Z','github','educacion','es',?,?,'[]',?,"
        "'new')",
        [(i, title, f'["{i}"]', score) for i, title, score in ideas],
    )
    conn.commit()
    conn.close()


def _events(svc, draft_id: str) -> list[dict]:
    with svc.session_factory() as s:
        rows = s.scalars(
            select(Event)
            .where(Event.draft_id == draft_id, Event.type == "learning")
            .order_by(Event.id)
        )
        return [r.payload for r in rows]


def _idea_id(svc, draft_id: str) -> str:
    with svc.session_factory() as s:
        return s.get(Draft, draft_id).idea_id


@pytest.fixture
def svc(make_svc):
    return make_svc({}, author=RecordingAuthor())


@pytest.fixture
def taught(svc):
    with svc.session_factory() as s:
        publish_history(s)
        s.commit()
    return svc


# --- reading the results ---------------------------------------------------------------------


def test_a_published_short_becomes_an_observation(svc):
    with svc.session_factory() as s:
        publish_short(
            s, "v1", storyboard(IA), feed=82, stayed=27, pct=33.8,
            alignment=timings(0, 2.5, 9, 30), curve=[1.0, 0.5],
        )  # fmt: skip
        (one,) = load_learned(s, TZ, NOW).observations
    assert (one.external_id, one.title) == ("v1", IA)
    assert (one.shown, one.stayed, one.watched_pct) == (82, 27, 33.8)
    assert one.published_at == NIGHT
    assert one.traits["franja"] == "noche" and one.traits["tema"] == "ia"
    assert one.traits["gancho"] == "como"
    assert list(one.scenes) == [(0, 2.5), (2.5, 9), (9, 30)] and list(one.retention) == [1.0, 0.5]


def test_the_hour_is_the_one_in_honduras(svc):
    with svc.session_factory() as s:
        publish_short(s, "v1", at=AFTERNOON)
        publish_short(
            s, "v2", at=AFTERNOON, post=False
        )  # not in the metrics yet: studio's own date
        found = load_learned(s, TZ, NOW).observations
    assert [o.traits["franja"] for o in found] == ["tarde", "tarde"]


def test_what_does_not_count_yet(svc):
    with svc.session_factory() as s:
        publish_short(s, "fresh", at=NOW - timedelta(hours=47))
        publish_short(s, "ready", at=NOW - timedelta(hours=49))
        publish_short(s, "nofeed", feed=None, stayed=None, pct=None)
        publish_short(s, "few", feed=19, stayed=5)
        publish_short(s, "song", line="lyrics")
        publish_short(s, "art", line="terminal")
        learned = load_learned(s, TZ, NOW)
    assert [o.external_id for o in learned.observations] == ["ready"]
    assert learned.waiting == 3  # fresh, nofeed and few; songs and art are never compared


def test_a_broken_timing_does_not_lose_the_short(svc):
    with svc.session_factory() as s:
        publish_short(s, "v1", alignment="{not json")
        publish_short(s, "v2", alignment='{"beats": [{"beat_id": "b1"}]}')
        publish_short(s, "v3", alignment=None)
        found = load_learned(s, TZ, NOW).observations
    assert len(found) == 3 and all(tuple(o.scenes) == () for o in found)


def test_what_was_tried_counts_the_drafts_that_wait_too(svc):
    with svc.session_factory() as s:
        publish_short(s, "v1")
        for state in (DraftState.awaiting_voice, DraftState.rejected, DraftState.failed):
            s.add(
                Draft(
                    idea_id=state.value, idea_source="radar", content_line="educacion",
                    state=state, storyboard_json=storyboard(DATA).model_dump_json(),
                )
            )  # fmt: skip
        s.flush()
        learned = load_learned(s, TZ, NOW)
    assert learned.tried["segunda_escena", "concept_flow"] == 2
    assert learned.tried["tema", "ia"] == 1 and learned.tried["tema", "datos"] == 1


# --- choosing ideas --------------------------------------------------------------------------


def test_with_few_shorts_the_batch_works_as_before(svc):
    _radar(svc, ("x", "Un índice de SQL", 80.0), ("y", "Cómo piensa un LLM", 79.0))
    first, second = run_batch(svc, NOW)
    assert [_idea_id(svc, d) for d in (first, second)] == ["x", "y"]
    assert all(i.guidance == "" for i in svc.author.ideas)
    (event,) = _events(svc, first)
    assert event["role"] == EXPLOIT and event["shorts"] == 0
    assert "Todavía" in event["reasons"][0]


def test_the_theme_that_kept_people_goes_first(taught):
    _radar(taught, ("sql", "Un índice de SQL", 80.0), ("llm", "Cómo piensa un LLM", 75.0))
    taught.settings.drafts_per_batch = 1
    (draft_id,) = run_batch(taught, NOW)
    assert _idea_id(taught, draft_id) == "llm"
    (event,) = _events(taught, draft_id)
    assert (event["role"], event["topic"], event["shorts"]) == (EXPLOIT, "ia", 12)


def test_a_much_better_idea_still_wins(taught):
    _radar(taught, ("sql", "Un índice de SQL", 95.0), ("llm", "Cómo piensa un LLM", 60.0))
    taught.settings.drafts_per_batch = 1
    (draft_id,) = run_batch(taught, NOW)
    assert _idea_id(taught, draft_id) == "sql"


def test_one_in_three_explores_a_theme_with_less_evidence(taught):
    _radar(
        taught,
        ("a", "Cómo piensa un LLM", 80.0),
        ("b", "Cómo recuerda un agente", 79.0),
        ("c", "Cómo lee Claude", 78.0),
        ("gpu", "Qué hace una GPU", 70.0),
        ("noise", "Cómo funciona avec the watch", 76.0),
        ("weak", "Cómo mina un bitcoin", 40.0),
    )
    taught.settings.drafts_per_batch = 3
    drafts = run_batch(taught, NOW)
    events = [_events(taught, d)[0] for d in drafts]
    assert [e["role"] for e in events] == [EXPLOIT, EXPLOIT, EXPLORE]
    # not the unknown theme, nor one far below the best score
    assert _idea_id(taught, drafts[2]) == "gpu"
    assert events[0]["experiment"] is None and len(events[2]["experiment"]) == 2
    trait, value = events[2]["experiment"]
    assert (trait, value) != ("segunda_escena", "concept_flow")


def test_among_equal_scores_a_known_theme_goes_first(taught):
    import sqlite3

    _radar(taught, ("a", "Cómo funciona avec the watch", 80.0), ("b", "Qué hace una GPU", 80.0))
    conn = sqlite3.connect(taught.settings.radar_db_path)
    conn.execute("""UPDATE ideas SET keywords = '["nvidia", "watch"]' WHERE id = 'a'""")
    conn.commit()  # a loose tag does not turn noise into a theme
    conn.close()
    taught.settings.drafts_per_batch = 1
    (draft_id,) = run_batch(taught, NOW)
    assert _idea_id(taught, draft_id) == "b"


def test_the_share_is_kept_between_batches(taught):
    titles = ["Cómo piensa un LLM", "Un índice de SQL", "Qué hace una GPU", "Qué es un bucle"]
    _radar(taught, *((f"i{n}", titles[n % 4], 80.0 - n / 10) for n in range(30)))
    roles = []
    for night in range(10):
        for draft_id in run_batch(taught, NOW + timedelta(days=night)):
            roles.append(_events(taught, draft_id)[0]["role"])
    assert len(roles) == 20
    for start in range(len(roles) - 2):
        assert EXPLORE in roles[start : start + 3]


def test_exploring_can_be_turned_off(taught):
    taught.settings.explore_share = 0.0
    taught.settings.drafts_per_batch = 3
    _radar(taught, *((k, f"Cómo piensa un LLM {k}", 80.0) for k in "abc"))
    assert {_events(taught, d)[0]["role"] for d in run_batch(taught, NOW)} == {EXPLOIT}


def test_an_idea_from_edgar_is_a_request_not_a_trial(taught):
    with taught.session_factory() as s:
        add_local_idea(s, "Un índice de SQL", ["btree"], "educacion", "es")
        s.commit()
    _radar(taught, ("llm", "Cómo piensa un LLM", 5.0))
    first, _ = run_batch(taught, NOW)
    with taught.session_factory() as s:
        assert s.get(Draft, first).idea_source == "manual"
    assert _events(taught, first)[0]["role"] == ASKED


# --- writing ---------------------------------------------------------------------------------


def test_the_author_receives_the_hints(taught):
    _radar(taught, ("llm", "Cómo piensa un LLM", 75.0))
    (draft_id,) = run_batch(taught, NOW)
    (idea,) = taught.author.ideas
    assert "12" in idea.guidance and "¿Cómo" in idea.guidance
    prompt = storyboard_prompt(idea, None, None)
    assert idea.guidance in prompt
    assert _events(taught, draft_id)[0]["hints"]


def test_the_prompt_without_hints_has_no_loose_ends():
    idea = Idea("i", "", "youtube", "educacion", "es", "t", [], [], 0.0, "new", "manual")
    assert "$idea" not in storyboard_prompt(idea, None, None)


def test_a_failure_while_learning_never_stops_a_draft(taught, monkeypatch, caplog):
    def boom(*args, **kwargs):
        raise RuntimeError("broken model")

    monkeypatch.setattr(plan, "load_learned", boom)
    _radar(taught, ("sql", "Un índice de SQL", 80.0), ("llm", "Cómo piensa un LLM", 75.0))
    with caplog.at_level(logging.ERROR):
        drafts = run_batch(taught, NOW)
    assert [_idea_id(taught, d) for d in drafts] == ["sql", "llm"]
    with taught.session_factory() as s:
        assert all(s.get(Draft, d).state is DraftState.awaiting_voice for d in drafts)
    assert all(_events(taught, d) == [] for d in drafts)
    assert "broken model" in caplog.text


def test_regenerating_keeps_the_role_and_the_experiment(taught):
    _radar(taught, ("gpu", "Qué hace una GPU", 80.0))
    taught.settings.explore_share = 1.0
    (draft_id,) = run_batch(taught, NOW)
    regenerate(taught, draft_id, "más corto")
    before, after = _events(taught, draft_id)
    assert before["role"] == after["role"] == EXPLORE
    assert before["experiment"] == after["experiment"]
    assert taught.author.notes[-1] == "más corto" and taught.author.ideas[-1].guidance


def test_a_draft_edgar_asks_for_gets_hints_and_no_experiment(taught):
    _radar(taught, ("llm", "Cómo piensa un LLM", 75.0))
    (draft_id,) = run_batch(taught, NOW)
    copy = duplicate_draft(taught, draft_id)
    author_existing(taught, copy, "otra versión")
    (event,) = _events(taught, copy)
    assert event["role"] == ASKED and event["experiment"] is None
    assert taught.author.ideas[-1].guidance


def test_regenerating_a_draft_from_before_the_learning(taught):
    _radar(taught, ("llm", "Cómo piensa un LLM", 75.0))
    (draft_id,) = run_batch(taught, NOW)
    with taught.session_factory() as s:
        for e in s.scalars(select(Event).where(Event.type == "learning")):
            s.delete(e)
        s.commit()
    regenerate(taught, draft_id, "nota")
    (event,) = _events(taught, draft_id)
    assert event["role"] == ASKED
