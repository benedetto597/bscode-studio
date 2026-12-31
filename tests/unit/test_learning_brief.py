"""From the model to a decision: role, idea bonus, hints for the author, order of the queue."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from bscode_studio.learning.brief import (
    ASKED,
    EXPLOIT,
    EXPLORE,
    Waiting,
    choose_experiment,
    make_brief,
    next_role,
    order_waiting,
    second_scene_leak,
    topic_bonus,
)
from bscode_studio.learning.model import Observation, fit

T0 = datetime(2026, 12, 1, tzinfo=UTC)


def obs(n, traits, rate, **kw):
    return Observation(
        external_id=f"v{n}",
        title=f"Short {n}",
        published_at=T0 + timedelta(hours=n),
        traits=traits,
        shown=300,
        stayed=round(300 * rate),
        watched_pct=50.0,
        **kw,
    )


def learned():
    data = []
    for i in range(12):
        slot = "noche" if i % 4 < 2 else "tarde"
        data.append(
            obs(2 * i, {"tema": "ia", "gancho": "como", "franja": slot}, 0.34)
        )  # fmt: skip
        data.append(obs(2 * i + 1, {"tema": "datos", "gancho": "por_que", "franja": slot}, 0.1))
    return data


def test_one_of_three_drafts_tries_something_new():
    roles: list[str] = []
    for _ in range(12):
        roles.append(next_role(roles, 1 / 3))
    assert roles[0] == EXPLOIT
    for end in range(3, 13):  # never fewer than a third, at any moment
        assert roles[:end].count(EXPLORE) >= end // 3
    assert roles.count(EXPLORE) == 4


def test_the_share_can_be_turned_off_or_raised():
    assert next_role([EXPLOIT] * 9, 0.0) == EXPLOIT
    assert next_role([EXPLORE] * 9, 1.0) == EXPLORE
    assert next_role([], 1.0) == EXPLORE
    assert next_role([EXPLOIT, EXPLOIT], 0.33) == EXPLORE  # as people write a third


def test_drafts_edgar_asked_for_do_not_count():
    assert next_role([ASKED, ASKED, ASKED], 1 / 3) == next_role([], 1 / 3)


def test_the_theme_moves_the_radar_score_a_little():
    model = fit(learned())
    assert 0 < topic_bonus(model, "ia") <= 12
    assert -12 <= topic_bonus(model, "datos") < 0
    assert topic_bonus(model, "hardware") == 0
    assert topic_bonus(fit([]), "ia") == 0


def test_the_experiment_is_what_was_tried_least():
    tried = {("segunda_escena", "concept_flow"): 12, ("gancho", "como"): 9}
    trait, value = choose_experiment(tried)
    assert tried.get((trait, value), 0) == 0
    everything = {}
    seen = []
    for _ in range(33):  # 15 second scenes, 11 patterns, 4 hooks and 3 lengths
        pick = choose_experiment(everything)
        everything[pick] = everything.get(pick, 0) + 1
        seen.append(pick)
    assert len(set(seen)) == 33
    assert {t for t, _ in seen} == {"segunda_escena", "patron", "gancho", "guion"}


def test_a_draft_that_follows_what_worked():
    data = learned()
    brief = make_brief(fit(data), data, topic="ia", role=EXPLOIT)
    assert (brief.role, brief.topic, brief.experiment, brief.shorts) == (EXPLOIT, "ia", None, 24)
    assert "hint" in brief.guidance.lower() and "24" in brief.guidance
    assert "¿Cómo" in brief.guidance and "¿Por qué" in brief.guidance
    # the theme is already chosen and the hour is Edgar's: neither is an instruction to the author
    assert "night" not in brief.guidance.lower() and "afternoon" not in brief.guidance.lower()
    text = " ".join(brief.reasons)
    assert "24 Shorts" in text and "inteligencia artificial" in text.lower()
    assert "confianza" in text
    for promise in ("éxito", "garantiza", "viral"):
        assert promise not in text.lower()


def test_a_draft_that_tries_something_new():
    data = learned()
    brief = make_brief(
        fit(data), data, topic="hardware", role=EXPLORE, experiment=("segunda_escena", "terminal")
    )
    assert brief.experiment == ("segunda_escena", "terminal")
    assert "terminal" in brief.guidance
    assert any("prueba" in r.lower() for r in brief.reasons)


def test_the_experiment_wins_over_a_hint_about_the_same_trait():
    data = learned()
    brief = make_brief(
        fit(data), data, topic="ia", role=EXPLORE, experiment=("gancho", "afirmacion")
    )
    assert "¿Cómo" not in brief.guidance and "¿Por qué" not in brief.guidance


def test_without_enough_shorts_it_says_so_and_gives_no_hints():
    brief = make_brief(fit([]), [], topic="ia", role=EXPLOIT)
    assert brief.guidance == "" and brief.shorts == 0
    assert "Todavía" in brief.reasons[0]


def test_the_event_is_plain_json():
    data = learned()
    brief = make_brief(fit(data), data, topic="ia", role=EXPLORE, experiment=("guion", "corto"))
    payload = json.loads(json.dumps(brief.payload(), ensure_ascii=False))
    assert payload["role"] == EXPLORE and payload["experiment"] == ["guion", "corto"]
    assert payload["shorts"] == 24 and payload["reasons"] == brief.reasons
    assert payload["topic"] == "ia"


def test_where_people_leave():
    curve = [1.0] * 10 + [0.9, 0.8, 0.7, 0.6, 0.5] + [0.5] * 85  # 100 points over 40 s
    scenes = ((0.0, 4.0), (4.0, 6.0), (6.0, 40.0))
    data = [obs(i, {"gancho": "como"}, 0.2, retention=curve, scenes=scenes) for i in range(5)]
    leak = second_scene_leak(data)
    assert leak.shorts == 5 and leak.seconds == pytest.approx(2.0)
    assert leak.lost == pytest.approx(0.5, abs=0.06)
    assert second_scene_leak([obs(1, {}, 0.2)]) is None
    brief = make_brief(fit(data), data, topic="ia", role=EXPLOIT)
    assert "second scene" in brief.guidance.lower()


def test_order_of_the_queue():
    items = [
        Waiting("new", 0.0, False),
        Waiting("best", 0.3, False),
        Waiting("trial-a", -0.2, True),
        Waiting("good", 0.2, False),
        Waiting("bad", -0.3, False),
        Waiting("trial-b", -0.4, True),
    ]
    assert order_waiting(items) == ["best", "good", "trial-a", "new", "bad", "trial-b"]


def test_the_queue_keeps_its_order_without_differences():
    items = [Waiting(x, 0.0, False) for x in "abcd"]
    assert order_waiting(items) == list("abcd")
    assert order_waiting([Waiting("a", 0.0, True), Waiting("b", 0.1, True)]) == ["b", "a"]
    assert order_waiting([]) == []
