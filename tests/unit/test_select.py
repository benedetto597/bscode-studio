from __future__ import annotations

from bscode_studio.ideas.models import Idea
from bscode_studio.ideas.select import count_usable, select_ideas


def idea(id, score, kw, source="radar"):
    return Idea(
        id=id,
        created_at="2026-11-24T00:00:00Z",
        platform="youtube",
        content_line="educacion",
        language="es",
        title_hint=id,
        keywords=kw,
        evidence=[],
        score=score,
        status="new",
        source=source,
    )


def test_orders_by_score_with_manual_boost():
    got = select_ideas([idea("a", 70, ["sql"]), idea("b", 60, ["etl"], "manual")], [], 2, 20.0)
    assert [i.id for i in got] == ["b", "a"]


def test_skips_ideas_overlapping_recent_keywords():
    # Jaccard >= 0.5 with any keyword set used in the last 30 days -> skipped
    got = select_ideas(
        [idea("a", 90, ["sql", "joins"]), idea("b", 50, ["kafka"])],
        [{"sql", "joins", "index"}],
        2,
        0,
    )
    assert [i.id for i in got] == ["b"]


def test_es_preferred_but_en_eligible():
    # radar `language` = audience language of the signal; MVP voice is always ES
    got = select_ideas([idea("en1", 80, ["rag"]), idea("es1", 75, ["etl"])], [], 1, 0)
    assert [i.id for i in got] == ["en1"]  # score wins; language is not a filter


def test_dedupes_within_same_batch():
    got = select_ideas([idea("a", 90, ["dfs"]), idea("b", 80, ["dfs"])], [], 2, 0)
    assert [i.id for i in got] == ["a"]


def test_keywords_compared_case_insensitively():
    got = select_ideas([idea("a", 90, ["SQL"]), idea("b", 80, ["sql"])], [{"Sql"}], 2, 0)
    assert got == []


def test_below_threshold_is_not_a_duplicate():
    # Jaccard = 1/3 < 0.5
    got = select_ideas([idea("a", 90, ["sql", "x"])], [{"sql", "y"}], 1, 0)
    assert [i.id for i in got] == ["a"]


def test_respects_n_and_empty_keywords_never_dedupe():
    got = select_ideas([idea("a", 90, []), idea("b", 80, []), idea("c", 70, ["z"])], [], 2, 0)
    assert [i.id for i in got] == ["a", "b"]


def test_count_usable_counts_deduped_candidates():
    cands = [idea("a", 90, ["dfs"]), idea("b", 80, ["dfs"]), idea("c", 70, ["sql"])]
    assert count_usable(cands, []) == 2
    assert count_usable(cands, [{"sql"}]) == 1
