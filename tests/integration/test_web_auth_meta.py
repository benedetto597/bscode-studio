"""Meta connect flow through the panel: start redirect, callback, status page."""

from __future__ import annotations

import logging
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from pydantic import SecretStr

from bscode_studio.jobs.queue import JobQueue
from bscode_studio.logging_setup import setup_logging
from bscode_studio.publish.meta_auth import MetaToken, load_meta_token, save_meta_token
from bscode_studio.web import app as web_app

BASE = "http://127.0.0.1"
GRAPH = "https://graph.facebook.com/v23.0"
REDIRECT = "https://benedetto.tail40eac4.ts.net/auth/meta/callback"
SECRET = "fake-secret"
CODE = "fake-code-123"


@pytest.fixture
def make_client(make_svc):
    def _make(configured: bool = True):
        svc = make_svc({"a": ["sql"]})
        if configured:
            svc.settings.meta_app_id = "111"
            svc.settings.meta_app_secret = SecretStr(SECRET)
            svc.settings.meta_redirect_uri = REDIRECT
        queue = JobQueue(svc.session_factory)  # never started
        io_queue = JobQueue(svc.session_factory)
        app = web_app.create_app(svc, queue, io_queue=io_queue)
        return svc, TestClient(app, base_url=BASE, follow_redirects=False)

    return _make


@pytest.fixture(autouse=True)
def _quiet_http_loggers():
    """Mirror setup_logging: httpx/httpcore stay at WARNING (their INFO lines carry URLs)."""
    names = ("httpx", "httpcore")
    old = {n: logging.getLogger(n).level for n in names}
    for n in names:
        logging.getLogger(n).setLevel(logging.WARNING)
    yield
    for n, lvl in old.items():
        logging.getLogger(n).setLevel(lvl)


def _app_log(caplog) -> str:
    """Log text minus the test client's own echo (httpx logs the callback URL it sends)."""
    return "\n".join(r.getMessage() for r in caplog.records if r.name != "httpx2")


def _issue_state(client) -> str:
    return client.app.state.meta_states.issue()


def _mock_graph():
    oauth = respx.get(f"{GRAPH}/oauth/access_token")
    oauth.side_effect = [
        httpx.Response(200, json={"access_token": "short-tok"}),
        httpx.Response(200, json={"access_token": "long-tok", "expires_in": 5184000}),
    ]
    respx.get(f"{GRAPH}/me/accounts").mock(
        return_value=httpx.Response(
            200, json={"data": [{"id": "42", "name": "BSCode", "access_token": "page-tok"}]}
        )
    )
    respx.get(f"{GRAPH}/42").mock(
        return_value=httpx.Response(
            200, json={"instagram_business_account": {"id": "17841", "username": "bscode.dev"}}
        )
    )


def test_start_redirects_to_facebook_with_state(make_client):
    _svc, client = make_client()
    r = client.get("/auth/meta/start")
    assert r.status_code == 302
    loc = urlsplit(r.headers["location"])
    assert loc.netloc == "www.facebook.com"
    q = parse_qs(loc.query)
    assert q["redirect_uri"] == [REDIRECT]
    assert client.app.state.meta_states.consume(q["state"][0]) is True


def test_start_without_config_is_400_spanish(make_client):
    _svc, client = make_client(configured=False)
    r = client.get("/auth/meta/start")
    assert r.status_code == 400
    assert "META_APP_ID" in r.text


def test_start_without_secret_is_400(make_client):
    svc, client = make_client()
    svc.settings.meta_app_secret = None
    r = client.get("/auth/meta/start")
    assert r.status_code == 400 and "META_APP_SECRET" in r.text


def test_callback_error_consumes_state(make_client):
    _svc, client = make_client()
    state = _issue_state(client)
    r = client.get("/auth/meta/callback", params={"error": "access_denied", "state": state})
    assert r.status_code == 400
    assert client.app.state.meta_states.consume(state) is False


def test_callback_unknown_state_is_400_and_writes_nothing(make_client):
    svc, client = make_client()
    r = client.get("/auth/meta/callback", params={"code": CODE, "state": "nope"})
    assert r.status_code == 400
    assert not (svc.settings.secrets_dir / "meta_token.json").exists()


def test_callback_access_denied_is_400_cancelled(make_client):
    svc, client = make_client()
    r = client.get("/auth/meta/callback", params={"error": "access_denied", "state": "x"})
    assert r.status_code == 400
    assert "Conexión con Meta cancelada" in r.text
    assert not (svc.settings.secrets_dir / "meta_token.json").exists()


@respx.mock
def test_callback_happy_path_saves_token_and_never_logs_secrets(make_client, caplog):
    caplog.set_level(logging.DEBUG)
    svc, client = make_client()
    _mock_graph()
    root = logging.getLogger()
    before = list(root.handlers)
    setup_logging(svc.settings)
    try:
        state = _issue_state(client)
        r = client.get("/auth/meta/callback", params={"code": CODE, "state": state})
        for h in root.handlers:
            h.flush()
        log_text = (svc.settings.logs_dir / "studio.log").read_text(encoding="utf-8")
    finally:
        for h in list(root.handlers):
            if h not in before:
                root.removeHandler(h)
                h.close()
    assert r.status_code == 302 and r.headers["location"] == "/status?meta=ok"
    token = load_meta_token(svc.settings.secrets_dir)
    assert token.page_token == "page-tok" and token.ig_username == "bscode.dev"
    for text in (log_text, _app_log(caplog)):
        for banned in (SECRET, CODE, "page-tok", "long-tok", "short-tok"):
            assert banned not in text
    assert "page-tok" not in r.text


@respx.mock
def test_callback_reused_state_is_400(make_client):
    _svc, client = make_client()
    _mock_graph()
    state = _issue_state(client)
    assert (
        client.get("/auth/meta/callback", params={"code": CODE, "state": state}).status_code == 302
    )
    r = client.get("/auth/meta/callback", params={"code": CODE, "state": state})
    assert r.status_code == 400


@respx.mock
def test_callback_exchange_failure_is_400_without_leak(make_client, caplog):
    caplog.set_level(logging.DEBUG)
    svc, client = make_client()
    respx.get(f"{GRAPH}/oauth/access_token").mock(side_effect=httpx.ConnectError(f"x {CODE}"))
    r = client.get("/auth/meta/callback", params={"code": CODE, "state": _issue_state(client)})
    assert r.status_code == 400
    assert CODE not in r.text and SECRET not in r.text
    assert CODE not in _app_log(caplog) and SECRET not in _app_log(caplog)
    assert not (svc.settings.secrets_dir / "meta_token.json").exists()


def test_status_page_not_connected(make_client):
    _svc, client = make_client()
    r = client.get("/status")
    assert "Meta: no conectado" in r.text
    assert 'href="/auth/meta/start"' in r.text and "Conectar Meta" in r.text


def test_status_page_connected_hides_token(make_client):
    svc, client = make_client()
    svc.settings.secrets_dir.mkdir(parents=True, exist_ok=True)
    save_meta_token(
        svc.settings.secrets_dir,
        MetaToken("42", "BSCode", "page-tok", "17841", "bscode.dev", None),
    )
    r = client.get("/status")
    assert "Meta: conectado (BSCode · @bscode.dev)" in r.text
    assert "page-tok" not in r.text


def test_status_page_revoked_shows_reconnect(make_client):
    from bscode_studio.publish.meta_auth import mark_meta_revoked

    svc, client = make_client()
    svc.settings.secrets_dir.mkdir(parents=True, exist_ok=True)
    save_meta_token(
        svc.settings.secrets_dir,
        MetaToken("42", "BSCode", "page-tok", "17841", "bscode.dev", None),
    )
    mark_meta_revoked(svc.settings.secrets_dir)
    r = client.get("/status")
    assert "Meta: desconectado — reconecta" in r.text
    assert "Meta: conectado" not in r.text and "page-tok" not in r.text


@respx.mock
def test_callback_rebuilds_meta_publishers_in_place(make_client):
    from bscode_studio.domain.enums import Platform

    svc, client = make_client()
    built: list[Platform] = []

    def factory(platform):
        built.append(platform)
        return f"api-{platform.value}"

    svc.publisher_factory = factory
    _mock_graph()
    r = client.get("/auth/meta/callback", params={"code": CODE, "state": _issue_state(client)})
    assert r.status_code == 302
    assert built == [Platform.instagram, Platform.facebook]
    assert svc.publishers[Platform.instagram] == "api-instagram"
    assert svc.publishers[Platform.tiktok] != "api-tiktok"


def test_tiktok_callback_rebuilds_tiktok_publisher(make_client, monkeypatch):
    from bscode_studio.domain.enums import Platform
    from bscode_studio.web.routes import auth_tiktok

    svc, client = make_client()
    monkeypatch.setattr(auth_tiktok, "exchange_code", lambda s, code, verifier: "token")
    monkeypatch.setattr(auth_tiktok, "save_tiktok_token", lambda d, t: None)
    svc.publisher_factory = lambda p: f"api-{p.value}"
    state, _challenge = client.app.state.tiktok_states.issue()
    r = client.get("/auth/tiktok/callback", params={"code": CODE, "state": state})
    assert r.status_code == 302 and r.headers["location"] == "/status?tiktok=ok"
    assert svc.publishers[Platform.tiktok] == "api-tiktok"
    assert svc.publishers[Platform.instagram] != "api-instagram"
