"""Fake Instagram and Facebook APIs for the metrics tests. No request leaves the machine."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import respx

from bscode_studio.metrics.accounts import AccountToken, save_token

# 02:00 on 2026-12-23 in Tegucigalpa (UTC-6), 00:00 in Los Angeles (UTC-8).
NOW = datetime(2026, 12, 23, 8, 0, tzinfo=UTC)
LOCAL = ZoneInfo("America/Tegucigalpa")
D1, D2, D3 = date(2026, 12, 22), date(2026, 12, 21), date(2026, 12, 20)


def graph_error(code: int, status: int = 400, message: str = "boom") -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": code, "message": message}})


def ig_token(secrets_dir, key: str, token: str, account_id: str, **kw) -> AccountToken:
    values = {
        "network": "instagram",
        "account_id": account_id,
        "username": key,
        "access_token": token,
        "expires_at": NOW + timedelta(days=50),
        "refreshed_at": NOW - timedelta(days=1),
    }
    values.update(kw)
    tok = AccountToken(**values)
    save_token(secrets_dir, key, tok)
    return tok


def fb_token(secrets_dir, key: str = "bscode_fb", token: str = "tok-page") -> AccountToken:
    tok = AccountToken(network="facebook", account_id="42", username="BSCode", access_token=token)
    save_token(secrets_dir, key, tok)
    return tok


class FakeInstagram:
    """One Instagram account behind one token."""

    def __init__(self, token: str = "tok-ig", user_id: str = "1784001") -> None:
        self.token = token
        self.user_id = user_id
        self.profile: dict = {
            "user_id": user_id,
            "username": "bscode.dev",
            "followers_count": 42,
            "media_count": 2,
        }
        self.day_values: dict[str, int] = {"reach": 10, "views": 25, "total_interactions": 3}
        self.media: list[dict] = [
            {
                "id": "m1",
                "caption": "Primer   reel\nsobre SQL " + "x" * 200,
                "media_type": "VIDEO",
                "media_product_type": "REELS",
                "permalink": "https://www.instagram.com/reel/abc/",
                "timestamp": "2026-12-20T15:00:00+0000",
                "like_count": 4,
                "comments_count": 1,
            },
            {
                "id": "m2",
                "media_type": "IMAGE",
                "media_product_type": "FEED",
                "permalink": "https://www.instagram.com/p/def/",
                "timestamp": "2026-12-19T15:00:00+0000",
                "like_count": 2,
                "comments_count": 0,
            },
        ]
        self.post_values: dict[str, dict[str, int]] = {
            "m1": {"reach": 100, "views": 150, "likes": 5, "comments": 2, "saved": 1, "shares": 3},
            "m2": {"reach": 20, "views": 30, "likes": 2, "comments": 0, "saved": 0},
        }
        # (kind, params) -> response to return instead of the normal one
        self.reject = lambda kind, params: None
        self.calls: list[tuple[str, dict]] = []

    def kinds(self) -> list[str]:
        return [k for k, _ in self.calls]

    def handle(self, request: httpx.Request) -> httpx.Response:
        path, params = request.url.path, dict(request.url.params)
        if path == "/refresh_access_token":
            kind = "refresh"
        elif path.endswith("/me") or path == f"/v23.0/{self.user_id}":
            kind = "me"
        elif path == f"/v23.0/{self.user_id}/insights":
            kind = "account_insights"
        elif path == f"/v23.0/{self.user_id}/media":
            kind = "media"
        elif path.endswith("/insights"):
            kind = "post_insights"
            params["media_id"] = path.split("/")[-2]
        else:
            return graph_error(803, 404, f"unknown path {path}")
        self.calls.append((kind, params))
        rejected = self.reject(kind, params)
        if rejected is not None:
            return rejected
        if kind == "me":
            return httpx.Response(200, json=self.profile)
        if kind == "account_insights":
            data = [
                {"name": m, "period": "day", "total_value": {"value": self.day_values[m]}}
                for m in params["metric"].split(",")
                if m in self.day_values
            ]
            return httpx.Response(200, json={"data": data})
        if kind == "media":
            return httpx.Response(200, json={"data": self.media})
        if kind == "post_insights":
            values = self.post_values.get(params["media_id"], {})
            data = [
                {"name": m, "period": "lifetime", "values": [{"value": values[m]}]}
                for m in params["metric"].split(",")
                if m in values
            ]
            return httpx.Response(200, json={"data": data})
        return httpx.Response(200, json={"access_token": "tok-new", "expires_in": 5184000})


def mock_instagram(router: respx.Router, *fakes: FakeInstagram) -> None:
    by_token = {f.token: f for f in fakes}

    def dispatch(request: httpx.Request) -> httpx.Response:
        token = request.url.params.get("access_token")
        fake = by_token.get(token)
        if fake is None and token == "tok-new":
            fake = fakes[0]
        return fake.handle(request) if fake else graph_error(190, 401, "bad token")

    router.route(host="graph.instagram.com").mock(side_effect=dispatch)


def mock_instagram_by_page(router: respx.Router, fake: FakeInstagram) -> None:
    """The same account, read from graph.facebook.com with the token of its page."""

    def dispatch(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == f"Bearer {fake.token}"
        assert "access_token" not in request.url.params
        assert not request.url.path.endswith("/me")  # with a page token, "me" is the page
        return fake.handle(request)

    router.route(host="graph.facebook.com").mock(side_effect=dispatch)


def _end(day: date) -> str:
    """Facebook marks the value of a Pacific day with the midnight that closes it."""
    return f"{(day + timedelta(days=1)).isoformat()}T08:00:00+0000"


class FakeFacebook:
    def __init__(self, token: str = "tok-page", page_id: str = "42") -> None:
        self.token = token
        self.page_id = page_id
        self.followers = 120
        self.day_values: dict[str, dict[date, int]] = {
            "page_total_media_view_unique": {D1: 11, D2: 7, date(2026, 12, 1): 999},
            "page_media_view": {D1: 30, D2: 12},
            "page_post_engagements": {D1: 4},
        }
        self.posts: list[dict] = [
            {
                "id": "42_1",
                "message": "Foto del taller",
                "permalink_url": "https://www.facebook.com/42/posts/1",
                "created_time": "2026-12-18T12:00:00+0000",
                "attachments": {"data": [{"media_type": "photo"}]},
                "shares": {"count": 2},
                "comments": {"data": [], "summary": {"total_count": 3}},
                "reactions": {"data": [], "summary": {"total_count": 9}},
            }
        ]
        self.reels: list[dict] = [
            {
                "id": "555",
                "description": "Reel de Python",
                "permalink_url": "/reel/555/",
                "created_time": "2026-12-19T12:00:00+0000",
                "updated_time": "2026-12-22T12:00:00+0000",
            }
        ]
        self.post_values = {"post_total_media_view_unique": 50, "post_media_view": 80}
        self.reel_values: dict = {
            "blue_reels_play_count": 300,
            "post_impressions_unique": 200,
            "post_video_likes_by_reaction_type": {"REACTION_LIKE": 6, "REACTION_LOVE": 1},
            "post_video_social_actions": {"COMMENT": 2, "SHARE": 5},
        }
        self.reject = lambda kind, params: None
        self.calls: list[tuple[str, dict]] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        path, params = request.url.path, dict(request.url.params)
        assert request.headers["authorization"] == f"Bearer {self.token}"
        assert "access_token" not in params
        if path == f"/v23.0/{self.page_id}":
            kind = "page"
        elif path == f"/v23.0/{self.page_id}/insights":
            kind = "page_insights"
        elif path == f"/v23.0/{self.page_id}/published_posts":
            kind = "posts"
        elif path == f"/v23.0/{self.page_id}/video_reels":
            kind = "reels"
        elif path.endswith("/video_insights"):
            kind = "reel_insights"
        elif path.endswith("/insights"):
            kind = "post_insights"
        else:
            return graph_error(803, 404, f"unknown path {path}")
        self.calls.append((kind, params))
        rejected = self.reject(kind, params)
        if rejected is not None:
            return rejected
        if kind == "page":
            return httpx.Response(200, json={"id": self.page_id, "followers_count": self.followers})
        if kind == "page_insights":
            data = []
            for metric in params["metric"].split(","):
                values = self.day_values.get(metric)
                if values:
                    data.append(
                        {
                            "name": metric,
                            "period": "day",
                            "values": [
                                {"value": v, "end_time": _end(d)} for d, v in values.items()
                            ],
                        }
                    )
            return httpx.Response(200, json={"data": data})
        if kind == "posts":
            return httpx.Response(200, json={"data": self.posts})
        if kind == "reels":
            return httpx.Response(200, json={"data": self.reels})
        source = self.reel_values if kind == "reel_insights" else self.post_values
        data = [
            {"name": m, "period": "lifetime", "values": [{"value": source[m]}]}
            for m in params["metric"].split(",")
            if m in source
        ]
        return httpx.Response(200, json={"data": data})


def mock_facebook(router: respx.Router, fake: FakeFacebook) -> None:
    router.route(host="graph.facebook.com").mock(side_effect=fake.handle)


def read_token_file(secrets_dir, key: str) -> dict:
    return json.loads((secrets_dir / f"metrics_{key}.json").read_text(encoding="utf-8"))


# --- YouTube ---------------------------------------------------------------------------------

YT_DATA = "https://www.googleapis.com/youtube/v3"
YT_ANALYTICS = "https://youtubeanalytics.googleapis.com/v2/reports"


def google_error(status: int, reason: str) -> httpx.Response:
    body = {"error": {"code": status, "message": "secret detail", "errors": [{"reason": reason}]}}
    return httpx.Response(status, json=body)


def yt_token(secrets_dir, name: str = "youtube_token.json", token: str = "tok-yt") -> None:
    """A Google token that stays valid, so no test refreshes it."""
    secrets_dir.mkdir(parents=True, exist_ok=True)
    data = {
        "token": token,
        "refresh_token": "r",
        "token_uri": "https://oauth2.googleapis.com/token",
        "client_id": "c",
        "client_secret": "s",
        "expiry": "2099-01-01T00:00:00Z",
    }
    (secrets_dir / name).write_text(json.dumps(data), encoding="utf-8")


def yt_video(vid: str, title: str, published: str, duration: str, views: int, **kw) -> dict:
    return {
        "id": vid,
        "snippet": {"title": title, "publishedAt": published},
        "status": {
            "privacyStatus": kw.get("privacy", "public"),
            "uploadStatus": kw.get("upload", "processed"),
        },
        "contentDetails": {"duration": duration},
        "statistics": {
            "viewCount": str(views),
            "likeCount": str(kw.get("likes", 0)),
            "commentCount": str(kw.get("comments", 0)),
        },
    }


class FakeYouTube:
    """The channel behind the publishing token, and its Analytics behind the metrics token."""

    def __init__(self) -> None:
        self.statistics: dict = {
            "subscriberCount": "43",
            "videoCount": "4",
            "hiddenSubscriberCount": False,
        }
        self.videos: list[dict] = [
            yt_video(
                "v1",
                "Bubble sort #Shorts",
                "2026-12-10T17:45:00Z",
                "PT58S",
                200,
                likes=5,
                comments=2,
            ),
            yt_video("v2", "Programado", "2026-12-09T17:45:00Z", "PT50S", 0, privacy="private"),
            yt_video("v3", "Bogosort #Shorts #python", "2026-11-30T07:10:00Z", "PT1M", 103),
            yt_video("v4", "Clase de listas", "2021-05-01T12:00:00Z", "PT14M3S", 900),
        ]
        self.days: list[list] = [["2026-12-20", 30, 2, 1, 1], ["2026-12-21", 12, 0, 0, 0]]
        self.engaged: list[list] = [["shorts", 1200], ["videoOnDemand", 40]]
        self.minutes: list[list] = [["SHORTS", 500], ["YT_SEARCH", 90], ["EXT_URL", 30]]
        # video, source, views, views that stayed, average percentage watched
        self.sources: list[list] = [
            ["v1", "SHORTS", 65, 21, 56.63],
            ["v1", "YT_SEARCH", 12, 2, 179.73],
            ["v1", "YT_CHANNEL", 6, 2, 85.26],
            ["v3", "SHORTS", 94, 9, 32.24],
        ]
        self.curves: dict[str, list[list]] = {
            "v1": [[0.25, 1.2], [0.5, 0.8], [0.75, 0.5], [1.0, 0.3]],
            "v3": [[0.5, 1.0], [1.0, 0.4]],
        }
        self.reject = lambda kind, params: None
        self.calls: list[tuple[str, dict]] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        analytics = str(request.url).startswith(YT_ANALYTICS)
        kind = params["metrics"] if analytics else request.url.path.rsplit("/", 1)[-1]
        self.calls.append((kind, params))
        wanted = "Bearer tok-metrics" if analytics else "Bearer tok-yt"
        if request.headers.get("authorization") != wanted:
            return google_error(401, "authError")
        rejected = self.reject(kind, params)
        if rejected is not None:
            return rejected
        if kind == "channels":
            details = {"relatedPlaylists": {"uploads": "UU1"}}
            item = {"id": "UC1", "statistics": self.statistics, "contentDetails": details}
            return httpx.Response(200, json={"items": [item]})
        if kind == "playlistItems":
            start = int(params.get("pageToken", 0))
            size = int(params["maxResults"])
            page = self.videos[start : start + size]
            data: dict = {"items": [{"contentDetails": {"videoId": v["id"]}} for v in page]}
            if start + size < len(self.videos):
                data["nextPageToken"] = str(start + size)
            return httpx.Response(200, json=data)
        if kind == "videos":
            ids = params["id"].split(",")
            return httpx.Response(200, json={"items": [v for v in self.videos if v["id"] in ids]})
        if kind == "views,engagedViews,averageViewPercentage":
            asked = params["filters"].removeprefix("video==").split(",")
            return httpx.Response(200, json={"rows": [r for r in self.sources if r[0] in asked]})
        if kind == "audienceWatchRatio":
            curve = self.curves.get(params["filters"].removeprefix("video=="), [])
            return httpx.Response(200, json={"rows": curve})
        rows = {"engagedViews": self.engaged, "estimatedMinutesWatched": self.minutes}
        return httpx.Response(200, json={"rows": rows.get(kind, self.days)})


def mock_youtube(router: respx.Router, fake: FakeYouTube) -> None:
    router.get(url__startswith=YT_DATA).mock(side_effect=fake.handle)
    router.get(url__startswith=YT_ANALYTICS).mock(side_effect=fake.handle)
