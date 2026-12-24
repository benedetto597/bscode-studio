"""Pick the next ideas: Edgar's first, themeless ones last, one subject per night."""

from __future__ import annotations

from collections.abc import Callable

from bscode_studio.ideas.models import Idea
from bscode_studio.learning.traits import OTHER, topic_of

JACCARD_THRESHOLD = 0.5
OVERLAP_THRESHOLD = 0.5


def idea_topic(idea: Idea) -> str:
    """The title decides: radar keywords are loose tags and would dress noise up as a theme."""
    return topic_of(idea.title_hint) if idea.title_hint else topic_of("", idea.keywords)


def _keywords(idea: Idea) -> set[str]:
    return {k.casefold() for k in idea.keywords}


def _sources(idea: Idea) -> set[str]:
    """URLs of the videos or repositories that made the radar propose the idea."""
    return {
        e["url"]
        for e in idea.evidence
        if isinstance(e, dict) and e.get("type") == "url" and isinstance(e.get("url"), str)
    } - {""}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _overlap(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def same_subject(a: Idea, b: Idea) -> bool:
    """Same source videos or nearly the same keywords.

    Radar keywords mix the words of the title with the tags its videos share, so two siblings
    look different to Jaccard; Edgar's are loose, so for him only a clear match counts.
    """
    if _sources(a) & _sources(b):
        return True
    ka, kb = _keywords(a), _keywords(b)
    if _jaccard(ka, kb) >= JACCARD_THRESHOLD:
        return True
    return a.source == b.source == "radar" and _overlap(ka, kb) >= OVERLAP_THRESHOLD


def rank_ideas(
    candidates: list[Idea],
    recent_keywords: list[set[str]],
    bonus: Callable[[Idea], float] = lambda idea: 0.0,
) -> list[Idea]:
    """Every idea that is not a repeat, best first; no two of them share a subject.

    Edgar's ideas lead, oldest first, and are never compared with recent drafts: he asked for
    them. Radar ideas follow by score plus ``bonus``, those without a known theme at the end.
    """
    recent = [{k.casefold() for k in s} for s in recent_keywords]
    # sorted() is stable: ties keep input order.
    manual = sorted((i for i in candidates if i.source == "manual"), key=lambda i: i.created_at)
    radar = sorted(
        (i for i in candidates if i.source == "radar"),
        key=lambda i: (idea_topic(i) == OTHER, -(i.score + bonus(i))),
    )
    fresh = [i for i in radar if all(_jaccard(_keywords(i), s) < JACCARD_THRESHOLD for s in recent)]
    out: list[Idea] = []
    for idea in manual + fresh:
        if not any(same_subject(idea, taken) for taken in out):
            out.append(idea)
    return out


def select_ideas(candidates: list[Idea], recent_keywords: list[set[str]], n: int) -> list[Idea]:
    """Top `n` of `rank_ideas`. Language is deliberately not a filter."""
    return rank_ideas(candidates, recent_keywords)[: max(n, 0)]


def count_usable(candidates: list[Idea], recent_keywords: list[set[str]]) -> int:
    """How many different subjects are left to pick (panel warns when < 4)."""
    return len(rank_ideas(candidates, recent_keywords))
