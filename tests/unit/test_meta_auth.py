from __future__ import annotations

import logging
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import respx
from pydantic import SecretStr

from bscode_studio.config import Settings
from bscode_studio.publish.meta_auth import (
    MetaToken,
    StateStore,
    auth_url,
    exchange_code,
    load_meta_token,
    save_meta_token,
)
from bscode_studio.publish.youtube_auth import AuthMissing

BASE = "https://graph.facebook.com/v23.0"
REDIRECT = "https://benedetto.tail40eac4.ts.net/auth/meta/callback"
SECRET = "fake-secret"
CODE = "fake-code-123"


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


def _settings(**kw) -> Settings:
    return Settings(
        _env_file=None,
        meta_app_id="111",
        meta_app_secret=SecretStr(SECRET),
        meta_redirect_uri=REDIRECT,
        **kw,
    )


def _mock_happy(pages=None):
    oauth = respx.get(f"{BASE}/oauth/access_token")
    oauth.side_effect = [
        httpx.Response(200, json={"access_token": "short-tok"}),
        httpx.Response(200, json={"access_token": "long-tok", "expires_in": 5184000}),
    ]
    respx.get(f"{BASE}/me/accounts").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": pages
                if pages is not None
                else [
                    {"id": "9", "name": "Otra", "access_token": "other-tok"},
                    {"id": "42", "name": "BSCode", "access_token": "page-tok"},
                ]
            },
        )
    )
    respx.get(f"{BASE}/42").mock(
        return_value=httpx.Response(
            200, json={"instagram_business_account": {"id": "17841", "username": "bscode.dev"}}
        )
    )
    return oauth


def test_auth_url_has_exact_redirect_state_and_scopes():
    url = auth_url(_settings(), "st4te")
    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == (
        "https://www.facebook.com/v23.0/dialog/oauth"
    )
    q = parse_qs(parts.query)
    assert q["redirect_uri"] == [REDIRECT]
    assert "redirect_uri=https%3A%2F%2Fbenedetto.tail40eac4.ts.net%2Fauth%2Fmeta%2Fcallback" in url
    assert q["client_id"] == ["111"] and q["state"] == ["st4te"]
    assert q["response_type"] == ["code"]
    assert q["scope"] == [
        "instagram_basic,instagram_content_publish,pages_show_list,"
        "pages_read_engagement,pages_manage_posts,business_management"
    ]
    assert SECRET not in url


@respx.mock
def test_exchange_code_happy_path_four_calls():
    oauth = _mock_happy()
    token = exchange_code(_settings(), CODE)
    assert len(respx.calls) == 4
    assert respx.calls[2].request.url.params["limit"] == "100"
    first, second = (c.request.url.params for c in oauth.calls)
    assert first["code"] == CODE and first["redirect_uri"] == REDIRECT
    assert first["client_secret"] == SECRET and first["client_id"] == "111"
    assert second["grant_type"] == "fb_exchange_token"
    assert second["fb_exchange_token"] == "short-tok"
    assert token.page_id == "42" and token.page_name == "BSCode"
    assert token.page_token == "page-tok"
    assert token.ig_user_id == "17841" and token.ig_username == "bscode.dev"
    assert token.user_token_expires_at is not None
    assert token.user_token_expires_at.tzinfo is not None


@respx.mock
def test_exchange_code_selects_page_by_id_over_name():
    _mock_happy(
        pages=[
            {"id": "42", "name": "BSCode", "access_token": "a"},
            {"id": "43", "name": "Otro", "access_token": "b"},
        ]
    )
    respx.get(f"{BASE}/43").mock(return_value=httpx.Response(200, json={}))
    token = exchange_code(_settings(meta_page_id="43"), CODE)
    assert token.page_id == "43" and token.ig_user_id is None and token.ig_username is None


@respx.mock
def test_page_not_found_raises_auth_missing():
    _mock_happy(pages=[{"id": "9", "name": "Otra", "access_token": "x"}])
    with pytest.raises(AuthMissing, match="Página 'BSCode' no encontrada entre las primeras 100"):
        exchange_code(_settings(), CODE)


@respx.mock
def test_rejected_code_or_network_error_never_leaks_secret_or_code(caplog):
    caplog.set_level(logging.DEBUG)
    respx.get(f"{BASE}/oauth/access_token").mock(
        return_value=httpx.Response(400, json={"error": {"message": f"bad {CODE}", "code": 100}})
    )
    with pytest.raises(AuthMissing) as exc:
        exchange_code(_settings(), CODE)
    assert CODE not in str(exc.value) and SECRET not in str(exc.value)

    respx.get(f"{BASE}/oauth/access_token").mock(side_effect=httpx.ConnectError(f"boom {CODE}"))
    with pytest.raises(AuthMissing) as exc:
        exchange_code(_settings(), CODE)
    assert CODE not in str(exc.value) and SECRET not in str(exc.value)
    assert exc.value.__cause__ is None
    assert CODE not in caplog.text and SECRET not in caplog.text


@respx.mock
def test_exchange_code_logs_nothing_secret(caplog):
    caplog.set_level(logging.DEBUG)
    _mock_happy()
    exchange_code(_settings(), CODE)
    assert SECRET not in caplog.text and CODE not in caplog.text
    assert "page-tok" not in caplog.text


def test_save_and_load_roundtrip(tmp_path):
    tok = MetaToken("42", "BSCode", "page-tok", "17841", "bscode.dev", None)
    save_meta_token(tmp_path / "s", tok)
    assert load_meta_token(tmp_path / "s") == tok


def test_load_missing_or_corrupt_raises_auth_missing(tmp_path):
    with pytest.raises(AuthMissing):
        load_meta_token(tmp_path)
    (tmp_path / "meta_token.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(AuthMissing):
        load_meta_token(tmp_path)
    (tmp_path / "meta_token.json").write_text('{"page_id": "1"}', encoding="utf-8")
    with pytest.raises(AuthMissing):
        load_meta_token(tmp_path)


def test_state_store_single_use_and_ttl():
    now = [1000.0]
    store = StateStore(clock=lambda: now[0])
    s = store.issue()
    assert len(s) >= 32 and store.consume(s) is True
    assert store.consume(s) is False  # single use
    assert store.consume("nope") is False
    s2 = store.issue()
    now[0] += 601
    assert store.consume(s2) is False  # expired
    s3 = store.issue()
    now[0] += 599
    assert store.consume(s3) is True


def test_revoked_at_roundtrip_and_fresh_connect_clears_it(tmp_path):
    from datetime import UTC, datetime

    from bscode_studio.publish.meta_auth import mark_meta_revoked
    from bscode_studio.publish.token_store import load_json

    tok = MetaToken("1", "BSCode", "page-tok", "2", "bscode.dev", None)
    save_meta_token(tmp_path, tok)
    assert load_meta_token(tmp_path).revoked_at is None
    now = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
    mark_meta_revoked(tmp_path, now)
    loaded = load_meta_token(tmp_path)
    assert loaded.revoked_at == now
    assert loaded.page_token == "page-tok" and loaded.ig_username == "bscode.dev"
    save_meta_token(tmp_path, tok)  # reconnect writes a fresh file
    assert "revoked_at" not in load_json(tmp_path / "meta_token.json")
    assert load_meta_token(tmp_path).revoked_at is None


def test_mark_meta_revoked_without_token_file_is_a_noop(tmp_path):
    from bscode_studio.publish.meta_auth import mark_meta_revoked

    mark_meta_revoked(tmp_path)
    assert not (tmp_path / "meta_token.json").exists()
