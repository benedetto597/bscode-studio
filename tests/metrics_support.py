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
