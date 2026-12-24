from __future__ import annotations

from bscode_studio.ideas.models import Idea
from bscode_studio.ideas.select import count_usable, idea_topic, rank_ideas, select_ideas


def idea(id, score, kw, source="radar", title=None, urls=(), created="2026-11-24T00:00:00Z"):
    return Idea(
        id=id,
        created_at=created,
        platform="youtube",
        content_line="educacion",
        language="es",
        title_hint=title or id,
        keywords=kw,
        evidence=[{"type": "url", "platform": "youtube", "url": u} for u in urls]
        + [{"type": "score", "components": {}}],
        score=score,
        status="new",
        source=source,
    )


def ids(ideas):
    return [i.id for i in ideas]


# --- order -----------------------------------------------------------------------------------


def test_radar_ideas_go_by_score():
    got = select_ideas([idea("a", 60, ["sql"]), idea("b", 70, ["etl"])], [], 2)
    assert ids(got) == ["b", "a"]


def test_edgars_ideas_go_first_and_the_oldest_leads():
    got = rank_ideas(
        [
            idea("radar", 100, ["gpu"], title="Qué hace una GPU"),
            idea("new", 0, ["btree"], "manual", created="2026-12-20T10:00:00Z"),
            idea("old", 0, ["grafo"], "manual", created="2026-12-02T10:00:00Z"),
        ],
        [],
        bonus=lambda i: 12.0,
    )
    assert ids(got) == ["old", "new", "radar"]


def test_ideas_without_a_theme_go_last_whatever_their_score():
    got = rank_ideas(
        [
            idea(
                "noise", 80, ["cartoon"], title="¿Cómo funciona cartoon? Explicado en 60 segundos"
            ),
            idea("gpu", 40, ["gpu"], title="Qué hace una GPU"),
            idea("mine", 0, ["x"], "manual", title="Algo que no está en la lista"),
        ],
        [],
    )
    assert ids(got) == ["mine", "gpu", "noise"]


def test_a_loose_keyword_does_not_make_a_theme():
    assert idea_topic(idea("a", 1, ["nvidia"], title="¿Cómo funciona cartoon?")) == "otros"
    assert idea_topic(idea("b", 1, [], title="Qué hace una GPU")) == "hardware"


def test_the_bonus_is_only_for_the_radar_and_can_change_the_order():
    ideas = [
        idea("sql", 80, ["sql"], title="Un índice de SQL"),
        idea("llm", 75, ["llm"], title="Cómo piensa un LLM"),
    ]
    assert ids(rank_ideas(ideas, [])) == ["sql", "llm"]
    assert ids(rank_ideas(ideas, [], bonus=lambda i: 9.0 * (i.id == "llm"))) == ["llm", "sql"]


def test_language_is_not_a_filter():
    # radar `language` = audience language of the signal; MVP voice is always ES
    got = select_ideas([idea("en1", 80, ["rag"]), idea("es1", 75, ["etl"])], [], 1)
    assert ids(got) == ["en1"]


# --- repeats of the last 30 days -------------------------------------------------------------


def test_skips_radar_ideas_overlapping_recent_keywords():
    # Jaccard >= 0.5 with any keyword set used in the last 30 days -> skipped
    got = select_ideas(
        [idea("a", 90, ["sql", "joins"]), idea("b", 50, ["kafka"])],
        [{"sql", "joins", "index"}],
        2,
    )
    assert ids(got) == ["b"]


def test_an_idea_from_edgar_is_never_a_repeat_of_something_recent():
    got = select_ideas([idea("mine", 0, ["sql", "joins"], "manual")], [{"sql", "joins"}], 2)
    assert ids(got) == ["mine"]


def test_keywords_compared_case_insensitively():
    got = select_ideas([idea("a", 90, ["SQL"]), idea("b", 80, ["sql"])], [{"Sql"}], 2)
    assert got == []


def test_below_threshold_is_not_a_repeat():
    # Jaccard = 1/3 < 0.5
    got = select_ideas([idea("a", 90, ["sql", "x"])], [{"sql", "y"}], 1)
    assert ids(got) == ["a"]


# --- one subject per night -------------------------------------------------------------------


def test_same_keywords_are_one_subject():
    got = select_ideas([idea("a", 90, ["dfs"]), idea("b", 80, ["dfs"])], [], 2)
    assert ids(got) == ["a"]


def test_ideas_from_the_same_videos_are_one_subject():
    got = select_ideas(
        [
            idea("a", 90, ["avec", "watch"], urls=["https://y/1", "https://y/2"]),
            idea("b", 80, ["dessin", "anime"], urls=["https://y/2", "https://y/3"]),
            idea("c", 70, ["kafka"], urls=["https://y/9"]),
        ],
        [],
        3,
    )
    assert ids(got) == ["a", "c"]


def test_radar_siblings_are_one_subject_even_without_their_videos():
    # real ideas of 2026-12-20: the words of each title hide the tags they share
    got = select_ideas(
        [
            idea(
                "a", 80, ["avec", "the", "watch", "arduino tutorial", "arduino project", "cartoon"]
            ),
            idea("b", 80, ["diy", "arcade", "arduino tutorial", "arduino project", "cartoon"]),
            idea("c", 80, ["cartoon", "arduino tutorial", "arduino project", "coding project"]),
        ],
        [],
        3,
    )
    assert ids(got) == ["a"]


def test_two_requests_from_edgar_with_common_loose_words_are_two_subjects():
    # real ideas: he tags loosely, so only a clear overlap makes them the same subject
    got = select_ideas(
        [
            idea("skill", 0, ["agente", "ia", "skill", "claude code", "gemini", "codex"], "manual"),
            idea("rag", 0, ["Rag", "data", "analysis", "claude code", "ia", "codex", "gemini"], "manual"),
        ],
        [],
        2,
    )  # fmt: skip
    assert ids(got) == ["skill", "rag"]


def test_a_radar_idea_about_what_edgar_asked_waits():
    got = select_ideas(
        [idea("mine", 0, ["sql", "joins"], "manual"), idea("radar", 90, ["sql", "joins", "etl"])],
        [],
        2,
    )
    assert ids(got) == ["mine"]


def test_ideas_without_keywords_or_videos_are_never_the_same_subject():
    got = select_ideas([idea("a", 90, []), idea("b", 80, []), idea("c", 70, ["z"])], [], 2)
    assert ids(got) == ["a", "b"]


def test_broken_evidence_is_ignored():
    odd = idea("a", 90, ["x"])
    odd.evidence.extend(["text", None, {"type": "url"}, {"type": "url", "url": None}])
    other = idea("b", 80, ["y"])
    other.evidence.extend([{"type": "url"}, {"type": "url", "url": None}])
    assert ids(select_ideas([odd, other], [], 2)) == ["a", "b"]


def test_count_usable_counts_distinct_subjects():
    cands = [idea("a", 90, ["dfs"]), idea("b", 80, ["dfs"]), idea("c", 70, ["sql"])]
    assert count_usable(cands, []) == 2
    assert count_usable(cands, [{"sql"}]) == 1
