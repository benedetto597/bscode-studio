"""Authorizing each account from the panel, with a fake Meta."""

from __future__ import annotations

import logging
import re
from datetime import UTC, date, datetime
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from pydantic import SecretStr

from bscode_studio.db.models import SocialMetric
from bscode_studio.jobs.queue import JobQueue
from bscode_studio.metrics.accounts import AccountToken, load_token, mark_revoked, save_token
from bscode_studio.web import app as web_app

BASE = "http://127.0.0.1"
ORIGIN = {"origin": BASE}
IG_REDIRECT = "https://host.example.ts.net/auth/metrics/instagram/callback"
FB_REDIRECT = "https://host.example.ts.net/auth/metrics/facebook/callback"
KEYS = ("bscode", "marca_uno", "marca_ia", "personal", "bscode_fb")


@pytest.fixture
def make_client(make_svc):
    def _make(configured: bool = True):
        svc = make_svc({"a": ["sql"]})
        if configured:
            svc.settings.ig_app_id = "ig-111"
            svc.settings.ig_app_secret = SecretStr("ig-secret")
            svc.settings.ig_redirect_uri = IG_REDIRECT
            svc.settings.meta_app_id = "111"
            svc.settings.meta_app_secret = SecretStr("fb-secret")
            svc.settings.meta_metrics_redirect_uri = FB_REDIRECT
        app = web_app.create_app(
            svc, JobQueue(svc.session_factory), io_queue=JobQueue(svc.session_factory)
        )
        return svc, TestClient(app, base_url=BASE, follow_redirects=False)

    return _make


@pytest.fixture(autouse=True)
def _quiet_http_loggers():
    names = ("httpx", "httpcore")
    old = {n: logging.getLogger(n).level for n in names}
    for n in names:
        logging.getLogger(n).setLevel(logging.WARNING)
    yield
    for n, lvl in old.items():
        logging.getLogger(n).setLevel(lvl)


def _state(client, key: str) -> str:
    return client.app.state.metrics_states.issue(key)


def _save(svc, key: str, username: str = "bscode.dev", account_id: str = "17") -> None:
    save_token(
        svc.settings.secrets_dir,
        key,
        AccountToken("instagram", account_id, username, "tok-panel-secret"),
    )


def _row(html: str, key: str) -> str:
    match = re.search(rf'<li[^>]*id="metrics-{key}".*?</li>', html, re.DOTALL)
    assert match, f"no row for {key}"
    return match.group(0)


def _mock_instagram_login(username: str = "marca.uno", user_id: str = "555"):
    respx.post("https://api.instagram.com/oauth/access_token").mock(
        return_value=httpx.Response(200, json={"data": [{"access_token": "short-tok"}]})
    )
    respx.get("https://graph.instagram.com/access_token").mock(
        return_value=httpx.Response(200, json={"access_token": "long-tok", "expires_in": 5184000})
    )
    respx.get("https://graph.instagram.com/v23.0/me").mock(
        return_value=httpx.Response(200, json={"user_id": user_id, "username": username})
    )


def test_start_instagram_binds_the_state_to_the_account(make_client):
    _svc, client = make_client()
    r = client.get("/auth/metrics/marca_uno/start")
    assert r.status_code == 302
    loc = urlsplit(r.headers["location"])
    assert loc.netloc == "www.instagram.com"
    state = parse_qs(loc.query)["state"][0]
    assert client.app.state.metrics_states.consume(state) == "marca_uno"


def test_start_facebook_uses_the_facebook_dialog(make_client):
    _svc, client = make_client()
    r = client.get("/auth/metrics/bscode_fb/start")
    loc = urlsplit(r.headers["location"])
    assert loc.netloc == "www.facebook.com"
    assert parse_qs(loc.query)["redirect_uri"] == [FB_REDIRECT]


def test_start_unknown_account_is_404(make_client):
    _svc, client = make_client()
    assert client.get("/auth/metrics/nadie/start").status_code == 404


def test_start_without_configuration_names_the_variables(make_client):
    _svc, client = make_client(configured=False)
    r = client.get("/auth/metrics/bscode/start")
    assert r.status_code == 400 and "IG_APP_ID" in r.text
    r = client.get("/auth/metrics/bscode_fb/start")
    assert r.status_code == 400 and "META_METRICS_REDIRECT_URI" in r.text


@respx.mock
def test_instagram_callback_saves_under_the_key_and_logs_no_secret(make_client, caplog):
    svc, client = make_client()
    _mock_instagram_login()
    with caplog.at_level(logging.DEBUG, logger="bscode_studio"):
        r = client.get(
            "/auth/metrics/instagram/callback",
            params={"code": "c0de-xyz", "state": _state(client, "marca_uno")},
        )
    assert r.status_code == 302 and r.headers["location"] == "/status?metrics=marca_uno"
    token = load_token(svc.settings.secrets_dir, "marca_uno")
    assert token is not None and token.username == "marca.uno"
    ours = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("bscode_studio"))
    for secret in ("long-tok", "short-tok", "ig-secret", "c0de-xyz"):
        assert secret not in ours


def test_callback_with_unknown_state_writes_nothing(make_client):
    svc, client = make_client()
    r = client.get("/auth/metrics/instagram/callback", params={"code": "c", "state": "nope"})
    assert r.status_code == 400
    assert not list(svc.settings.secrets_dir.glob("metrics_*.json"))


def test_callback_cancelled(make_client):
    _svc, client = make_client()
    state = _state(client, "bscode")
    r = client.get(
        "/auth/metrics/instagram/callback", params={"error": "access_denied", "state": state}
    )
    assert r.status_code == 400 and "cancelada" in r.text
    assert client.app.state.metrics_states.consume(state) is None


def test_callback_rejects_a_state_of_the_other_network(make_client):
    svc, client = make_client()
    r = client.get(
        "/auth/metrics/instagram/callback",
        params={"code": "c", "state": _state(client, "bscode_fb")},
    )
    assert r.status_code == 400
    assert load_token(svc.settings.secrets_dir, "bscode_fb") is None


@respx.mock
def test_callback_refuses_an_account_already_connected_elsewhere(make_client):
    svc, client = make_client()
    _save(svc, "bscode", account_id="555")
    _mock_instagram_login()
    r = client.get(
        "/auth/metrics/instagram/callback",
        params={"code": "c", "state": _state(client, "marca_ia")},
    )
    assert r.status_code == 400 and "bscode" in r.text
    assert load_token(svc.settings.secrets_dir, "marca_ia") is None


def _mock_facebook_login(*pages: dict):
    oauth = respx.get("https://graph.facebook.com/v23.0/oauth/access_token")
    oauth.side_effect = [
        httpx.Response(200, json={"access_token": "short-tok"}),
        httpx.Response(200, json={"access_token": "long-tok", "expires_in": 5184000}),
    ]
    respx.get("https://graph.facebook.com/v23.0/me/accounts").mock(
        return_value=httpx.Response(200, json={"data": list(pages)})
    )


BSCODE_PAGE = {
    "id": "42",
    "name": "BSCode",
    "access_token": "page-tok",
    "instagram_business_account": {"id": "17", "username": "bscode.dev"},
}
ARTE_PAGE = {
    "id": "9",
    "name": "Mi Arte",
    "access_token": "arte-tok",
    "instagram_business_account": {"id": "18", "username": "marca.uno"},
}
BY_PAGE = {
    "bscode": "instagram_page",
    "bscode_fb": "facebook",
    "marca_uno": "instagram_page:Mi Arte",
    "suelta": "instagram",
}


@respx.mock
def test_one_facebook_login_connects_every_account_read_through_a_page(make_client):
    svc, client = make_client()
    svc.settings.metrics_accounts = BY_PAGE
    start = client.get("/auth/metrics/marca_uno/start")
    loc = urlsplit(start.headers["location"])
    assert loc.netloc == "www.facebook.com"
    _mock_facebook_login(BSCODE_PAGE, ARTE_PAGE)
    r = client.get(
        "/auth/metrics/facebook/callback",
        params={"code": "c", "state": parse_qs(loc.query)["state"][0]},
    )
    assert r.status_code == 302 and r.headers["location"] == "/status?metrics=marca_uno"
    secrets = svc.settings.secrets_dir
    assert load_token(secrets, "bscode").access_token == "page-tok"
    assert load_token(secrets, "marca_uno").username == "marca.uno"
    assert load_token(secrets, "bscode_fb").network == "facebook"
    assert load_token(secrets, "suelta") is None  # it has its own login


@respx.mock
def test_a_page_left_out_of_the_login_is_named_and_the_rest_connects(make_client):
    svc, client = make_client()
    svc.settings.metrics_accounts = BY_PAGE
    _mock_facebook_login(BSCODE_PAGE)
    r = client.get(
        "/auth/metrics/facebook/callback",
        params={"code": "c", "state": _state(client, "marca_uno")},
    )
    assert r.status_code == 400 and "Mi Arte" in r.text
    assert load_token(svc.settings.secrets_dir, "marca_uno") is None
    assert load_token(svc.settings.secrets_dir, "bscode") is not None


@respx.mock
def test_facebook_callback_saves_the_page(make_client):
    svc, client = make_client()
    _mock_facebook_login(BSCODE_PAGE)
    r = client.get(
        "/auth/metrics/facebook/callback",
        params={"code": "c", "state": _state(client, "bscode_fb")},
    )
    assert r.status_code == 302 and r.headers["location"] == "/status?metrics=bscode_fb"
    token = load_token(svc.settings.secrets_dir, "bscode_fb")
    assert token is not None and token.access_token == "page-tok"
    assert not (svc.settings.secrets_dir / "meta_token.json").exists()  # publishing untouched


def test_status_lists_every_account_with_its_state(make_client):
    svc, client = make_client()
    _save(svc, "bscode")
    _save(svc, "marca_uno", "marca.uno", "18")
    mark_revoked(svc.settings.secrets_dir, "marca_uno", datetime(2026, 11, 27, tzinfo=UTC))
    with svc.session_factory() as session:
        session.add(
            SocialMetric(
                account_key="bscode",
                network="instagram",
                metric_date=date(2026, 11, 26),
                followers=1,
                fetched_at=datetime(2026, 11, 27, 8, 0, tzinfo=UTC),
            )
        )
        session.commit()
    html = client.get("/status").text
    assert "Métricas" in html and "tok-panel-secret" not in html
    for key in KEYS:
        assert f'href="/auth/metrics/{key}/start"' in _row(html, key)
    connected = _row(html, "bscode")
    assert "Conectado" in connected and "bscode.dev" in connected and "2026-11-27" in connected
    assert 'action="/auth/metrics/bscode/disconnect"' in connected
    assert "Reconectar" in _row(html, "marca_uno")
    idle = _row(html, "personal")
    assert "Sin conexión" in idle and "disconnect" not in idle


def test_disconnect_removes_only_that_token(make_client):
    svc, client = make_client()
    _save(svc, "bscode")
    _save(svc, "marca_uno", "marca.uno", "18")
    r = client.post("/auth/metrics/bscode/disconnect", headers=ORIGIN)
    assert r.status_code == 303 and r.headers["location"] == "/status"
    assert load_token(svc.settings.secrets_dir, "bscode") is None
    assert load_token(svc.settings.secrets_dir, "marca_uno") is not None


def test_disconnect_is_refused_cross_site_and_for_unknown_keys(make_client):
    svc, client = make_client()
    _save(svc, "bscode")
    r = client.post("/auth/metrics/bscode/disconnect", headers={"origin": "https://evil.example"})
    assert r.status_code == 403
    assert load_token(svc.settings.secrets_dir, "bscode") is not None
    assert client.post("/auth/metrics/nadie/disconnect", headers=ORIGIN).status_code == 404
