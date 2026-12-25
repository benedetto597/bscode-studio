"""Daily read-only collection of Facebook Page metrics."""

from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy.orm import Session, sessionmaker

from bscode_studio.config import Settings
from bscode_studio.metrics.accounts import Account, AccountToken, mark_revoked
from bscode_studio.metrics.graph_read import (
    fetch_insights_split,
    fetch_item_insights,
    fetch_list,
    summary_total,
)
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

PT = ZoneInfo("America/Los_Angeles")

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


def _fb_permalink(raw: object) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    url = raw.strip()
    return f"https://www.facebook.com{url}" if url.startswith("/") else url


def _attachment_media_type(item: dict[str, Any]) -> str | None:
    attachments = item.get("attachments")
    data = attachments.get("data") if isinstance(attachments, dict) else None
    if not isinstance(data, list) or not data or not isinstance(data[0], dict):
        return None
    mt = data[0].get("media_type")
    return str(mt).upper() if isinstance(mt, str) and mt.strip() else None


def _sum_reaction_map(raw: object) -> int | None:
    if not isinstance(raw, dict):
        return None
    if not raw:
        return 0
    nums = [n for n in (as_int(v) for v in raw.values()) if n is not None]
    return sum(nums) if nums else None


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
            end_dt = parse_timestamp(entry.get("end_time"))
            if end_dt is None:
                continue
            day = end_dt.astimezone(PT).date() - timedelta(days=1)
            val = as_int(entry.get("value"))
            if day in window and val is not None:
                day_values.setdefault(day, {})[col] = val


def collect_facebook(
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
        err, _stop = fetch_insights_split(
            gc,
            account.key,
            f"{page_id}/insights",
            FB_PAGE_METRICS,
            params,
            lambda r: _parse_fb_page_insights(r, window, day_values),
        )
        if err:
            partial_detail = partial_detail or err

        save_account_days(
            session_factory,
            account,
            days=days,
            followers=as_int(page.get("followers_count")),
            media_count=None,
            day_values=day_values,
            now=now,
        )

        posts: list[dict[str, Any]] = []

        post_items, err = fetch_list(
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
                raw_ins = fetch_item_insights(gc, f"{post_id}/insights", FB_POST_METRICS)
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
                    "caption_short": short_caption(item.get("message")),
                    "media_type": _attachment_media_type(item),
                    "published_at": parse_timestamp(item.get("created_time")),
                    "reach": as_int(raw_ins.get("post_total_media_view_unique")),
                    "views": as_int(raw_ins.get("post_media_view")),
                    "likes": summary_total(item.get("reactions")),
                    "comments": summary_total(item.get("comments")),
                    "saves": None,
                    "shares": as_int(shares_raw.get("count"))
                    if isinstance(shares_raw, dict)
                    else None,
                }
            )

        reel_items, err = fetch_list(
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
                raw_ins = fetch_item_insights(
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
                    "caption_short": short_caption(item.get("description")),
                    "media_type": "REELS",
                    "published_at": parse_timestamp(item.get("created_time")),
                    "reach": as_int(raw_ins.get("post_impressions_unique")),
                    "views": as_int(raw_ins.get("blue_reels_play_count")),
                    "likes": _sum_reaction_map(raw_ins.get("post_video_likes_by_reaction_type")),
                    "comments": as_int(actions.get("COMMENT"))
                    if isinstance(actions, dict)
                    else None,
                    "saves": None,
                    "shares": as_int(actions.get("SHARE")) if isinstance(actions, dict) else None,
                }
            )

        save_posts(session_factory, account, posts, now)
    except MetaAuthError as exc:
        mark_revoked(settings.secrets_dir, account.key, now, rejected=exc.rejected)
        return Result(account.key, account.network, "reconnect", "Token revocado; reconecta")

    if partial_detail:
        return Result(account.key, account.network, "partial", partial_detail)
    return Result(account.key, account.network, "ok")
