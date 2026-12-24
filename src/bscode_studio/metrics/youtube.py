"""Read the connected YouTube channel: Data API always, Analytics only when it was authorized.

Every request is a read. Nothing here writes to the database or logs a token.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from bscode_studio.config import Settings
from bscode_studio.publish.youtube_auth import (
    METRICS_SCOPES,
    METRICS_TOKEN_FILE,
    AuthMissing,
    load_credentials,
)

DATA_API = "https://www.googleapis.com/youtube/v3"
ANALYTICS_API = "https://youtubeanalytics.googleapis.com/v2/reports"
PAGE = 50
MAX_PAGES = 10
VIEWS_DAYS = 28
SHORT_MAX_SECONDS = 180
SHORTS_LIMIT = 60
SHORTS_DAYS = 365
DAY_METRICS = "views,likes,comments,shares"
SHORT_METRICS = "views,engagedViews,averageViewPercentage"
NO_ANALYTICS = "Sin YouTube Analytics: faltan las horas y las vistas válidas"
_ANALYTICS_OFF = "Activa «YouTube Analytics API» en Google Cloud"
_DURATION = re.compile(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?")
_TRAILING_TAGS = re.compile(r"(?:\s*#\w+)+\s*$")


class YouTubeReadError(Exception):
    """A request failed. The message holds the status and the reason, never the response."""


@dataclass
class ShortRead:
    external_id: str
    feed_views: int | None = None
    feed_engaged_views: int | None = None
    feed_watched_pct: float | None = None
    views: int | None = None
    engaged_views: int | None = None
    watched_pct: float | None = None
    retention: list[float] | None = None


@dataclass
class ChannelRead:
    followers: int | None
    media_count: int | None
    posts: list[dict[str, Any]]
    uploads_90d: int
    last_day: date
    days: dict[date, dict[str, int | None]] = field(default_factory=dict)
    shorts_views_90d: int | None = None
    watch_minutes_365d: int | None = None
    shorts: list[ShortRead] = field(default_factory=list)
    detail: str = ""
    failed: bool = False


def _int(value: object) -> int | None:
    try:
        return int(value)  # type: ignore[call-overload]
    except (TypeError, ValueError):
        return None


def _float(value: object) -> float | None:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _seconds(duration: object) -> int | None:
    match = _DURATION.fullmatch(duration) if isinstance(duration, str) else None
    if match is None:
        return None
    d, h, m, s = (int(g or 0) for g in match.groups())
    return d * 86400 + h * 3600 + m * 60 + s


def _get(http: httpx.Client, url: str, token: str, **params: object) -> dict[str, Any]:
    try:
        resp = http.get(url, params=params, headers={"Authorization": f"Bearer {token}"})  # type: ignore[arg-type]
        data = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise YouTubeReadError(type(exc).__name__) from None
    if resp.status_code == 200 and isinstance(data, dict):
        return data
    try:
        reason = str(data["error"]["errors"][0]["reason"])
    except (KeyError, IndexError, TypeError):
        reason = ""
    if resp.status_code == 401:
        raise AuthMissing(f"HTTP 401 {reason}".strip())
    if reason == "accessNotConfigured":
        raise YouTubeReadError(_ANALYTICS_OFF)
    raise YouTubeReadError(f"HTTP {resp.status_code} {reason}".strip())


def _post(video: dict[str, Any]) -> dict[str, Any]:
    snippet, stats = video.get("snippet") or {}, video.get("statistics") or {}
    seconds = _seconds((video.get("contentDetails") or {}).get("duration"))
    short = seconds is not None and 0 < seconds <= SHORT_MAX_SECONDS
    vid = str(video["id"])
    title = str(snippet.get("title") or "")
    return {
        "external_id": vid,
        "permalink": f"https://youtube.com/shorts/{vid}"
        if short
        else f"https://www.youtube.com/watch?v={vid}",
        "caption_short": (_TRAILING_TAGS.sub("", title).strip() or title)[:140] or None,
        "media_type": "SHORT" if short else "VIDEO",
        "published_at": datetime.fromisoformat(snippet["publishedAt"]).astimezone(UTC),
        "reach": None,
        "views": _int(stats.get("viewCount")),
        "likes": _int(stats.get("likeCount")),
        "comments": _int(stats.get("commentCount")),
        "saves": None,
        "shares": None,
    }


def _public_videos(
    http: httpx.Client, token: str, uploads: str, since: date, tz: ZoneInfo, limit: int
) -> tuple[list[dict[str, Any]], int]:
    """Newest first: at least ``limit`` videos and everything published since ``since``."""
    posts: list[dict[str, Any]] = []
    recent = 0
    page: dict[str, object] = {}
    for _ in range(MAX_PAGES):
        listed = _get(
            http,
            f"{DATA_API}/playlistItems",
            token,
            part="contentDetails",
            playlistId=uploads,
            maxResults=PAGE,
            **page,
        )
        ids = [i["contentDetails"]["videoId"] for i in listed.get("items") or []]
        if not ids:
            break
        found = _get(
            http,
            f"{DATA_API}/videos",
            token,
            part="snippet,status,contentDetails,statistics",
            id=",".join(ids),
            maxResults=PAGE,
        )
        reached_old = False
        for video in found.get("items") or []:
            status = video.get("status") or {}
            # An unfinished upload stays listed as public, with no length and no views.
            if status.get("privacyStatus") != "public" or status.get("uploadStatus") != "processed":
                continue
            post = _post(video)
            posts.append(post)
            if post["published_at"].astimezone(tz).date() >= since:
                recent += 1
            else:
                reached_old = True
        next_page = listed.get("nextPageToken")
        if not next_page or (reached_old and len(posts) >= limit):
            break
        page = {"pageToken": next_page}
    return posts, recent


def _is_shorts(kind: object) -> bool:
    return str(kind).lower() == "shorts"


def _report(
    http: httpx.Client,
    token: str,
    channel: str,
    last_day: date,
    days: int,
    metrics: str,
    dimensions: str,
    **extra: object,
) -> list[list[Any]]:
    data = _get(
        http,
        ANALYTICS_API,
        token,
        ids=f"channel=={channel}",
        startDate=(last_day - timedelta(days=days - 1)).isoformat(),
        endDate=last_day.isoformat(),
        metrics=metrics,
        dimensions=dimensions,
        **extra,
    )
    return data.get("rows") or []


def _read_analytics(http: httpx.Client, token: str, channel: str, read: ChannelRead) -> None:
    for day, views, *actions in _report(
        http, token, channel, read.last_day, VIEWS_DAYS, DAY_METRICS, "day"
    ):
        read.days[date.fromisoformat(day)] = {
            "views": _int(views),
            "interactions": sum(_int(a) or 0 for a in actions),
        }
    rows = _report(http, token, channel, read.last_day, 90, "engagedViews", "creatorContentType")
    read.shorts_views_90d = sum(_int(n) or 0 for kind, n in rows if _is_shorts(kind))
    # YouTube leaves only the Shorts feed out of the watch hours it asks for: a Short opened
    # from search or from the channel page counts, so this goes by where the view came from.
    rows = _report(
        http,
        token,
        channel,
        read.last_day,
        SHORTS_DAYS,
        "estimatedMinutesWatched",
        "insightTrafficSourceType",
    )
    read.watch_minutes_365d = sum(_int(n) or 0 for kind, n in rows if not _is_shorts(kind))


def _read_shorts(http: httpx.Client, token: str, channel: str, read: ChannelRead) -> None:
    since = read.last_day - timedelta(days=SHORTS_DAYS - 1)
    candidates = sorted(
        (
            p
            for p in read.posts
            if p.get("media_type") == "SHORT"
            and p.get("published_at") is not None
            and p["published_at"].date() >= since
        ),
        key=lambda p: p["published_at"],
        reverse=True,
    )[:SHORTS_LIMIT]
    if not candidates:
        return
    ids = [str(p["external_id"]) for p in candidates]
    rows = _report(
        http,
        token,
        channel,
        read.last_day,
        SHORTS_DAYS,
        SHORT_METRICS,
        "video,insightTrafficSourceType",
        filters="video==" + ",".join(ids),
    )
    by_video: dict[str, list[list[Any]]] = {}
    for row in rows:
        if len(row) >= 5:
            by_video.setdefault(str(row[0]), []).append(row)

    for vid in ids:
        video_rows = by_video.get(vid)
        if not video_rows:
            continue
        total_views = 0
        total_engaged = 0
        weighted_pct = 0.0
        weighted_engaged = 0
        feed_views: int | None = None
        feed_engaged: int | None = None
        feed_pct: float | None = None
        for _, source, raw_views, raw_engaged, raw_pct in video_rows:
            v = _int(raw_views) or 0
            e = _int(raw_engaged) or 0
            pct = _float(raw_pct)
            total_views += v
            total_engaged += e
            if e > 0 and pct is not None:
                weighted_pct += pct * e
                weighted_engaged += e
            if _is_shorts(source):
                feed_views = v
                feed_engaged = e
                feed_pct = pct if e > 0 else None
        retention: list[float] | None = None
        try:
            curve_rows = _report(
                http,
                token,
                channel,
                read.last_day,
                SHORTS_DAYS,
                "audienceWatchRatio",
                "elapsedVideoTimeRatio",
                filters=f"video=={vid}",
            )
        except YouTubeReadError as exc:
            read.failed = True
            if not read.detail:
                read.detail = str(exc)
        else:
            points = [
                (elapsed, ratio)
                for raw_elapsed, raw_ratio in curve_rows
                if (elapsed := _float(raw_elapsed)) is not None
                and (ratio := _float(raw_ratio)) is not None
            ]
            retention = [ratio for _, ratio in sorted(points)] if points else None
        read.shorts.append(
            ShortRead(
                external_id=vid,
                feed_views=feed_views,
                feed_engaged_views=feed_engaged,
                feed_watched_pct=feed_pct,
                views=total_views,
                engaged_views=total_engaged,
                watched_pct=weighted_pct / weighted_engaged if weighted_engaged > 0 else None,
                retention=retention,
            )
        )


def read_channel(settings: Settings, now: datetime, http: httpx.Client) -> ChannelRead:
    """Raise ``AuthMissing`` or ``YouTubeReadError`` only when the channel itself is unreadable."""
    token = load_credentials(settings.secrets_dir).token
    found = _get(http, f"{DATA_API}/channels", token, part="statistics,contentDetails", mine="true")
    items = found.get("items") or []
    if not items:
        raise YouTubeReadError("La cuenta autorizada no tiene canal")
    channel = items[0]
    stats = channel["statistics"]
    tz = ZoneInfo(settings.timezone)
    last_day = now.astimezone(tz).date() - timedelta(days=1)
    posts, recent = _public_videos(
        http,
        token,
        channel["contentDetails"]["relatedPlaylists"]["uploads"],
        last_day - timedelta(days=89),
        tz,
        settings.metrics_posts_limit,
    )
    read = ChannelRead(
        followers=None
        if stats.get("hiddenSubscriberCount")
        else _int(stats.get("subscriberCount")),
        media_count=_int(stats.get("videoCount")),
        posts=posts,
        uploads_90d=recent,
        last_day=last_day,
    )
    if not (settings.secrets_dir / METRICS_TOKEN_FILE).exists():
        read.detail = NO_ANALYTICS
        return read
    try:
        analytics = load_credentials(settings.secrets_dir, METRICS_TOKEN_FILE, METRICS_SCOPES).token
        channel_id = str(channel["id"])
        _read_analytics(http, analytics, channel_id, read)
        _read_shorts(http, analytics, channel_id, read)
    except AuthMissing:
        read.detail, read.failed = "Vuelve a autorizar YouTube Analytics", True
    except YouTubeReadError as exc:
        read.detail, read.failed = str(exc), True
    return read
