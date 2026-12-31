"""Puts what was learned to work in the batch: which idea, in which role, with which hints.

Nothing here may stop a draft: every public function logs a failure and answers as if nothing
had been learned.
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from bscode_studio.config import Settings
from bscode_studio.db.models import Draft, Event
from bscode_studio.db.session import record_event
from bscode_studio.ideas.models import Idea
from bscode_studio.ideas.select import idea_topic, rank_ideas, select_ideas
from bscode_studio.learning.brief import (
    ASKED,
    CONFIDENCE_EN,
    EXPLOIT,
    EXPLORE,
    STYLE_TRAITS,
    choose_experiment,
    make_brief,
    next_role,
    topic_bonus,
)
from bscode_studio.learning.model import Key
from bscode_studio.learning.store import Learned, load_learned
from bscode_studio.learning.traits import OTHER
from bscode_studio.learning.variety import seen_lately

log = logging.getLogger(__name__)

EVENT = "learning"
ROLE_WINDOW = 11  # one less than a multiple of 2, 3 and 4, so the usual shares repeat evenly
EXPLORE_MARGIN = 20.0  # radar points an idea may be behind the best one and still be tried


@dataclass(frozen=True)
class Pick:
    idea: Idea
    role: str


def _recent_roles(session: Session) -> list[str]:
    """First role of every draft, oldest first; regenerating a draft does not count twice."""
    roles: dict[str | None, str] = {}
    for event in session.scalars(select(Event).where(Event.type == EVENT).order_by(Event.id)):
        roles.setdefault(event.draft_id, event.payload.get("role", ASKED))
    return [r for r in roles.values() if r != ASKED][-ROLE_WINDOW:]


def _themed(ideas: list[Idea]) -> list[Idea]:
    return [i for i in ideas if i.source == "radar" and idea_topic(i) != OTHER]


def _unexplored(ranked: list[Idea], best_score: float, evidence: Counter[str]) -> Idea:
    """Idea about the known theme with the least evidence, if it is not far behind the best."""
    near = [i for i in _themed(ranked) if best_score - i.score <= EXPLORE_MARGIN]
    return min(
        near or ranked, key=lambda i: (idea_topic(i) == OTHER, evidence[idea_topic(i)])
    )  # min keeps the ranking when several themes tie


def _pick(
    session: Session,
    settings: Settings,
    learned: Learned,
    candidates: list[Idea],
    recent_keywords: list[set[str]],
) -> list[Pick]:
    ranked = rank_ideas(
        candidates,
        recent_keywords,
        bonus=lambda idea: topic_bonus(learned.model, idea_topic(idea)),
    )
    best_score = max((i.score for i in _themed(ranked)), default=0.0)
    evidence = Counter({t: n for (trait, t), n in learned.tried.items() if trait == "tema"})
    roles = _recent_roles(session)
    picks: list[Pick] = []
    while ranked and len(picks) < settings.drafts_per_batch:
        idea, role = ranked[0], ASKED  # Edgar's own ideas are neither proof nor trial
        if idea.source == "radar":
            role = next_role(roles[-ROLE_WINDOW:], settings.explore_share)
            if role == EXPLORE:
                idea = _unexplored(ranked, best_score, evidence)
            roles.append(role)
        ranked.remove(idea)
        evidence[idea_topic(idea)] += 1
        picks.append(Pick(idea, role))
    return picks


def pick_ideas(
    session: Session,
    settings: Settings,
    candidates: list[Idea],
    recent_keywords: list[set[str]],
    now: datetime,
) -> list[Pick]:
    """Ideas for the batch; until there is enough to learn from, the best radar scores."""
    try:
        learned = load_learned(session, ZoneInfo(settings.timezone), now)
        if learned.model.ready:
            return _pick(session, settings, learned, candidates, recent_keywords)
    except Exception:
        log.exception("learning: picking ideas by score only")
    chosen = select_ideas(candidates, recent_keywords, settings.drafts_per_batch)
    return [Pick(i, ASKED if i.source == "manual" else EXPLOIT) for i in chosen]


def _previous(events: Iterable[Event]) -> tuple[str, Key | None] | None:
    """Role and experiment the draft already had: regenerating it does not change its purpose."""
    for event in events:
        experiment = event.payload.get("experiment")
        return event.payload.get("role", ASKED), tuple(experiment) if experiment else None
    return None


def guide(
    session_factory: sessionmaker[Session],
    settings: Settings,
    draft_id: str,
    idea: Idea,
    now: datetime,
    role: str = ASKED,
) -> Idea:
    """The idea with hints for the author; the reasons stay in the draft's ``learning`` event."""
    try:
        with session_factory() as session:
            art, patterns = seen_lately(session, draft_id)
        idea = replace(idea, seen_art=art, seen_patterns=patterns)
    except Exception:
        log.exception("learning: draft %s may repeat drawings", draft_id)
    try:
        with session_factory() as session:
            learned = load_learned(session, ZoneInfo(settings.timezone), now)
            before = _previous(
                session.scalars(
                    select(Event)
                    .where(Event.draft_id == draft_id, Event.type == EVENT)
                    .order_by(Event.id.desc())
                )
            )
            if before is not None:
                role, experiment = before
            else:
                experiment = choose_experiment(learned.tried) if role == EXPLORE else None
            brief = make_brief(
                learned.model, learned.observations, idea_topic(idea), role, experiment
            )
            if session.get(Draft, draft_id) is not None:
                record_event(session, draft_id, EVENT, brief.payload())
                session.commit()
        return replace(idea, guidance=brief.guidance)
    except Exception:
        log.exception("learning: draft %s is written without hints", draft_id)
        return idea


def style_hints(
    session_factory: sessionmaker[Session],
    settings: Settings,
    now: datetime,
    offered: Iterable[str],
) -> str:
    """What the published Shorts say about the ``offered`` styles, in English, for whoever chooses
    one; "" when they say nothing yet."""
    wanted = set(offered)
    try:
        with session_factory() as session:
            effects = load_learned(session, ZoneInfo(settings.timezone), now).model.effects
        lines = [
            f"- `{e.value}` held viewers {'better' if e.lift > 0 else 'worse'} than the rest"
            f" ({CONFIDENCE_EN[e.level]} confidence)."
            for e in effects.values()
            if e.trait in STYLE_TRAITS and e.value in wanted and e.level
        ]
    except Exception:
        log.exception("learning: the style is chosen without hints")
        return ""
    if not lines:
        return ""
    head = "Results of the channel's Shorts so far. Weak evidence: the idea decides first."
    return "\n".join([head, *sorted(lines)])
