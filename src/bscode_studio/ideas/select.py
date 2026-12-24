"""Pick the next ideas: score (+ manual boost), then keyword-overlap dedupe."""

from __future__ import annotations

from collections.abc import Callable

from bscode_studio.ideas.models import Idea

JACCARD_THRESHOLD = 0.5


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _effective(idea: Idea, manual_boost: float) -> float:
    return idea.score + (manual_boost if idea.source == "manual" else 0.0)


def rank_ideas(
    candidates: list[Idea],
    recent_keywords: list[set[str]],
    manual_boost: float,
    bonus: Callable[[Idea], float] = lambda idea: 0.0,
) -> list[Idea]:
    """Every idea that is not a repeat, best first. ``bonus`` only applies to radar ideas."""

    def points(idea: Idea) -> float:
        return _effective(idea, manual_boost) + (bonus(idea) if idea.source == "radar" else 0.0)

    seen: list[set[str]] = [{k.casefold() for k in s} for s in recent_keywords]
    out: list[Idea] = []
    # sorted() is stable: ties keep input order.
    for idea in sorted(candidates, key=points, reverse=True):
        kws = {k.casefold() for k in idea.keywords}
        if any(_jaccard(kws, s) >= JACCARD_THRESHOLD for s in seen):
            continue
        out.append(idea)
        seen.append(kws)
    return out


def select_ideas(
    candidates: list[Idea],
    recent_keywords: list[set[str]],
    n: int,
    manual_boost: float,
) -> list[Idea]:
    """Top `n` by score (manual ideas get `manual_boost`), skipping ideas whose
    keywords overlap (Jaccard >= 0.5) any recently used set or an already picked
    idea. Language is deliberately not a filter."""
    return rank_ideas(candidates, recent_keywords, manual_boost)[: max(n, 0)]


def count_usable(candidates: list[Idea], recent_keywords: list[set[str]]) -> int:
    """How many candidates survive the dedupe filter (panel warns when < 4)."""
    return len(rank_ideas(candidates, recent_keywords, 0.0))
