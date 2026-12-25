"""Daily read-only collection of YouTube metrics."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

import httpx
from sqlalchemy.orm import Session, sessionmaker

from bscode_studio.config import Settings
from bscode_studio.db.models import ShortResult, YouTubeProgress
from bscode_studio.metrics.accounts import Account
from bscode_studio.metrics.store import Result, save_posts, upsert_metric
from bscode_studio.metrics.youtube import ChannelRead, ShortRead, YouTubeReadError, read_channel
from bscode_studio.publish.youtube_auth import TOKEN_FILE as YOUTUBE_TOKEN_FILE
from bscode_studio.publish.youtube_auth import AuthMissing

_SHORT_RESULT_FIELDS = (
    "feed_views",
    "feed_engaged_views",
    "feed_watched_pct",
    "views",
    "engaged_views",
    "watched_pct",
    "retention",
)


def _save_shorts(
    session: Session,
    account: Account,
    shorts: Sequence[ShortRead],
    now: datetime,
) -> None:
    for item in shorts:
        row = session.get(ShortResult, item.external_id)
        if row is None:
            session.add(
                ShortResult(
                    external_id=item.external_id,
                    account_key=account.key,
                    feed_views=item.feed_views,
                    feed_engaged_views=item.feed_engaged_views,
                    feed_watched_pct=item.feed_watched_pct,
                    views=item.views,
                    engaged_views=item.engaged_views,
                    watched_pct=item.watched_pct,
                    retention=item.retention,
                    fetched_at=now,
                )
            )
            continue
        updated = False
        for col in _SHORT_RESULT_FIELDS:
            val = getattr(item, col)
            if val is not None:
                setattr(row, col, val)
                updated = True
        if updated:
            row.account_key = account.key
            row.fetched_at = now


def _save_progress(session: Session, account: Account, read: ChannelRead, now: datetime) -> None:
    row = session.get(YouTubeProgress, (account.key, read.last_day))
    if row is None:
        row = YouTubeProgress(account_key=account.key, metric_date=read.last_day)
        session.add(row)
    row.uploads_90d = read.uploads_90d
    if read.shorts_views_90d is not None:
        row.shorts_views_90d = read.shorts_views_90d
    if read.watch_minutes_365d is not None:
        row.watch_minutes_365d = read.watch_minutes_365d
    row.fetched_at = now


def collect_youtube(
    settings: Settings,
    session_factory: sessionmaker[Session],
    account: Account,
    now: datetime,
    http: httpx.Client,
) -> Result:
    if not (settings.secrets_dir / YOUTUBE_TOKEN_FILE).exists():
        return Result(account.key, account.network, "not_connected", "Sin conexión")
    try:
        read = read_channel(settings, now, http)
    except AuthMissing:
        return Result(account.key, account.network, "reconnect", "Vuelve a autorizar YouTube")
    except YouTubeReadError as exc:
        return Result(account.key, account.network, "error", str(exc))
    with session_factory() as session:
        for day in sorted({read.last_day, *read.days}):
            last = day == read.last_day
            values = read.days.get(day, {})
            upsert_metric(
                session,
                account_key=account.key,
                network=account.network,
                metric_date=day,
                followers=read.followers if last else None,
                media_count=read.media_count if last else None,
                reach=None,
                views=values.get("views"),
                interactions=values.get("interactions"),
                fetched_at=now,
            )
        _save_progress(session, account, read, now)
        _save_shorts(session, account, read.shorts, now)
        session.commit()
    save_posts(session_factory, account, read.posts, now)
    status = "partial" if read.failed else "ok"
    return Result(account.key, account.network, status, read.detail)
