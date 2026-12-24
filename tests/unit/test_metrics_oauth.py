from __future__ import annotations

from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import respx
from pydantic import SecretStr

from bscode_studio.config import Settings
from bscode_studio.metrics.accounts import Account, AccountToken
from bscode_studio.metrics.oauth import (
    FB_SCOPES,
    IG_SCOPES,
    KeyStateStore,
    facebook_auth_url,
    facebook_exchange_code,
    instagram_auth_url,
    instagram_exchange_code,
    instagram_refresh,
)
from bscode_studio.publish.youtube_auth import AuthMissing

NOW = datetime(2026, 12, 23, 8, 0, tzinfo=UTC)
IG_REDIRECT = "https://host.example.ts.net/auth/metrics/instagram/callback"
FB_REDIRECT = "https://host.example.ts.net/auth/metrics/facebook/callback"
TOKEN_URL = "https://api.instagram.com/oauth/access_token"
LONG_URL = "https://graph.instagram.com/access_token"
ME_URL = "https://graph.instagram.com/v23.0/me"
FB = "https://graph.facebook.com/v23.0"


def _settings(**kw) -> Settings:
    values = dict(
        ig_app_id="ig-111",
        ig_app_secret=SecretStr("ig-secret"),
        ig_redirect_uri=IG_REDIRECT,
        meta_app_id="111",
        meta_app_secret=SecretStr("fb-secret"),
        meta_metrics_redirect_uri=FB_REDIRECT,
    )
    values.update(kw)
    return Settings(_env_file=None, **values)


def test_scopes_are_read_oriented():
    assert IG_SCOPES == "instagram_business_basic,instagram_business_manage_insights"
    assert FB_SCOPES.split(",") == [
        "pages_show_list",
        "pages_read_engagement",
        "read_insights",
        "instagram_basic",
        "instagram_manage_insights",
        "business_management",
    ]


def test_instagram_auth_url():
    parts = urlsplit(instagram_auth_url(_settings(), "st4te"))
    assert (parts.netloc, parts.path) == ("www.instagram.com", "/oauth/authorize")
    q = parse_qs(parts.query)
    assert q["client_id"] == ["ig-111"]
    assert q["redirect_uri"] == [IG_REDIRECT]
    assert q["response_type"] == ["code"]
    assert q["scope"] == [IG_SCOPES]
    assert q["state"] == ["st4te"]
    assert q["force_reauth"] == ["true"]
    assert "ig-secret" not in parts.query


def _mock_instagram_exchange(body: dict):
    token = respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json=body))
    long = respx.get(LONG_URL).mock(
        return_value=httpx.Response(200, json={"access_token": "long-tok", "expires_in": 5184000})
    )
    me = respx.get(ME_URL).mock(
        return_value=httpx.Response(200, json={"user_id": 17841, "username": "bscode.dev"})
    )
    return token, long, me


@pytest.mark.parametrize(
    "body",
    [
        {"data": [{"access_token": "short-tok", "user_id": "9", "permissions": "x"}]},
        {"access_token": "short-tok", "user_id": 9},
    ],
)
@respx.mock
def test_instagram_exchange_returns_the_long_lived_token(body):
    token, long, me = _mock_instagram_exchange(body)
    result = instagram_exchange_code(_settings(), "c0de#_", now=NOW)
    form = parse_qs(token.calls.last.request.content.decode())
    assert form == {
        "client_id": ["ig-111"],
        "client_secret": ["ig-secret"],
        "grant_type": ["authorization_code"],
        "redirect_uri": [IG_REDIRECT],
        "code": ["c0de"],
    }
    sent = long.calls.last.request.url.params
    assert sent["grant_type"] == "ig_exchange_token" and sent["access_token"] == "short-tok"
    assert me.calls.last.request.url.params["access_token"] == "long-tok"
    assert result.network == "instagram"
    assert (result.account_id, result.username) == ("17841", "bscode.dev")
    assert result.access_token == "long-tok"
    assert result.refreshed_at == NOW
    assert result.expires_at == NOW + timedelta(seconds=5184000)


@respx.mock
def test_instagram_exchange_rejected_hides_secrets():
    respx.post(TOKEN_URL).mock(
        return_value=httpx.Response(400, json={"error_message": "bad ig-secret c0de"})
    )
    with pytest.raises(AuthMissing) as exc:
        instagram_exchange_code(_settings(), "c0de", now=NOW)
    assert "ig-secret" not in str(exc.value) and "c0de" not in str(exc.value)


@respx.mock
def test_instagram_exchange_network_error_hides_the_url():
    respx.post(TOKEN_URL).mock(side_effect=httpx.ConnectError("ig-secret in url"))
    with pytest.raises(AuthMissing) as exc:
        instagram_exchange_code(_settings(), "c0de", now=NOW)
    assert "ig-secret" not in str(exc.value)


def test_instagram_missing_configuration_names_the_variables():
    with pytest.raises(AuthMissing, match="IG_APP_SECRET"):
        instagram_exchange_code(_settings(ig_app_secret=None), "c0de")


@respx.mock
def test_instagram_refresh():
    route = respx.get("https://graph.instagram.com/refresh_access_token").mock(
        return_value=httpx.Response(200, json={"access_token": "new-tok", "expires_in": 100})
    )
    old = AccountToken("instagram", "1", "bscode.dev", "old-tok")
    new = instagram_refresh(old, now=NOW)
    assert route.calls.last.request.url.params["grant_type"] == "ig_refresh_token"
    assert new.access_token == "new-tok"
    assert new.refreshed_at == NOW and new.expires_at == NOW + timedelta(seconds=100)
    assert (new.account_id, new.username) == (old.account_id, old.username)


def test_facebook_auth_url():
    parts = urlsplit(facebook_auth_url(_settings(), "st4te"))
    assert parts.netloc == "www.facebook.com" and parts.path == "/v23.0/dialog/oauth"
    q = parse_qs(parts.query)
    assert q["scope"] == [FB_SCOPES]
    assert q["redirect_uri"] == [FB_REDIRECT]
    assert q["client_id"] == ["111"] and q["state"] == ["st4te"]


def _mock_facebook_exchange(*pages: dict):
    oauth = respx.get(f"{FB}/oauth/access_token")
    oauth.side_effect = [
        httpx.Response(200, json={"access_token": "short-tok"}),
        httpx.Response(200, json={"access_token": "long-tok", "expires_in": 5184000}),
    ]
    data = pages or (
        {
            "id": "9",
            "name": "Otra",
            "access_token": "other-tok",
            "instagram_business_account": {"id": "179", "username": "otra.ig"},
        },
        {"id": "42", "name": "BSCode", "access_token": "page-tok"},
    )
    respx.get(f"{FB}/me/accounts").mock(return_value=httpx.Response(200, json={"data": list(data)}))
    return oauth


@pytest.mark.parametrize(
    ("expected", "page_id", "token"),
    [(None, "42", "page-tok"), ("Otra", "9", "other-tok"), ("9", "9", "other-tok")],
)
@respx.mock
def test_facebook_exchange_picks_the_page(expected, page_id, token):
    oauth = _mock_facebook_exchange()
    account = Account("p", "facebook", expected)
    result = facebook_exchange_code(_settings(), "c0de", [account], now=NOW)["p"]
    assert oauth.calls[0].request.url.params["redirect_uri"] == FB_REDIRECT
    assert result.network == "facebook"
    assert (result.account_id, result.access_token) == (page_id, token)
    assert result.expires_at is None


@respx.mock
def test_one_facebook_login_covers_pages_and_their_instagram():
    _mock_facebook_exchange()
    found = facebook_exchange_code(
        _settings(),
        "c0de",
        [
            Account("otra", "instagram", "Otra", via_page=True),
            Account("otra_fb", "facebook", "Otra"),
            Account("bscode_fb", "facebook"),
        ],
        now=NOW,
    )
    assert list(found) == ["otra", "otra_fb", "bscode_fb"]
    ig = found["otra"]
    assert (ig.network, ig.account_id, ig.username) == ("instagram", "179", "otra.ig")
    assert (ig.access_token, ig.via_page, ig.expires_at) == ("other-tok", True, None)
    assert found["otra_fb"].via_page is False


@respx.mock
def test_what_was_not_authorized_is_left_out():
    _mock_facebook_exchange()
    found = facebook_exchange_code(
        _settings(),
        "c0de",
        [
            Account("nadie", "facebook", "Nadie"),
            Account("sin_ig", "instagram", "BSCode", via_page=True),  # page without Instagram
            Account("bscode_fb", "facebook"),
        ],
    )
    assert list(found) == ["bscode_fb"]


@respx.mock
def test_a_page_without_token_is_left_out():
    _mock_facebook_exchange({"id": "42", "name": "BSCode"})
    assert facebook_exchange_code(_settings(), "c0de", [Account("p", "facebook")]) == {}


def test_facebook_missing_redirect_is_named():
    with pytest.raises(AuthMissing, match="META_METRICS_REDIRECT_URI"):
        facebook_exchange_code(_settings(meta_metrics_redirect_uri=None), "c0de", [])


def test_state_is_bound_to_the_key_and_single_use():
    store = KeyStateStore()
    state = store.issue("marca_uno")
    assert store.consume(state) == "marca_uno"
    assert store.consume(state) is None
    assert store.consume("nope") is None


def test_state_expires():
    now = [0.0]
    store = KeyStateStore(ttl=10, clock=lambda: now[0])
    state = store.issue("bscode")
    now[0] = 11
    assert store.consume(state) is None
