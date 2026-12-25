"""Daily read-only collection of Instagram, Facebook and YouTube growth metrics."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy.orm import Session, sessionmaker

from bscode_studio.config import Settings
from bscode_studio.db.models import ShortResult, SocialMetric, SocialPost, YouTubeProgress
from bscode_studio.metrics.accounts import (
    Account,
    AccountToken,
    load_token,
    mark_revoked,
    readable,
    save_token,
)
from bscode_studio.metrics.last_results import save_results
from bscode_studio.metrics.oauth import IG_GRAPH_HOST, instagram_refresh
from bscode_studio.metrics.youtube import ChannelRead, ShortRead, YouTubeReadError, read_channel
from bscode_studio.publish.base import PublishError
from bscode_studio.publish.meta_graph import GraphClient, MetaAuthError
from bscode_studio.publish.youtube_auth import TOKEN_FILE as YOUTUBE_TOKEN_FILE
from bscode_studio.publish.youtube_auth import AuthMissing

log = logging.getLogger(__name__)

PT = ZoneInfo("America/Los_Angeles")
REFRESH_INTERVAL = timedelta(days=7)

IG_DAY_METRICS = ("reach", "views", "total_interactions")
IG_DAY_MAP = {"reach": "reach", "views": "views", "total_interactions": "interactions"}
IG_MEDIA_FIELDS = (
    "id,caption,media_type,media_product_type,permalink,timestamp,like_count,comments_count"
)
IG_MEDIA_FIELDS_FALLBACK = "id,media_type,permalink,timestamp,like_count,comments_count"
IG_POST_METRICS = "reach,views,likes,comments,saved,shares"
IG_POST_METRICS_FALLBACK = "reach,likes,comments,saved,shares"

FB_PAGE_METRICS = ("page_total_media_view_unique", "page_media_view", "page_post_engagements")
FB_PAGE_MAP = {
    "page_total_media_view_unique": "reach",
    "page_media_view": "views",
    "page_post_engagements": "interactions",
}
FB_POST_FIELDS = (
    "id,message,permalink_url,created_time,attachments{media_type},shares,"
    "comments.limit(0).summary(true),reactions.limit(0).summary(true)"
)
# Comments and reactions need pages_read_user_content, which is not requested.
FB_POST_FIELDS_FALLBACK = "id,message,permalink_url,created_time,attachments{media_type},shares"
FB_POST_METRICS = "post_total_media_view_unique,post_media_view"
FB_REEL_FIELDS = "id,description,permalink_url,created_time,updated_time"
FB_REEL_FIELDS_FALLBACK = "id,description,updated_time"
FB_REEL_METRICS = (
    "blue_reels_play_count,post_impressions_unique,"
    "post_video_likes_by_reaction_type,post_video_social_actions"
)
FB_REEL_METRICS_FALLBACK = (
    "blue_reels_play_count,post_video_likes_by_reaction_type,post_video_social_actions"
)


@dataclass(frozen=True)
class Result:
    key: str
    network: str
    status: str
    detail: str = ""


# --- parsing helpers -------------------------------------------------------------------------


def _as_int(value: object) -> int | None:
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


def _short_caption(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = " ".join(raw.split())
    return cleaned[:140] if cleaned else None


def _parse_timestamp(raw: object) -> datetime | None:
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


def _fb_permalink(raw: object) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    url = raw.strip()
    return f"https://www.facebook.com{url}" if url.startswith("/") else url


def _summary_total(raw: object) -> int | None:
    summary = raw.get("summary") if isinstance(raw, dict) else None
    return _as_int(summary.get("total_count")) if isinstance(summary, dict) else None


def _attachment_media_type(item: dict[str, Any]) -> str | None:
    attachments = item.get("attachments")
    data = attachments.get("data") if isinstance(attachments, dict) else None
    if not isinstance(data, list) or not data or not isinstance(data[0], dict):
        return None
    mt = data[0].get("media_type")
    return str(mt).upper() if isinstance(mt, str) and mt.strip() else None


def _first_insight_value(entry: dict[str, Any]) -> object:
    values = entry.get("values")
    if isinstance(values, list) and values and isinstance(values[0], dict):
        return values[0].get("value")
    return None


def _sum_reaction_map(raw: object) -> int | None:
    if not isinstance(raw, dict):
        return None
    if not raw:
        return 0
    nums = [n for n in (_as_int(v) for v in raw.values()) if n is not None]
    return sum(nums) if nums else None


# --- persistence helpers ---------------------------------------------------------------------


def _upsert_metric(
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


def _save_account_days(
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
        _upsert_metric(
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
                _upsert_metric(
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


def _save_posts(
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


# --- Graph fetch helpers ---------------------------------------------------------------------


def _fetch_insights_split(
    gc: GraphClient,
    account_key: str,
    path: str,
    metrics: Sequence[str],
    params: dict[str, object],
    parse_fn: Callable[[dict[str, Any]], None],
) -> tuple[str | None, bool]:
    """Fetch a metric bundle; on Graph error 100 retry each metric alone.

    Returns ``(error_detail, stop_retryable)``. Re-raises ``MetaAuthError``.
    """
    try:
        parse_fn(gc.get(path, metric=",".join(metrics), **params))
        return None, False
    except MetaAuthError:
        raise
    except PublishError as exc:
        if exc.code != 100:
            log.warning("metrics %s: insights %s failed (%s)", account_key, path, exc)
            return str(exc), exc.retryable
    detail: str | None = None
    for metric in metrics:
        try:
            parse_fn(gc.get(path, metric=metric, **params))
        except MetaAuthError:
            raise
        except PublishError as single_exc:
            if single_exc.code == 100:
                continue
            detail = detail or str(single_exc)
            log.warning("metrics %s: insight %s failed (%s)", account_key, metric, single_exc)
            if single_exc.retryable:
                return detail, True
    return detail, False


def _fetch_list(
    gc: GraphClient,
    account_key: str,
    path: str,
    fields: str,
    fallback_fields: str,
    limit: int,
    *,
    fallback_only_on_100: bool,
) -> tuple[list[Any] | None, str | None]:
    """Fetch a paginated list edge, retrying with reduced fields when Meta refuses the full set."""
    try:
        raw = gc.get(path, fields=fields, limit=limit).get("data")
        return (raw if isinstance(raw, list) else []), None
    except MetaAuthError:
        raise
    except PublishError as exc:
        can_retry = exc.code == 100 if fallback_only_on_100 else not exc.retryable
        if not can_retry:
            log.warning("metrics %s: %s failed (%s)", account_key, path, exc)
            return None, str(exc)
    try:
        raw = gc.get(path, fields=fallback_fields, limit=limit).get("data")
        return (raw if isinstance(raw, list) else []), None
    except MetaAuthError:
        raise
    except PublishError as exc:
        log.warning("metrics %s: %s fallback failed (%s)", account_key, path, exc)
        return None, str(exc)


def _fetch_item_insights(
    gc: GraphClient,
    path: str,
    metrics: str,
    fallback_metrics: str | None = None,
) -> dict[str, object]:
    """Fetch lifetime insights for one post/reel.

    Re-raises ``MetaAuthError`` and retryable ``PublishError``; non-retryable failures fall back
    (if configured) or return ``{}`` so the post keeps what the list gave.
    """

    def _read(metric_list: str) -> dict[str, object]:
        resp = gc.get(path, metric=metric_list)
        return {
            str(entry["name"]): _first_insight_value(entry)
            for entry in resp.get("data") or []
            if isinstance(entry, dict) and entry.get("name")
        }

    try:
        return _read(metrics)
    except MetaAuthError:
        raise
    except PublishError as exc:
        if exc.retryable:
            raise
        if not fallback_metrics:
            return {}
    try:
        return _read(fallback_metrics)
    except MetaAuthError:
        raise
    except PublishError as exc:
        if exc.retryable:
            raise
        return {}


# --- Instagram -------------------------------------------------------------------------------


def _parse_ig_day_insights(resp: dict[str, Any], target: dict[str, int | None]) -> None:
    for item in resp.get("data") or []:
        if not isinstance(item, dict):
            continue
        col = IG_DAY_MAP.get(str(item.get("name") or ""))
        tv = item.get("total_value") if col else None
        val = _as_int(tv.get("value")) if isinstance(tv, dict) else None
        if col and val is not None:
            target[col] = val


def _collect_instagram(
    settings: Settings,
    session_factory: sessionmaker[Session],
    account: Account,
    token: AccountToken,
    now: datetime,
    http: httpx.Client,
) -> Result:
    # Page tokens do not expire, so there is nothing to refresh.
    if not token.via_page and (
        token.refreshed_at is None or now - token.refreshed_at >= REFRESH_INTERVAL
    ):
        try:
            token = instagram_refresh(token, http=http, now=now)
            save_token(settings.secrets_dir, account.key, token)
        except Exception as exc:
            log.warning("metrics %s: token refresh failed (%s)", account.key, type(exc).__name__)

    if token.via_page:
        gc = GraphClient(settings.meta_graph_version, token.access_token, http=http)
        profile_path, id_field = token.account_id, "id"  # "me" would be the page
    else:
        gc = GraphClient(
            settings.meta_graph_version,
            token.access_token,
            http=http,
            host=IG_GRAPH_HOST,
            token_in_query=True,
        )
        profile_path, id_field = "me", "user_id"
    try:
        profile = gc.get(profile_path, fields=f"{id_field},username,followers_count,media_count")
    except MetaAuthError as exc:
        mark_revoked(settings.secrets_dir, account.key, now, rejected=exc.rejected)
        return Result(account.key, account.network, "reconnect", "Token revocado; reconecta")
    except PublishError as exc:
        log.warning("metrics %s: profile failed (%s)", account.key, exc)
        return Result(account.key, account.network, "error", str(exc))

    user_id = str(profile.get(id_field) or token.account_id)
    tz = ZoneInfo(settings.timezone)
    today = now.astimezone(tz).date()
    days = (today - timedelta(days=1), today - timedelta(days=2), today - timedelta(days=3))
    day_values: dict[date, dict[str, int | None]] = {}
    partial_detail = ""

    try:
        for day in days:
            bucket: dict[str, int | None] = {}
            params: dict[str, object] = {
                "period": "day",
                "metric_type": "total_value",
                "since": int(datetime.combine(day, time(0), tzinfo=tz).timestamp()),
                "until": int(
                    datetime.combine(day + timedelta(days=1), time(0), tzinfo=tz).timestamp()
                ),
            }
            err, stop = _fetch_insights_split(
                gc,
                account.key,
                f"{user_id}/insights",
                IG_DAY_METRICS,
                params,
                lambda r, b=bucket: _parse_ig_day_insights(r, b),
            )
            day_values[day] = bucket
            if err:
                partial_detail = partial_detail or err
            if stop:
                break

        _save_account_days(
            session_factory,
            account,
            days=days,
            followers=_as_int(profile.get("followers_count")),
            media_count=_as_int(profile.get("media_count")),
            day_values=day_values,
            now=now,
        )

        media_items, err = _fetch_list(
            gc,
            account.key,
            f"{user_id}/media",
            IG_MEDIA_FIELDS,
            IG_MEDIA_FIELDS_FALLBACK,
            settings.metrics_posts_limit,
            fallback_only_on_100=True,
        )
        if err:
            partial_detail = partial_detail or err

        posts: list[dict[str, Any]] = []
        for item in media_items or []:
            if not isinstance(item, dict) or not item.get("id"):
                partial_detail = partial_detail or "Respuesta inesperada en publicaciones"
                continue
            media_id = str(item["id"])
            try:
                raw_ins = _fetch_item_insights(
                    gc, f"{media_id}/insights", IG_POST_METRICS, IG_POST_METRICS_FALLBACK
                )
            except MetaAuthError:
                raise
            except PublishError as exc:
                partial_detail = partial_detail or str(exc)
                log.warning("metrics %s: post insights stopped (%s)", account.key, exc)
                break
            ins = {k: _as_int(v) for k, v in raw_ins.items()}
            raw_type = item.get("media_type")
            media_type = (
                "REELS"
                if item.get("media_product_type") == "REELS"
                else (str(raw_type) if isinstance(raw_type, str) and raw_type else None)
            )
            permalink = item.get("permalink")
            posts.append(
                {
                    "external_id": media_id,
                    "permalink": str(permalink)
                    if isinstance(permalink, str) and permalink
                    else None,
                    "caption_short": _short_caption(item.get("caption")),
                    "media_type": media_type,
                    "published_at": _parse_timestamp(item.get("timestamp")),
                    "reach": ins.get("reach"),
                    "views": ins.get("views"),
                    "likes": ins.get("likes")
                    if ins.get("likes") is not None
                    else _as_int(item.get("like_count")),
                    "comments": ins.get("comments")
                    if ins.get("comments") is not None
                    else _as_int(item.get("comments_count")),
                    "saves": ins.get("saved"),
                    "shares": ins.get("shares"),
                }
            )
        _save_posts(session_factory, account, posts, now)
    except MetaAuthError as exc:
        mark_revoked(settings.secrets_dir, account.key, now, rejected=exc.rejected)
        return Result(account.key, account.network, "reconnect", "Token revocado; reconecta")

    if partial_detail:
        return Result(account.key, account.network, "partial", partial_detail)
    return Result(account.key, account.network, "ok")


# --- Facebook --------------------------------------------------------------------------------


def _parse_fb_page_insights(
    resp: dict[str, Any], window: set[date], day_values: dict[date, dict[str, int | None]]
) -> None:
    for item in resp.get("data") or []:
        if not isinstance(item, dict):
            continue
        col = FB_PAGE_MAP.get(str(item.get("name") or ""))
        if not col:
            continue
        for entry in item.get("values") or []:
            if not isinstance(entry, dict):
                continue
            end_dt = _parse_timestamp(entry.get("end_time"))
            if end_dt is None:
                continue
            day = end_dt.astimezone(PT).date() - timedelta(days=1)
            val = _as_int(entry.get("value"))
            if day in window and val is not None:
                day_values.setdefault(day, {})[col] = val


def _collect_facebook(
    settings: Settings,
    session_factory: sessionmaker[Session],
    account: Account,
    token: AccountToken,
    now: datetime,
    http: httpx.Client,
) -> Result:
    gc = GraphClient(settings.meta_graph_version, token.access_token, http=http)
    page_id = token.account_id
    try:
        page = gc.get(page_id, fields="followers_count")
    except MetaAuthError as exc:
        mark_revoked(settings.secrets_dir, account.key, now, rejected=exc.rejected)
        return Result(account.key, account.network, "reconnect", "Token revocado; reconecta")
    except PublishError as exc:
        log.warning("metrics %s: page profile failed (%s)", account.key, exc)
        return Result(account.key, account.network, "error", str(exc))

    tz = ZoneInfo(settings.timezone)
    today = now.astimezone(tz).date()
    days = (today - timedelta(days=1), today - timedelta(days=2), today - timedelta(days=3))
    window = set(days)
    day_values: dict[date, dict[str, int | None]] = {}
    partial_detail = ""

    try:
        params: dict[str, object] = {
            "period": "day",
            "since": int(datetime.combine(days[2], time(0), tzinfo=PT).timestamp()),
            "until": int(now.timestamp()),
        }
        err, _stop = _fetch_insights_split(
            gc,
            account.key,
            f"{page_id}/insights",
            FB_PAGE_METRICS,
            params,
            lambda r: _parse_fb_page_insights(r, window, day_values),
        )
        if err:
            partial_detail = partial_detail or err

        _save_account_days(
            session_factory,
            account,
            days=days,
            followers=_as_int(page.get("followers_count")),
            media_count=None,
            day_values=day_values,
            now=now,
        )

        posts: list[dict[str, Any]] = []

        post_items, err = _fetch_list(
            gc,
            account.key,
            f"{page_id}/published_posts",
            FB_POST_FIELDS,
            FB_POST_FIELDS_FALLBACK,
            settings.metrics_posts_limit,
            fallback_only_on_100=False,
        )
        if err:
            partial_detail = partial_detail or err
        for item in post_items or []:
            if not isinstance(item, dict) or not item.get("id"):
                partial_detail = partial_detail or "Respuesta inesperada en publicaciones"
                continue
            post_id = str(item["id"])
            try:
                raw_ins = _fetch_item_insights(gc, f"{post_id}/insights", FB_POST_METRICS)
            except MetaAuthError:
                raise
            except PublishError as exc:
                partial_detail = partial_detail or str(exc)
                log.warning("metrics %s: post insights stopped (%s)", account.key, exc)
                break
            shares_raw = item.get("shares")
            posts.append(
                {
                    "external_id": post_id,
                    "permalink": _fb_permalink(item.get("permalink_url")),
                    "caption_short": _short_caption(item.get("message")),
                    "media_type": _attachment_media_type(item),
                    "published_at": _parse_timestamp(item.get("created_time")),
                    "reach": _as_int(raw_ins.get("post_total_media_view_unique")),
                    "views": _as_int(raw_ins.get("post_media_view")),
                    "likes": _summary_total(item.get("reactions")),
                    "comments": _summary_total(item.get("comments")),
                    "saves": None,
                    "shares": _as_int(shares_raw.get("count"))
                    if isinstance(shares_raw, dict)
                    else None,
                }
            )

        reel_items, err = _fetch_list(
            gc,
            account.key,
            f"{page_id}/video_reels",
            FB_REEL_FIELDS,
            FB_REEL_FIELDS_FALLBACK,
            settings.metrics_posts_limit,
            fallback_only_on_100=False,
        )
        if err:
            partial_detail = partial_detail or err
        for item in reel_items or []:
            if not isinstance(item, dict) or not item.get("id"):
                partial_detail = partial_detail or "Respuesta inesperada en reels"
                continue
            reel_id = str(item["id"])
            try:
                raw_ins = _fetch_item_insights(
                    gc, f"{reel_id}/video_insights", FB_REEL_METRICS, FB_REEL_METRICS_FALLBACK
                )
            except MetaAuthError:
                raise
            except PublishError as exc:
                partial_detail = partial_detail or str(exc)
                log.warning("metrics %s: reel insights stopped (%s)", account.key, exc)
                break
            actions = raw_ins.get("post_video_social_actions")
            posts.append(
                {
                    "external_id": reel_id,
                    "permalink": _fb_permalink(item.get("permalink_url")),
                    "caption_short": _short_caption(item.get("description")),
                    "media_type": "REELS",
                    "published_at": _parse_timestamp(item.get("created_time")),
                    "reach": _as_int(raw_ins.get("post_impressions_unique")),
                    "views": _as_int(raw_ins.get("blue_reels_play_count")),
                    "likes": _sum_reaction_map(raw_ins.get("post_video_likes_by_reaction_type")),
                    "comments": _as_int(actions.get("COMMENT"))
                    if isinstance(actions, dict)
                    else None,
                    "saves": None,
                    "shares": _as_int(actions.get("SHARE")) if isinstance(actions, dict) else None,
                }
            )

        _save_posts(session_factory, account, posts, now)
    except MetaAuthError as exc:
        mark_revoked(settings.secrets_dir, account.key, now, rejected=exc.rejected)
        return Result(account.key, account.network, "reconnect", "Token revocado; reconecta")

    if partial_detail:
        return Result(account.key, account.network, "partial", partial_detail)
    return Result(account.key, account.network, "ok")


# --- YouTube ---------------------------------------------------------------------------------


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


def _collect_youtube(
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
            _upsert_metric(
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
    _save_posts(session_factory, account, read.posts, now)
    status = "partial" if read.failed else "ok"
    return Result(account.key, account.network, status, read.detail)


# --- entry point -----------------------------------------------------------------------------


def _collect_account(
    settings: Settings,
    session_factory: sessionmaker[Session],
    account: Account,
    now: datetime,
    http: httpx.Client,
) -> Result:
    if account.network == "youtube":
        return _collect_youtube(settings, session_factory, account, now, http)
    token = load_token(settings.secrets_dir, account.key)
    if token is None:
        return Result(account.key, account.network, "not_connected", "Sin conexión")
    if token.revoked_at is not None:
        return Result(account.key, account.network, "reconnect", "Token revocado; reconecta")
    if token.expires_at is not None and token.expires_at <= now:
        return Result(account.key, account.network, "reconnect", "Token caducado; reconecta")
    if account.network == "instagram":
        return _collect_instagram(settings, session_factory, account, token, now, http)
    return _collect_facebook(settings, session_factory, account, token, now, http)


def collect_all(
    settings: Settings,
    session_factory: sessionmaker[Session],
    now: datetime,
    http: httpx.Client | None = None,
    only: set[str] | None = None,
) -> list[Result]:
    """Collect metrics for all configured accounts (or ``only``). Never raises for one account."""
    accounts = [a for a in readable(settings) if only is None or a.key in only]
    results: list[Result] = []
    own = http is None
    client = http or httpx.Client(timeout=30)
    try:
        for account in accounts:
            try:
                results.append(_collect_account(settings, session_factory, account, now, client))
            except Exception as exc:
                log.warning("metrics %s: unexpected error (%s)", account.key, type(exc).__name__)
                results.append(
                    Result(
                        account.key,
                        account.network,
                        "error",
                        f"Error inesperado ({type(exc).__name__})",
                    )
                )
    finally:
        if own:
            client.close()
    try:
        save_results(settings.data_dir, results, now)
    except OSError as exc:
        log.warning("metrics: could not save last results (%s)", type(exc).__name__)
    return results
