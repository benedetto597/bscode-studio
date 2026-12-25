"""Daily read-only collection of Instagram metrics."""

from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy.orm import Session, sessionmaker

from bscode_studio.config import Settings
from bscode_studio.metrics.accounts import Account, AccountToken, mark_revoked, save_token
from bscode_studio.metrics.graph_read import (
    fetch_insights_split,
    fetch_item_insights,
    fetch_list,
)
from bscode_studio.metrics.oauth import IG_GRAPH_HOST, instagram_refresh
from bscode_studio.metrics.store import (
    Result,
    as_int,
    parse_timestamp,
    save_account_days,
    save_posts,
    short_caption,
)
from bscode_studio.publish.base import PublishError
from bscode_studio.publish.meta_graph import GraphClient, MetaAuthError

log = logging.getLogger(__name__)

REFRESH_INTERVAL = timedelta(days=7)

IG_DAY_METRICS = ("reach", "views", "total_interactions")
IG_DAY_MAP = {"reach": "reach", "views": "views", "total_interactions": "interactions"}
IG_MEDIA_FIELDS = (
    "id,caption,media_type,media_product_type,permalink,timestamp,like_count,comments_count"
)
IG_MEDIA_FIELDS_FALLBACK = "id,media_type,permalink,timestamp,like_count,comments_count"
IG_POST_METRICS = "reach,views,likes,comments,saved,shares"
IG_POST_METRICS_FALLBACK = "reach,likes,comments,saved,shares"


def _parse_ig_day_insights(resp: dict[str, Any], target: dict[str, int | None]) -> None:
    for item in resp.get("data") or []:
        if not isinstance(item, dict):
            continue
        col = IG_DAY_MAP.get(str(item.get("name") or ""))
        tv = item.get("total_value") if col else None
        val = as_int(tv.get("value")) if isinstance(tv, dict) else None
        if col and val is not None:
            target[col] = val


def collect_instagram(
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
            err, stop = fetch_insights_split(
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

        save_account_days(
            session_factory,
            account,
            days=days,
            followers=as_int(profile.get("followers_count")),
            media_count=as_int(profile.get("media_count")),
            day_values=day_values,
            now=now,
        )

        media_items, err = fetch_list(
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
                raw_ins = fetch_item_insights(
                    gc, f"{media_id}/insights", IG_POST_METRICS, IG_POST_METRICS_FALLBACK
                )
            except MetaAuthError:
                raise
            except PublishError as exc:
                partial_detail = partial_detail or str(exc)
                log.warning("metrics %s: post insights stopped (%s)", account.key, exc)
                break
            ins = {k: as_int(v) for k, v in raw_ins.items()}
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
                    "caption_short": short_caption(item.get("caption")),
                    "media_type": media_type,
                    "published_at": parse_timestamp(item.get("timestamp")),
                    "reach": ins.get("reach"),
                    "views": ins.get("views"),
                    "likes": ins.get("likes")
                    if ins.get("likes") is not None
                    else as_int(item.get("like_count")),
                    "comments": ins.get("comments")
                    if ins.get("comments") is not None
                    else as_int(item.get("comments_count")),
                    "saves": ins.get("saved"),
                    "shares": ins.get("shares"),
                }
            )
        save_posts(session_factory, account, posts, now)
    except MetaAuthError as exc:
        mark_revoked(settings.secrets_dir, account.key, now, rejected=exc.rejected)
        return Result(account.key, account.network, "reconnect", "Token revocado; reconecta")

    if partial_detail:
        return Result(account.key, account.network, "partial", partial_detail)
    return Result(account.key, account.network, "ok")
