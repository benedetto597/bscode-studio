"""Published Shorts with results, for the tests of the learning loop."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from bscode_studio.authoring.fake import FakeAuthor
from bscode_studio.db.models import Draft, Publication, ShortResult, SocialPost
from bscode_studio.domain.enums import DraftState, Platform, PubStatus
from bscode_studio.ideas.models import Idea
from bscode_studio.storyboard.schema import Storyboard

NIGHT = datetime(2026, 11, 2, 4, 0, tzinfo=UTC)  # 22:00 in Honduras, the evening before
AFTERNOON = datetime(2026, 11, 2, 22, 0, tzinfo=UTC)  # 16:00 in Honduras
IA = "Cómo decide un agente qué escribir"
DATA = "Un índice de SQL en 40 segundos"


def storyboard(title: str = IA, hook: str = "¿Cómo decide un agente?") -> Storyboard:
    idea = Idea("i", "", "youtube", "educacion", "es", "t", [], [], 0.0, "new", "manual")
    sb = FakeAuthor().write_storyboard(idea)
    return sb.model_copy(update={"title_es": title, "hook_es": hook, "keywords": []})


def timings(*edges: float) -> str:
    """alignment_json with one beat between every two edges."""
    beats = [
        {"beat_id": f"b{i}", "start": a, "end": b}
        for i, (a, b) in enumerate(zip(edges, edges[1:], strict=False), start=1)
    ]
    return json.dumps({"beats": beats})


def publish_short(
    session,
    vid: str,
    sb: Storyboard | None = None,
    *,
    feed: int | None = 200,
    stayed: int | None = 40,
    pct: float | None = 50.0,
    at: datetime = NIGHT,
    post: bool = True,
    line: str = "educacion",
    alignment: str | None = None,
    curve: list[float] | None = None,
) -> str:
    """A Short that is live on YouTube, with its row in ``short_results``."""
    sb = sb or storyboard()
    draft = Draft(
        idea_id=f"idea-{vid}",
        idea_source="radar",
        content_line=line,
        state=DraftState.approved,
        storyboard_json=sb.model_dump_json(),
        alignment_json=alignment,
        created_at=at - timedelta(days=1),
    )
    session.add(draft)
    session.flush()
    session.add(
        Publication(
            draft_id=draft.id,
            platform=Platform.youtube,
            status=PubStatus.published,
            adapter="api",
            external_id=vid,
            published_at=at,
        )
    )
    if post:
        session.add(
            SocialPost(
                account_key="youtube",
                network="youtube",
                external_id=vid,
                media_type="SHORT",
                published_at=at,
                fetched_at=at,
            )
        )
    session.add(
        ShortResult(
            external_id=vid,
            account_key="youtube",
            feed_views=feed,
            feed_engaged_views=stayed,
            feed_watched_pct=pct,
            views=feed,
            engaged_views=stayed,
            watched_pct=pct,
            retention=curve,
            fetched_at=at,
        )
    )
    session.flush()
    return draft.id


def publish_history(session, each: int = 6) -> None:
    """Half about AI (many stay), half about SQL (few stay); both at night and in the afternoon."""
    for i in range(each):
        at = (NIGHT if i % 2 else AFTERNOON) + timedelta(days=i)
        publish_short(session, f"ia{i}", storyboard(IA), stayed=70, at=at)
        publish_short(
            session, f"sql{i}", storyboard(DATA, "¿Por qué tarda tu consulta?"), stayed=18, at=at
        )
