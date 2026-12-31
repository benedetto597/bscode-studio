"""Reads what the studio knows about its published Shorts from the database."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from bscode_studio.db.models import Draft, Publication, ShortResult, SocialPost
from bscode_studio.domain.enums import DraftState, Platform
from bscode_studio.learning.model import MIN_SHOWN, Key, Model, Observation, fit
from bscode_studio.learning.traits import slot_of, traits_of
from bscode_studio.pipeline.choice import look_in
from bscode_studio.storyboard.schema import Storyboard

MIN_AGE = timedelta(hours=48)  # before that the feed is still deciding who to show it to
NOT_SCRIPTED = frozenset({"lyrics", "terminal"})
NOT_TRIED = (DraftState.rejected, DraftState.failed)


@dataclass(frozen=True)
class Learned:
    observations: list[Observation] = field(default_factory=list)
    model: Model = field(default_factory=Model)
    waiting: int = 0  # published Shorts that do not count yet
    tried: Counter[Key] = field(default_factory=Counter)  # scripts published or in the queue


def scripted_storyboard(draft: Draft) -> Storyboard | None:
    """Storyboard of a narrated Short; None for songs, terminal art, footage or no script."""
    if draft.content_line in NOT_SCRIPTED or draft.storyboard_json in (None, "", "{}"):
        return None
    try:
        sb = Storyboard.model_validate_json(draft.storyboard_json)
    except ValueError:
        return None
    return None if sb.uses_footage else sb


def draft_traits(
    session: Session, draft: Draft, *, sb: Storyboard | None = None
) -> dict[str, str] | None:
    """Traits of a draft, including its scene and clip styles; None without a script."""
    if sb is None and (sb := scripted_storyboard(draft)) is None:
        return None
    look = look_in(session, draft.id)
    return traits_of(sb, look.scenes, look.clips)


def _scenes(alignment: str | None) -> tuple[tuple[float, float], ...]:
    try:
        beats = json.loads(alignment or "{}").get("beats") or []
        return tuple((float(b["start"]), float(b["end"])) for b in beats)
    except (ValueError, TypeError, KeyError, AttributeError):
        return ()


def _observation(
    session: Session,
    draft: Draft,
    sb: Storyboard,
    result: ShortResult,
    published: datetime,
    tz: ZoneInfo,
) -> Observation:
    traits = draft_traits(session, draft, sb=sb)
    assert traits is not None
    return Observation(
        external_id=result.external_id,
        title=sb.title_es,
        published_at=published,
        traits=traits | {"franja": slot_of(published.astimezone(tz))},
        shown=result.feed_views or 0,
        stayed=result.feed_engaged_views or 0,
        watched_pct=result.feed_watched_pct,
        retention=result.retention,
        scenes=_scenes(draft.alignment_json),
        draft_id=draft.id,
    )


def load_learned(session: Session, tz: ZoneInfo, now: datetime) -> Learned:
    tried: Counter[Key] = Counter()
    storyboards: dict[str, Storyboard | None] = {}
    for draft in session.scalars(select(Draft).where(Draft.state.not_in(NOT_TRIED))):
        sb = storyboards[draft.id] = scripted_storyboard(draft)
        if sb is not None and (traits := draft_traits(session, draft, sb=sb)) is not None:
            tried.update(traits.items())

    # YouTube's own date comes first: a Short can go live later than the studio planned
    rows = session.execute(
        select(Draft, ShortResult, Publication.published_at, SocialPost.published_at)
        .join(Publication, Publication.draft_id == Draft.id)
        .join(ShortResult, ShortResult.external_id == Publication.external_id)
        .outerjoin(
            SocialPost,
            and_(
                SocialPost.network == Platform.youtube.value,
                SocialPost.external_id == ShortResult.external_id,
            ),
        )
        .where(Publication.platform == Platform.youtube)
    )
    observations: list[Observation] = []
    waiting = 0
    for draft, result, studio_date, youtube_date in rows:
        sb = storyboards[draft.id] if draft.id in storyboards else scripted_storyboard(draft)
        published = youtube_date or studio_date
        if sb is None or published is None:
            continue
        if now - published < MIN_AGE or (result.feed_views or 0) < MIN_SHOWN:
            waiting += 1
            continue
        observations.append(_observation(session, draft, sb, result, published, tz))
    observations.sort(key=lambda o: (o.published_at, o.external_id))
    return Learned(observations, fit(observations), waiting, tried)
