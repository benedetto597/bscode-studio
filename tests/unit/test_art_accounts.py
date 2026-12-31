"""Art accounts: configuration, one Facebook login for all, and their own token files."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import respx
from pydantic import ValidationError

from bscode_studio.art.accounts import (
    ArtAccount,
    ArtNotConnected,
    art_auth_url,
    art_client,
    art_exchange_code,
    art_registry,
    load_art_token,
    mark_art_revoked,
    save_art_token,
)
from bscode_studio.config import Settings
from bscode_studio.publish.meta_auth import MetaToken
from bscode_studio.publish.token_store import token_id

NOW = datetime(2026, 12, 31, 18, 0, tzinfo=UTC)
REDIRECT = "https://host.example.ts.net/auth/metrics/facebook/callback"
PAGE_UNO = {
    "id": "100",
    "name": "Página Uno",
    "access_token": "page-uno-SECRET",
    "instagram_business_account": {"id": "IG100", "username": "marca.uno"},
}
PAGE_IA = {
    "id": "200",
    "name": "Página IA",
    "access_token": "page-ia-SECRET",
    "instagram_business_account": {"id": "IG200", "username": "marca.ia"},
}


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        meta_app_id="app",
        meta_app_secret="app-SECRET",
        meta_metrics_redirect_uri=REDIRECT,
        art_accounts={"marca_uno": "Página Uno", "marca_ia": "200"},
    )


def token(**kw) -> MetaToken:
    values = {
        "page_id": "100",
        "page_name": "Página Uno",
        "page_token": "page-uno-SECRET",
        "ig_user_id": "IG100",
        "ig_username": "marca.uno",
        "user_token_expires_at": NOW + timedelta(days=60),
        "connected_at": NOW,
    }
    return MetaToken(**{**values, **kw})


def test_registry_reads_art_accounts(settings, monkeypatch):
    assert art_registry(settings) == [
        ArtAccount("marca_uno", "Página Uno"),
        ArtAccount("marca_ia", "200"),
    ]
    assert art_registry(Settings(_env_file=None)) == []
    monkeypatch.setenv("ART_ACCOUNTS", '{"marca_uno": "Página Uno"}')
    assert art_registry(Settings(_env_file=None)) == [ArtAccount("marca_uno", "Página Uno")]


@pytest.mark.parametrize("bad", [{"Marca Uno": "x"}, {"../x": "x"}, {"art:all": "x"}, {"a": "  "}])
def test_bad_accounts_are_refused_when_loading(bad):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, art_accounts=bad)


def test_scopes_keep_metrics_and_publishing(settings):
    query = parse_qs(urlsplit(art_auth_url(settings, "st")).query)
    scopes = query["scope"][0].split(",")
    assert len(scopes) == len(set(scopes))
    assert {
        "instagram_content_publish",
        "pages_manage_posts",
        "instagram_manage_insights",
        "read_insights",
        "business_management",
    } <= set(scopes)
    assert query["redirect_uri"] == [REDIRECT] and query["state"] == ["st"]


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


@respx.mock
def test_one_login_gives_every_ticked_page(settings):
    _login(PAGE_IA, PAGE_UNO)
    found = art_exchange_code(settings, "code", art_registry(settings), now=NOW)
    assert set(found) == {"marca_uno", "marca_ia"}
    assert found["marca_uno"] == token()
    assert found["marca_ia"].page_token == "page-ia-SECRET"
    assert found["marca_ia"].ig_user_id == "IG200"


@respx.mock
def test_page_not_ticked_or_without_instagram_is_left_out(settings):
    _login({**PAGE_UNO, "instagram_business_account": None})
    assert art_exchange_code(settings, "code", art_registry(settings), now=NOW) == {}


def test_tokens_live_apart_from_each_other(settings):
    folder = settings.secrets_dir
    assert load_art_token(folder, "marca_uno") is None
    save_art_token(folder, "marca_uno", token())
    assert load_art_token(folder, "marca_uno") == token()
    assert load_art_token(folder, "marca_ia") is None
    assert [p.name for p in folder.iterdir()] == ["art_marca_uno.json"]
    (folder / "art_marca_uno.json").write_text("{", encoding="utf-8")
    assert load_art_token(folder, "marca_uno") is None


def test_client_uses_the_saved_token(settings):
    save_art_token(settings.secrets_dir, "marca_uno", token())
    save_art_token(settings.secrets_dir, "marca_ia", token(page_id="200", page_name="Nombre nuevo"))
    client, found = art_client(settings, "marca_uno")
    client.close()
    assert (client.version, found.page_token) == ("v23.0", "page-uno-SECRET")
    client, found = art_client(settings, "marca_ia")  # configured by id: the name may change
    client.close()
    assert found.page_id == "200"


@pytest.mark.parametrize(
    "saved", [None, token(page_id="9", page_name="Otra"), token(revoked_at=NOW)]
)
def test_client_refuses_missing_revoked_or_foreign_tokens(settings, saved):
    if saved is not None:
        save_art_token(settings.secrets_dir, "marca_uno", saved)
        if saved.revoked_at:
            mark_art_revoked(settings.secrets_dir, "marca_uno", NOW, rejected=None)
    with pytest.raises(ArtNotConnected, match="marca_uno") as caught:
        art_client(settings, "marca_uno")
    assert caught.value.retryable
    assert "SECRET" not in str(caught.value)


def test_unknown_account_is_not_connected(settings):
    with pytest.raises(ArtNotConnected):
        art_client(settings, "otra")


def test_late_rejection_does_not_revoke_a_new_token(settings):
    folder = settings.secrets_dir
    save_art_token(folder, "marca_uno", token(page_token="new"))
    mark_art_revoked(folder, "marca_uno", NOW, rejected=token_id("old"))
    assert load_art_token(folder, "marca_uno").revoked_at is None
    mark_art_revoked(folder, "marca_uno", NOW, rejected=token_id("new"))
    assert load_art_token(folder, "marca_uno").revoked_at == NOW
    mark_art_revoked(folder, "marca_ia", NOW, rejected=None)  # nothing saved: nothing happens
    assert load_art_token(folder, "marca_ia") is None
