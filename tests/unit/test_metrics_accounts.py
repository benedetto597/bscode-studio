from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from bscode_studio.config import Settings
from bscode_studio.metrics.accounts import (
    Account,
    AccountToken,
    ConnectRefused,
    connect,
    delete_token,
    load_token,
    mark_revoked,
    registry,
    save_token,
    token_path,
)

WHEN = datetime(2026, 12, 23, 8, 0, tzinfo=UTC)


def _settings(**kw) -> Settings:
    return Settings(_env_file=None, **kw)


def _token(account_id="1", username="bscode.dev", network="instagram") -> AccountToken:
    return AccountToken(network, account_id, username, "tok-secret")


def test_default_registry_has_the_five_accounts():
    accounts = registry(_settings())
    assert [(a.key, a.network) for a in accounts] == [
        ("bscode", "instagram"),
        ("marca_uno", "instagram"),
        ("marca_ia", "instagram"),
        ("personal", "instagram"),
        ("bscode_fb", "facebook"),
    ]
    assert all(a.expected is None for a in accounts)


def test_registry_is_configuration_only(monkeypatch):
    monkeypatch.setenv(
        "METRICS_ACCOUNTS", '{"nueva": "instagram:@Foo.Bar", "otra_fb": "facebook:999"}'
    )
    assert registry(_settings()) == [
        Account("nueva", "instagram", "@Foo.Bar"),
        Account("otra_fb", "facebook", "999"),
    ]


def test_invalid_entries_are_skipped():
    settings = _settings(
        metrics_accounts={
            "../evil": "instagram",
            "UPPER": "instagram",
            "x" * 33: "instagram",
            "tk": "tiktok",
            "good": "instagram",
        }
    )
    assert [a.key for a in registry(settings)] == ["good"]


def test_blank_credentials_count_as_missing(monkeypatch):
    for name in ("IG_APP_ID", "IG_APP_SECRET", "IG_REDIRECT_URI", "META_METRICS_REDIRECT_URI"):
        monkeypatch.setenv(name, "  ")
    s = _settings()
    assert s.ig_app_id is None and s.ig_app_secret is None
    assert s.ig_redirect_uri is None and s.meta_metrics_redirect_uri is None


@pytest.mark.parametrize("limit", [0, 101])
def test_posts_limit_is_bounded(limit):
    with pytest.raises(ValidationError):
        _settings(metrics_posts_limit=limit)


def test_token_roundtrip(tmp_path):
    token = AccountToken(
        "instagram", "17", "bscode.dev", "tok-secret", expires_at=WHEN, refreshed_at=WHEN
    )
    save_token(tmp_path / "secrets", "marca_ia", token)
    assert token_path(tmp_path / "secrets", "marca_ia").name == "metrics_marca_ia.json"
    assert load_token(tmp_path / "secrets", "marca_ia") == token


def test_missing_or_broken_token_is_none(tmp_path):
    assert load_token(tmp_path, "bscode") is None
    token_path(tmp_path, "bscode").write_text("not json", encoding="utf-8")
    assert load_token(tmp_path, "bscode") is None
    token_path(tmp_path, "bscode").write_text('{"network": "instagram"}', encoding="utf-8")
    assert load_token(tmp_path, "bscode") is None


def test_revoke_and_delete(tmp_path):
    save_token(tmp_path, "bscode", _token())
    mark_revoked(tmp_path, "bscode", WHEN)
    loaded = load_token(tmp_path, "bscode")
    assert loaded is not None and loaded.revoked_at == WHEN
    assert delete_token(tmp_path, "bscode") is True
    assert delete_token(tmp_path, "bscode") is False
    mark_revoked(tmp_path, "bscode", WHEN)  # nothing to mark: no file is created
    assert not token_path(tmp_path, "bscode").exists()


def test_connect_refuses_an_account_held_by_another_key():
    settings = _settings()
    bscode, marca = registry(settings)[0], registry(settings)[1]
    connect(settings, bscode, _token("1"))
    connect(settings, bscode, _token("1"))  # reconnecting the same key is fine
    with pytest.raises(ConnectRefused, match="bscode"):
        connect(settings, marca, _token("1"))
    assert load_token(settings.secrets_dir, "marca_uno") is None
    connect(settings, marca, _token("2"))
    assert load_token(settings.secrets_dir, "marca_uno").account_id == "2"


def test_connect_refuses_an_unexpected_username():
    settings = _settings(metrics_accounts={"bscode": "instagram:@BSCode.Dev"})
    (account,) = registry(settings)
    with pytest.raises(ConnectRefused, match="(?i)bscode.dev"):
        connect(settings, account, _token(username="someone.else"))
    assert load_token(settings.secrets_dir, "bscode") is None
    connect(settings, account, _token(username="bscode.dev"))
    assert load_token(settings.secrets_dir, "bscode") is not None
