from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from pydantic import SecretStr

from bscode_studio.config import Settings
from bscode_studio.jobs.queue import JobQueue
from bscode_studio.logging_setup import setup_logging
from bscode_studio.publish.base import PublishError
from bscode_studio.publish.tiktok_auth import (
    TOKEN_FILE,
    TOKEN_URL,
    PKCEStateStore,
    TikTokToken,
    auth_url,
    ensure_valid_tiktok_token,
    exchange_code,
    load_tiktok_token,
    mark_tiktok_revoked,
    pkce_challenge,
    refresh_tiktok_token,
    save_tiktok_token,
)
from bscode_studio.publish.token_store import load_json
from bscode_studio.publish.youtube_auth import AuthMissing
from bscode_studio.web import app as web_app

REDIRECT = "https://benedetto.tail40eac4.ts.net/auth/tiktok/callback"
CLIENT_KEY = "fake-tiktok-key"
SECRET = "fake-tiktok-secret-value"
CODE = "fake-tt-code-123"
VERIFIER = "fake-pkce-verifier-value-0123456789abcdefghijklmnopqrstuvwxyz"
ACCESS_TOK = "fake-access-token-1"
REFRESH_TOK = "fake-refresh-token-1"
NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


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


def _settings(tmp_path=None, **kw) -> Settings:
    extra = {"secrets_dir": tmp_path / "secrets"} if tmp_path is not None else {}
    return Settings(
        _env_file=None,
        tiktok_client_key=CLIENT_KEY,
        tiktok_client_secret=SecretStr(SECRET),
        tiktok_redirect_uri=REDIRECT,
        **extra,
        **kw,
    )


def _token_payload(**overrides) -> dict:
    return {
        "open_id": "fake-open-id-001",
        "scope": "user.info.basic,video.upload",
        "access_token": ACCESS_TOK,
        "expires_in": 86400,
        "refresh_token": REFRESH_TOK,
        "refresh_expires_in": 31536000,
        "token_type": "Bearer",
        **overrides,
    }


def _make_panel(make_svc, configured: bool = True):
    svc = make_svc({"a": ["sql"]})
    if configured:
        svc.settings.tiktok_client_key = CLIENT_KEY
        svc.settings.tiktok_client_secret = SecretStr(SECRET)
        svc.settings.tiktok_redirect_uri = REDIRECT
    queue = JobQueue(svc.session_factory)
    io_queue = JobQueue(svc.session_factory)
    app = web_app.create_app(svc, queue, io_queue=io_queue)
    return svc, TestClient(app, base_url="http://127.0.0.1", follow_redirects=False)


# --- authorize URL & PKCE ----------------------------------------------------


def test_pkce_challenge_rfc7636_s256():
    # RFC 7636 Appendix B test vector
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    assert pkce_challenge(verifier) == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"


def test_auth_url_has_pkce_s256_state_scopes_and_no_secret():
    challenge = pkce_challenge(VERIFIER)
    url = auth_url(_settings(), "st4te-xyz", challenge)
    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == (
        "https://www.tiktok.com/v2/auth/authorize/"
    )
    q = parse_qs(parts.query)
    assert q["client_key"] == [CLIENT_KEY]
    assert q["response_type"] == ["code"]
    assert q["scope"] == ["user.info.basic,video.upload"]
    assert q["redirect_uri"] == [REDIRECT]
    assert q["state"] == ["st4te-xyz"]
    assert q["code_challenge"] == [challenge]
    assert q["code_challenge_method"] == ["S256"]
    assert SECRET not in url
    assert VERIFIER not in url


def test_pkce_state_store_single_use_and_ttl():
    now = [1000.0]
    store = PKCEStateStore(clock=lambda: now[0])
    state, challenge = store.issue()
    assert len(state) >= 32
    verifier = store.consume(state)
    assert verifier is not None and pkce_challenge(verifier) == challenge
    assert store.consume(state) is None  # single use
    assert store.consume("unknown") is None

    s2, _ = store.issue()
    now[0] += 601
    assert store.consume(s2) is None  # expired after 10 min

    s3, _ = store.issue()
    now[0] += 599
    assert store.consume(s3) is not None


# --- code exchange & atomic storage ------------------------------------------


@respx.mock
def test_exchange_code_posts_form_and_returns_utc_token(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    route = respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json=_token_payload()))
    settings = _settings(tmp_path)
    token = exchange_code(settings, CODE, VERIFIER, now=NOW)
    assert route.called
    body = parse_qs(route.calls[0].request.content.decode("utf-8"))
    assert body["client_key"] == [CLIENT_KEY]
    assert body["client_secret"] == [SECRET]
    assert body["code"] == [CODE]
    assert body["grant_type"] == ["authorization_code"]
    assert body["redirect_uri"] == [REDIRECT]
    assert body["code_verifier"] == [VERIFIER]
    assert token.access_token == ACCESS_TOK
    assert token.refresh_token == REFRESH_TOK
    assert token.open_id == "fake-open-id-001"
    assert token.scope == "user.info.basic,video.upload"
    assert token.expires_at == NOW + timedelta(seconds=86400)
    assert token.refresh_expires_at == NOW + timedelta(seconds=31536000)

    save_tiktok_token(settings.secrets_dir, token)
    assert (settings.secrets_dir / TOKEN_FILE).is_file()
    assert load_tiktok_token(settings.secrets_dir) == token
    for secret in (SECRET, CODE, VERIFIER, ACCESS_TOK, REFRESH_TOK):
        assert secret not in caplog.text


@respx.mock
def test_exchange_code_errors_never_leak_secrets(caplog):
    caplog.set_level(logging.DEBUG)
    respx.post(TOKEN_URL).mock(
        return_value=httpx.Response(
            400, json={"error": "invalid_grant", "error_description": f"bad {CODE} {VERIFIER}"}
        )
    )
    with pytest.raises(AuthMissing) as exc:
        exchange_code(_settings(), CODE, VERIFIER)
    for banned in (SECRET, CODE, VERIFIER):
        assert banned not in str(exc.value)

    respx.post(TOKEN_URL).mock(side_effect=httpx.ConnectError(f"boom {SECRET} {CODE}"))
    with pytest.raises(AuthMissing) as exc:
        exchange_code(_settings(), CODE, VERIFIER)
    assert exc.value.__cause__ is None
    for banned in (SECRET, CODE, VERIFIER):
        assert banned not in str(exc.value)
        assert banned not in caplog.text


def test_save_load_corrupt_and_revoked_roundtrip(tmp_path):
    with pytest.raises(AuthMissing):
        load_tiktok_token(tmp_path)
    (tmp_path / TOKEN_FILE).write_text("{bad json", encoding="utf-8")
    with pytest.raises(AuthMissing):
        load_tiktok_token(tmp_path)
    (tmp_path / TOKEN_FILE).write_text('{"access_token": "a"}', encoding="utf-8")
    with pytest.raises(AuthMissing):
        load_tiktok_token(tmp_path)

    tok = TikTokToken(
        ACCESS_TOK,
        REFRESH_TOK,
        "fake-open-id-001",
        "user.info.basic,video.upload",
        NOW + timedelta(hours=2),
        NOW + timedelta(days=365),
    )
    save_tiktok_token(tmp_path, tok)
    assert load_tiktok_token(tmp_path) == tok

    mark_tiktok_revoked(tmp_path, NOW)
    revoked = load_tiktok_token(tmp_path)
    assert revoked.revoked_at == NOW
    assert revoked.access_token == ACCESS_TOK

    save_tiktok_token(tmp_path, tok)  # fresh connect clears revoked_at
    assert "revoked_at" not in load_json(tmp_path / TOKEN_FILE)
    assert load_tiktok_token(tmp_path).revoked_at is None


# --- refresh rotation & thread safety ----------------------------------------


@respx.mock
def test_refresh_rotates_refresh_token_and_persists_atomically(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    settings = _settings(tmp_path)
    soon = TikTokToken(
        ACCESS_TOK,
        REFRESH_TOK,
        "fake-open-id-001",
        "user.info.basic,video.upload",
        NOW + timedelta(minutes=9),  # <= 10 min left triggers refresh
        NOW + timedelta(days=300),
    )
    save_tiktok_token(settings.secrets_dir, soon)

    new_access = "fake-access-token-rotated"
    new_refresh = "fake-refresh-token-rotated"
    route = respx.post(TOKEN_URL).mock(
        return_value=httpx.Response(
            200,
            json=_token_payload(
                access_token=new_access,
                refresh_token=new_refresh,
                expires_in=86400,
                refresh_expires_in=31536000,
            ),
        )
    )
    refreshed = ensure_valid_tiktok_token(settings, now=NOW)
    assert route.call_count == 1
    body = parse_qs(route.calls[0].request.content.decode("utf-8"))
    assert body["grant_type"] == ["refresh_token"]
    assert body["refresh_token"] == [REFRESH_TOK]
    assert body["client_key"] == [CLIENT_KEY]
    assert body["client_secret"] == [SECRET]

    assert refreshed.access_token == new_access
    assert refreshed.refresh_token == new_refresh
    assert refreshed.expires_at == NOW + timedelta(seconds=86400)
    persisted = load_tiktok_token(settings.secrets_dir)
    assert persisted.access_token == new_access
    assert persisted.refresh_token == new_refresh
    for secret in (SECRET, ACCESS_TOK, REFRESH_TOK, new_access, new_refresh):
        assert secret not in caplog.text


@respx.mock
def test_ensure_valid_skips_refresh_when_more_than_10_min_left(tmp_path):
    settings = _settings(tmp_path)
    fresh = TikTokToken(
        ACCESS_TOK,
        REFRESH_TOK,
        "fake-open-id-001",
        "user.info.basic,video.upload",
        NOW + timedelta(minutes=11),
        NOW + timedelta(days=300),
    )
    save_tiktok_token(settings.secrets_dir, fresh)
    route = respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json=_token_payload()))
    got = ensure_valid_tiktok_token(settings, now=NOW)
    assert got == fresh
    assert route.call_count == 0


@respx.mock
def test_concurrent_refresh_is_thread_safe_and_only_refreshes_once(tmp_path):
    settings = _settings(tmp_path)
    expiring = TikTokToken(
        ACCESS_TOK,
        REFRESH_TOK,
        "fake-open-id-001",
        "user.info.basic,video.upload",
        NOW + timedelta(minutes=5),
        NOW + timedelta(days=300),
    )
    save_tiktok_token(settings.secrets_dir, expiring)
    route = respx.post(TOKEN_URL).mock(
        return_value=httpx.Response(
            200,
            json=_token_payload(
                access_token="fake-access-2",
                refresh_token="fake-refresh-2",
                expires_in=86400,
            ),
        )
    )
    results: list[TikTokToken] = []
    errors: list[Exception] = []

    def worker():
        try:
            results.append(ensure_valid_tiktok_token(settings, now=NOW))
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors
    assert route.call_count == 1
    assert all(r.access_token == "fake-access-2" for r in results)


@respx.mock
def test_refresh_network_error_is_retryable_publish_error(tmp_path):
    settings = _settings(tmp_path)
    tok = TikTokToken(
        ACCESS_TOK, REFRESH_TOK, "open1", "video.upload", NOW, NOW + timedelta(days=10)
    )
    respx.post(TOKEN_URL).mock(side_effect=httpx.ConnectError(f"leak {SECRET}"))
    with pytest.raises(PublishError) as exc:
        refresh_tiktok_token(settings, tok, now=NOW)
    assert exc.value.retryable is True
    assert SECRET not in str(exc.value)


# --- OAuth routes & status page ----------------------------------------------


def test_route_start_redirects_with_pkce_and_state(make_svc):
    _svc, client = _make_panel(make_svc)
    r = client.get("/auth/tiktok/start")
    assert r.status_code == 302
    loc = urlsplit(r.headers["location"])
    assert loc.netloc == "www.tiktok.com"
    assert loc.path == "/v2/auth/authorize/"
    q = parse_qs(loc.query)
    assert q["client_key"] == [CLIENT_KEY]
    assert q["redirect_uri"] == [REDIRECT]
    assert q["code_challenge_method"] == ["S256"]
    assert q["scope"] == ["user.info.basic,video.upload"]
    verifier = client.app.state.tiktok_states.consume(q["state"][0])
    assert verifier is not None
    assert pkce_challenge(verifier) == q["code_challenge"][0]


def test_route_start_without_config_returns_400(make_svc):
    _svc, client = _make_panel(make_svc, configured=False)
    r = client.get("/auth/tiktok/start")
    assert r.status_code == 400
    assert "TIKTOK_CLIENT_KEY" in r.text


def test_route_callback_state_mismatch_and_expired_return_400(make_svc):
    svc, client = _make_panel(make_svc)
    r = client.get("/auth/tiktok/callback", params={"code": CODE, "state": "wrong-state"})
    assert r.status_code == 400
    assert not (svc.settings.secrets_dir / TOKEN_FILE).exists()

    clock = [100.0]
    client.app.state.tiktok_states = PKCEStateStore(clock=lambda: clock[0])
    expired_state, _ = client.app.state.tiktok_states.issue()
    clock[0] += 601.0
    r2 = client.get("/auth/tiktok/callback", params={"code": CODE, "state": expired_state})
    assert r2.status_code == 400
    assert not (svc.settings.secrets_dir / TOKEN_FILE).exists()


def test_route_callback_error_consumes_state(make_svc):
    svc, client = _make_panel(make_svc)
    state, _ = client.app.state.tiktok_states.issue()
    r = client.get("/auth/tiktok/callback", params={"error": "access_denied", "state": state})
    assert r.status_code == 400
    assert "Conexión con TikTok cancelada" in r.text
    assert client.app.state.tiktok_states.consume(state) is None
    assert not (svc.settings.secrets_dir / TOKEN_FILE).exists()


@respx.mock
def test_route_callback_happy_path_writes_token_redirects_with_flash_and_no_secret_logs(
    make_svc, caplog
):
    caplog.set_level(logging.DEBUG)
    svc, client = _make_panel(make_svc)
    route = respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json=_token_payload()))

    root = logging.getLogger()
    before = list(root.handlers)
    setup_logging(svc.settings)
    try:
        start = client.get("/auth/tiktok/start")
        q = parse_qs(urlsplit(start.headers["location"]).query)
        state = q["state"][0]
        challenge = q["code_challenge"][0]

        r = client.get("/auth/tiktok/callback", params={"code": CODE, "state": state})
        for h in root.handlers:
            h.flush()
        log_text = (svc.settings.logs_dir / "studio.log").read_text(encoding="utf-8")
    finally:
        for h in list(root.handlers):
            if h not in before:
                root.removeHandler(h)
                h.close()

    assert r.status_code == 302
    assert r.headers["location"] == "/status?tiktok=ok"
    assert route.call_count == 1
    sent_form = parse_qs(route.calls[0].request.content.decode("utf-8"))
    sent_verifier = sent_form["code_verifier"][0]
    assert pkce_challenge(sent_verifier) == challenge

    token = load_tiktok_token(svc.settings.secrets_dir)
    assert token.access_token == ACCESS_TOK
    assert token.refresh_token == REFRESH_TOK

    # Reusing the same state is rejected (single-use)
    r_reuse = client.get("/auth/tiktok/callback", params={"code": CODE, "state": state})
    assert r_reuse.status_code == 400

    # Status page displays flash + connected state without leaking tokens
    status_resp = client.get("/status?tiktok=ok")
    assert status_resp.status_code == 200
    assert "TikTok conectado." in status_resp.text
    assert "TikTok: conectado" in status_resp.text
    assert 'href="/auth/tiktok/start"' in status_resp.text
    assert "Conectar TikTok" in status_resp.text
    app_log = "\n".join(r.getMessage() for r in caplog.records if r.name != "httpx2")
    for banned in (SECRET, CODE, state, sent_verifier, ACCESS_TOK, REFRESH_TOK):
        assert banned not in status_resp.text
        assert banned not in log_text
        assert banned not in app_log


def test_status_page_tiktok_not_connected_and_revoked(make_svc):
    svc, client = _make_panel(make_svc)
    r = client.get("/status")
    assert "TikTok: no conectado" in r.text
    assert 'href="/auth/tiktok/start"' in r.text

    save_tiktok_token(
        svc.settings.secrets_dir,
        TikTokToken(ACCESS_TOK, REFRESH_TOK, "open1", "video.upload", NOW + timedelta(hours=1)),
    )
    mark_tiktok_revoked(svc.settings.secrets_dir, NOW)
    r2 = client.get("/status")
    assert "TikTok: desconectado — reconecta" in r2.text
    assert ACCESS_TOK not in r2.text and REFRESH_TOK not in r2.text
