from __future__ import annotations

import pytest

from bscode_studio.config import Settings, get_settings


def test_defaults_derive_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("BSCODE_DATA_DIR", str(tmp_path))
    s = Settings(_env_file=None)
    assert s.radar_db_path == tmp_path / "bscode.db"
    assert s.studio_db_path == tmp_path / "studio.db"
    assert s.media_dir == tmp_path / "media"
    assert s.logs_dir == tmp_path / "logs"
    assert s.examples_clone_dir == tmp_path / "examples"
    assert s.bind_host == "127.0.0.1" and s.port == 8765


@pytest.mark.parametrize("host", ["0.0.0.0", "::"])
def test_refuses_all_interfaces_by_default(host):
    with pytest.raises(ValueError):
        Settings(_env_file=None, bind_host=host)
    assert Settings(_env_file=None, bind_host=host, allow_all_interfaces=True).bind_host == host


def test_all_interfaces_allowed_via_env(monkeypatch):
    monkeypatch.setenv("BIND_HOST", "0.0.0.0")
    monkeypatch.setenv("ALLOW_ALL_INTERFACES", "true")
    assert Settings(_env_file=None).bind_host == "0.0.0.0"


def test_secrets_dir_from_env(tmp_path, monkeypatch):
    monkeypatch.setenv("BSCODE_SECRETS_DIR", str(tmp_path / "sec"))
    assert Settings(_env_file=None).secrets_dir == tmp_path / "sec"


def test_author_order_accepts_known_authors_only():
    assert Settings(_env_file=None, author_order=["claude", "gemini", "fake"]).author_order == [
        "claude",
        "gemini",
        "fake",
    ]
    with pytest.raises(ValueError):
        Settings(_env_file=None, author_order=["gpt"])


def test_other_defaults():
    s = Settings(_env_file=None)
    assert s.drafts_per_batch == 2
    assert s.enabled_lines == ["educacion"]
    assert s.author_order == ["claude", "gemini"]
    assert s.timezone == "America/Tegucigalpa"
    assert s.schedule_defaults["tiktok"] == "20:00"
    assert s.enable_youtube is False
    assert s.gemini_api_key is None


def test_get_settings_is_cached():
    assert get_settings() is get_settings()


def test_blank_env_values_fall_back(monkeypatch):
    monkeypatch.setenv("GITLEAKS_PATH", "")
    monkeypatch.setenv("BSCODE_SECRETS_DIR", "  ")
    monkeypatch.setenv("BSCODE_DATA_DIR", "")
    s = Settings(_env_file=None)
    assert s.gitleaks_path is None
    assert s.secrets_dir.is_absolute() and s.secrets_dir.name == "secrets"
    assert s.data_dir.is_absolute()


def test_relative_secrets_dir_refused():
    with pytest.raises(ValueError):
        Settings(_env_file=None, secrets_dir="secrets")


def test_allowed_hosts_from_env_json(monkeypatch):
    monkeypatch.setenv("ALLOWED_HOSTS", '["panel.example.test"]')
    assert Settings(_env_file=None).allowed_hosts == ["panel.example.test"]
    monkeypatch.delenv("ALLOWED_HOSTS")
    assert Settings(_env_file=None).allowed_hosts == []


def test_missing_gemini_key_means_no_gemini(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert Settings(_env_file=None).gemini_api_key is None


def test_secrets_dir_defaults_under_data_dir(tmp_path, monkeypatch):
    monkeypatch.delenv("BSCODE_SECRETS_DIR", raising=False)
    monkeypatch.setenv("BSCODE_DATA_DIR", str(tmp_path))
    assert Settings(_env_file=None).secrets_dir == tmp_path / "secrets"


def test_secrets_dir_follows_data_dir_from_env_file(tmp_path, monkeypatch):
    monkeypatch.delenv("BSCODE_SECRETS_DIR", raising=False)
    monkeypatch.delenv("BSCODE_DATA_DIR", raising=False)
    env = tmp_path / ".env"
    env.write_text(f"BSCODE_DATA_DIR={tmp_path / 'data'}\n", encoding="utf-8")
    assert Settings(_env_file=env).secrets_dir == tmp_path / "data" / "secrets"


def test_playwright_browsers_path_defaults_under_data_dir(tmp_path, monkeypatch):
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    s = Settings(_env_file=None, BSCODE_DATA_DIR=str(tmp_path))
    assert s.playwright_browsers_path == tmp_path / "ms-playwright"


def test_playwright_browsers_path_blank_and_override(tmp_path, monkeypatch):
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", "  ")
    assert Settings(_env_file=None, BSCODE_DATA_DIR=str(tmp_path)).playwright_browsers_path == (
        tmp_path / "ms-playwright"
    )
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path / "pw"))
    assert Settings(_env_file=None).playwright_browsers_path == tmp_path / "pw"


def test_meta_settings_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("BSCODE_DATA_DIR", str(tmp_path))
    for name in ("META_APP_ID", "META_APP_SECRET", "META_REDIRECT_URI", "META_PAGE_ID"):
        monkeypatch.setenv(name, "  ")
    s = Settings(_env_file=None)
    assert s.enable_instagram is False and s.enable_facebook is False
    assert s.meta_graph_version == "v23.0"
    assert s.meta_page_name == "BSCode"
    assert s.meta_app_id is None
    assert s.meta_app_secret is None
    assert s.meta_redirect_uri is None
    assert s.meta_page_id is None


def test_meta_secret_is_secretstr_and_redacted(tmp_path, monkeypatch):
    import logging

    from pydantic import SecretStr

    from bscode_studio.logging_setup import setup_logging

    monkeypatch.setenv("BSCODE_DATA_DIR", str(tmp_path))
    s = Settings(_env_file=None, meta_app_secret="fake-meta-secret-value-123")
    assert isinstance(s.meta_app_secret, SecretStr)
    assert "fake-meta-secret-value-123" not in repr(s)
    root = logging.getLogger()
    before = list(root.handlers)
    try:
        setup_logging(s)
        added = [h for h in root.handlers if h not in before]
        record = logging.LogRecord(
            "x", logging.INFO, __file__, 1, "leak fake-meta-secret-value-123", None, None
        )
        assert all(f.filter(record) for h in added for f in h.filters)
        assert "fake-meta-secret-value-123" not in record.getMessage()
    finally:
        for h in list(root.handlers):
            if h not in before:
                root.removeHandler(h)
                h.close()


def test_blank_graph_version_and_page_name_use_defaults(monkeypatch):
    monkeypatch.setenv("META_GRAPH_VERSION", "")
    monkeypatch.setenv("META_PAGE_NAME", "  ")
    s = Settings(_env_file=None)
    assert s.meta_graph_version == "v23.0" and s.meta_page_name == "BSCode"


def test_tiktok_settings_defaults_and_secret_redaction(tmp_path, monkeypatch):
    import logging

    from pydantic import SecretStr

    from bscode_studio.logging_setup import setup_logging

    monkeypatch.setenv("BSCODE_DATA_DIR", str(tmp_path))
    for name in ("TIKTOK_CLIENT_KEY", "TIKTOK_CLIENT_SECRET", "TIKTOK_REDIRECT_URI"):
        monkeypatch.setenv(name, "  ")
    s = Settings(_env_file=None)
    assert s.enable_tiktok is False
    assert s.tiktok_client_key is None
    assert s.tiktok_client_secret is None
    assert s.tiktok_redirect_uri is None

    s2 = Settings(_env_file=None, tiktok_client_secret="fake-tiktok-secret-xyz")
    assert isinstance(s2.tiktok_client_secret, SecretStr)
    assert "fake-tiktok-secret-xyz" not in repr(s2)
    root = logging.getLogger()
    before = list(root.handlers)
    try:
        setup_logging(s2)
        added = [h for h in root.handlers if h not in before]
        record = logging.LogRecord(
            "x", logging.INFO, __file__, 1, "leak fake-tiktok-secret-xyz", None, None
        )
        assert all(f.filter(record) for h in added for f in h.filters)
        assert "fake-tiktok-secret-xyz" not in record.getMessage()
    finally:
        for h in list(root.handlers):
            if h not in before:
                root.removeHandler(h)
                h.close()
