"""Storage and value-parsing helpers for collected metrics."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from bscode_studio.db.models import SocialMetric, SocialPost
from bscode_studio.metrics.accounts import Account


@dataclass(frozen=True)
class Result:
    key: str
    network: str
    status: str
    detail: str = ""


# --- parsing helpers -------------------------------------------------------------------------


def as_int(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return None
    return None


def short_caption(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = " ".join(raw.split())
    return cleaned[:140] if cleaned else None


def parse_timestamp(raw: object) -> datetime | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, int | float):
        try:
            return datetime.fromtimestamp(float(raw), tz=UTC)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            try:
                return datetime.fromtimestamp(float(text), tz=UTC)
            except (OverflowError, OSError, ValueError):
                return None
        return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)
    return None


# --- persistence helpers ---------------------------------------------------------------------


def upsert_metric(
    session: Session,
    *,
    account_key: str,
    network: str,
    metric_date: date,
    followers: int | None,
    media_count: int | None,
    reach: int | None,
    views: int | None,
    interactions: int | None,
    fetched_at: datetime,
) -> None:
    row = session.get(SocialMetric, (account_key, network, metric_date))
    if row is None:
        session.add(
            SocialMetric(
                account_key=account_key,
                network=network,
                metric_date=metric_date,
                followers=followers,
                media_count=media_count,
                reach=reach,
                views=views,
                interactions=interactions,
                fetched_at=fetched_at,
            )
        )
        return
    if row.followers is None and followers is not None:
        row.followers = followers
    if row.media_count is None and media_count is not None:
        row.media_count = media_count
    for col, val in (("reach", reach), ("views", views), ("interactions", interactions)):
        if val is not None:
            setattr(row, col, val)
    row.fetched_at = fetched_at


def _upsert_post(session: Session, *, account: Account, fetched_at: datetime, **data: Any) -> None:
    row = session.get(SocialPost, (account.network, data["external_id"]))
    if row is None:
        session.add(
            SocialPost(
                account_key=account.key,
                network=account.network,
                fetched_at=fetched_at,
                **data,
            )
        )
        return
    row.account_key = account.key
    for field, value in data.items():
        if field != "external_id" and value is not None:
            setattr(row, field, value)
    row.fetched_at = fetched_at


def save_account_days(
    session_factory: sessionmaker[Session],
    account: Account,
    *,
    days: tuple[date, date, date],
    followers: int | None,
    media_count: int | None,
    day_values: dict[date, dict[str, int | None]],
    now: datetime,
) -> None:
    d1, d2, d3 = days
    with session_factory() as session:
        d1_vals = day_values.get(d1, {})
        upsert_metric(
            session,
            account_key=account.key,
            network=account.network,
            metric_date=d1,
            followers=followers,
            media_count=media_count,
            reach=d1_vals.get("reach"),
            views=d1_vals.get("views"),
            interactions=d1_vals.get("interactions"),
            fetched_at=now,
        )
        for day in (d2, d3):
            vals = day_values.get(day, {})
            if any(vals.get(k) is not None for k in ("reach", "views", "interactions")):
                upsert_metric(
                    session,
                    account_key=account.key,
                    network=account.network,
                    metric_date=day,
                    followers=None,
                    media_count=None,
                    reach=vals.get("reach"),
                    views=vals.get("views"),
                    interactions=vals.get("interactions"),
                    fetched_at=now,
                )
        session.commit()


def save_posts(
    session_factory: sessionmaker[Session],
    account: Account,
    posts: list[dict[str, Any]],
    now: datetime,
) -> None:
    if not posts:
        return
    with session_factory() as session:
        for post in posts:
            _upsert_post(session, account=account, fetched_at=now, **post)
        session.commit()
