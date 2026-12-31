"""Authorizing the art accounts from the panel, without touching metrics or the main channel."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from pydantic import SecretStr

from bscode_studio.art.accounts import load_art_token, save_art_token
from bscode_studio.jobs.queue import JobQueue
from bscode_studio.metrics.accounts import AccountToken, load_token, save_token
from bscode_studio.publish.meta_auth import MetaToken, load_meta_token, save_meta_token
from bscode_studio.web import app as web_app

NOW = datetime(2026, 12, 31, 18, 0, tzinfo=UTC)
CALLBACK = "/auth/metrics/facebook/callback"
REDIRECT = f"https://host.example.ts.net{CALLBACK}"


def _page(number: str, name: str) -> dict:
    return {
        "id": number,
        "name": name,
        "access_token": f"page-{number}-SECRET",
        "instagram_business_account": {"id": f"IG{number}", "username": f"cuenta.{number}"},
    }


UNO, IA = _page("100", "Página Uno"), _page("200", "Página IA")


@pytest.fixture
def panel(make_svc):
    svc = make_svc({"a": ["sql"]}, clock=lambda: NOW)
    s = svc.settings
    s.meta_app_id, s.meta_app_secret = "app", SecretStr("app-SECRET")
    s.meta_metrics_redirect_uri = REDIRECT
    s.metrics_accounts = {"marca_uno": "instagram_page:Página Uno"}
    s.art_accounts = {"marca_uno": "Página Uno", "marca_ia": "Página IA"}
    app = web_app.create_app(
        svc, JobQueue(svc.session_factory), io_queue=JobQueue(svc.session_factory)
    )
    return svc, TestClient(app, base_url="http://127.0.0.1", follow_redirects=False)


def _row(html: str, key: str) -> str:
    match = re.search(rf'<li[^>]*id="art-account-{key}".*?</li>', html, re.DOTALL)
    assert match, f"no row for {key}"
    return match.group(0)


def _state(client) -> str:
    location = client.get("/auth/art/start").headers["location"]
    return parse_qs(urlsplit(location).query)["state"][0]


def _login(*pages: dict) -> None:
    respx.get("https://graph.facebook.com/v23.0/oauth/access_token").mock(
        side_effect=[
            httpx.Response(200, json={"access_token": "short-SECRET"}),
            httpx.Response(200, json={"access_token": "long-SECRET", "expires_in": 5184000}),
        ]
    )
    respx.get("https://graph.facebook.com/v23.0/me/accounts").mock(
        return_value=httpx.Response(200, json={"data": list(pages)})
    )


def test_start_goes_to_meta_with_the_registered_return(panel):
    _, client = panel
    answer = client.get("/auth/art/start")
    assert answer.status_code == 302
    parts = urlsplit(answer.headers["location"])
    assert parts.netloc == "www.facebook.com"
    assert parse_qs(parts.query)["redirect_uri"] == [REDIRECT]


def test_without_accounts_or_configuration(panel):
    svc, client = panel
    svc.settings.meta_metrics_redirect_uri = None
    answer = client.get("/auth/art/start")
    assert answer.status_code == 400 and "META_METRICS_REDIRECT_URI" in answer.text
    svc.settings.art_accounts = {}
    assert client.get("/auth/art/start").status_code == 404
    assert 'id="art-accounts"' not in client.get("/status").text


@respx.mock
def test_one_login_saves_both_and_touches_nothing_else(panel):
    svc, client = panel
    folder = svc.settings.secrets_dir
    main = MetaToken("1", "BSCode", "main-SECRET", "IG1", "bscode", None, connected_at=NOW)
    save_meta_token(folder, main)
    metrics = AccountToken("instagram", "IG100", "cuenta.100", "metrics-SECRET", via_page=True)
    save_token(folder, "marca_uno", metrics)
    state = _state(client)
    _login(UNO, IA)
    answer = client.get(CALLBACK, params={"code": "c", "state": state})
    assert (answer.status_code, answer.headers["location"]) == (302, "/status?art=ok")
    assert load_art_token(folder, "marca_uno").page_token == "page-100-SECRET"
    assert load_art_token(folder, "marca_ia").ig_username == "cuenta.200"
    assert load_meta_token(folder) == main
    assert load_token(folder, "marca_uno") == metrics
    html = client.get("/status?art=ok").text
    assert "Permiso guardado." in html and "SECRET" not in html
    row = _row(html, "marca_uno")
    assert "Conectado" in row and "Página Uno" in row and "@cuenta.100" in row
    again = client.get(CALLBACK, params={"code": "c", "state": state})
    assert again.status_code == 400  # a state works once


@respx.mock
def test_a_page_left_out_is_named(panel):
    svc, client = panel
    state = _state(client)
    _login(UNO)
    answer = client.get(CALLBACK, params={"code": "c", "state": state})
    assert answer.headers["location"] == "/status?art=partial"
    html = client.get("/status?art=partial").text
    assert "Falta: marca_ia." in html
    assert "Conectado" in _row(html, "marca_uno") and "Sin conexión" in _row(html, "marca_ia")
    assert load_art_token(svc.settings.secrets_dir, "marca_ia") is None


@respx.mock
def test_no_page_at_all_saves_nothing(panel):
    svc, client = panel
    state = _state(client)
    _login()
    answer = client.get(CALLBACK, params={"code": "c", "state": state})
    assert answer.status_code == 400
    assert "deja marcadas todas las páginas" in answer.text
    assert load_art_token(svc.settings.secrets_dir, "marca_uno") is None


def test_cancel_and_foreign_returns_are_refused(panel):
    _, client = panel
    state = _state(client)
    refused = client.get(CALLBACK, params={"error": "access_denied", "state": state})
    assert refused.status_code == 400
    assert client.get(CALLBACK, params={"code": "c", "state": state}).status_code == 400
    other = _state(client)
    wrong = client.get("/auth/metrics/instagram/callback", params={"code": "c", "state": other})
    assert wrong.status_code == 400


def test_status_says_what_to_do(panel):
    svc, client = panel
    html = client.get("/status").text
    assert "Cuentas de arte" in html and 'href="/auth/art/start"' in html
    assert "Deja marcadas todas las páginas" in html
    assert "Permiso guardado" not in client.get("/status?art=<b>x</b>").text
    old = NOW - timedelta(days=88)
    lost = MetaToken("100", "Página Uno", "t-SECRET", "IG100", "cuenta.100", None, connected_at=old)
    save_art_token(svc.settings.secrets_dir, "marca_uno", lost)
    html = client.get("/status").text
    assert "Renovar antes del 2027-01-02" in _row(html, "marca_uno")
    assert "2027-01-02" in client.get("/").text  # Today warns too
