"""Application settings (pydantic-settings, `.env` file, no env prefix)."""

from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Hosts that expose the panel on every interface; refused unless explicitly allowed.
ALL_INTERFACES = frozenset({"0.0.0.0", "::"})
_ART_KEY_RE = re.compile(r"^[a-z0-9_]{1,32}\Z")


def _default_data_dir() -> Path:
    return Path.home() / "Documents" / "Repositorios" / "bscode-data"


def _default_secrets_dir() -> Path:
    # Under the data dir, not %APPDATA%: processes started from MSIX apps
    # (e.g. Claude Desktop) see a virtualized AppData that the terminal and
    # Task Scheduler cannot see.
    base = os.environ.get("BSCODE_DATA_DIR", "").strip()
    return (Path(base) if base else _default_data_dir()) / "secrets"


def _is_blank(v: object) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    data_dir: Path = Field(
        default_factory=_default_data_dir,
        validation_alias=AliasChoices("BSCODE_DATA_DIR", "data_dir"),
    )
    secrets_dir: Path = Field(
        default_factory=_default_secrets_dir,
        validation_alias=AliasChoices("BSCODE_SECRETS_DIR", "secrets_dir"),
    )

    # Chromium for the thumbnail render; under the data dir for the same MSIX reason as secrets.
    playwright_browsers_path: Path | None = Field(
        default=None,
        validation_alias=AliasChoices("PLAYWRIGHT_BROWSERS_PATH", "playwright_browsers_path"),
    )

    bind_host: str = "127.0.0.1"
    port: int = 8765
    allow_all_interfaces: bool = False

    drafts_per_batch: int = 2
    enabled_lines: list[str] = Field(default_factory=lambda: ["educacion"])
    author_order: list[Literal["claude", "gemini", "fake"]] = Field(
        default_factory=lambda: ["claude", "gemini"]
    )

    claude_bin: str = "claude"
    gemini_api_key: SecretStr | None = None
    gemini_model: str | None = None

    agy_bin: str = "agy"
    agy_image_model: str = "gemini-4-hydrogen-low"
    hf_token: SecretStr | None = None
    hf_image_space: str = "black-forest-labs/FLUX.1-schnell"
    hf_clip_space: str = "zerogpu-aoti/wan2-2-fp8da-aoti-faster"

    default_repo_url: str = "https://github.com/benedetto597"
    examples_repo: str = "benedetto597/bscode-examples"
    handle: str = "@bscodedev"

    git_author_name: str | None = None
    git_author_email: str | None = None
    gitleaks_path: Path | None = None
    allowed_hosts: list[str] = Field(default_factory=list)

    timezone: str = "America/Tegucigalpa"
    schedule_defaults: dict[str, str] = Field(
        default_factory=lambda: {
            "youtube": "18:00",
            "instagram": "19:00",
            "facebook": "19:00",
            "tiktok": "20:00",
        }
    )

    enable_youtube: bool = False
    enable_instagram: bool = False
    enable_facebook: bool = False
    enable_tiktok: bool = False
    meta_app_id: str | None = None
    meta_app_secret: SecretStr | None = None
    meta_redirect_uri: str | None = None
    meta_graph_version: str = "v23.0"
    meta_page_name: str = "BSCode"
    meta_page_id: str | None = None
    tiktok_client_key: str | None = None
    tiktok_client_secret: SecretStr | None = None
    tiktok_redirect_uri: str | None = None
    # Direct Post (scope video.publish): privacy/interactions chosen in the panel. Off = inbox.
    tiktok_direct_post: bool = False
    metrics_accounts: dict[str, str] = Field(
        default_factory=lambda: {
            "bscode": "instagram",
            "marca_uno": "instagram",
            "marca_ia": "instagram",
            "personal": "instagram",
            "bscode_fb": "facebook",
        }
    )
    metrics_posts_limit: int = Field(default=30, ge=1, le=100)
    ig_app_id: str | None = None
    ig_app_secret: SecretStr | None = None
    ig_redirect_uri: str | None = None
    meta_metrics_redirect_uri: str | None = None
    art_accounts: dict[str, str] = Field(default_factory=dict)
    explore_share: float = Field(default=1 / 3, ge=0, le=1)  # batch drafts that try something new
    min_free_disk_gb: int = 5

    @field_validator("data_dir", mode="before")
    @classmethod
    def _blank_data_dir(cls, v: object) -> object:
        return _default_data_dir() if _is_blank(v) else v

    @field_validator("secrets_dir", mode="before")
    @classmethod
    def _blank_secrets_dir(cls, v: object) -> object:
        return _default_secrets_dir() if _is_blank(v) else v

    @field_validator(
        "meta_app_id",
        "meta_app_secret",
        "meta_redirect_uri",
        "meta_page_id",
        "ig_app_id",
        "ig_app_secret",
        "ig_redirect_uri",
        "meta_metrics_redirect_uri",
        "tiktok_client_key",
        "tiktok_client_secret",
        "tiktok_redirect_uri",
        "hf_token",
        mode="before",
    )
    @classmethod
    def _blank_meta(cls, v: object) -> object:
        return None if _is_blank(v) else v

    @field_validator("meta_graph_version", mode="before")
    @classmethod
    def _blank_graph_version(cls, v: object) -> object:
        return "v23.0" if _is_blank(v) else v

    @field_validator("meta_page_name", mode="before")
    @classmethod
    def _blank_page_name(cls, v: object) -> object:
        return "BSCode" if _is_blank(v) else v

    @field_validator("art_accounts")
    @classmethod
    def _validate_art_accounts(cls, v: dict[str, str]) -> dict[str, str]:
        cleaned: dict[str, str] = {}
        for key, page in v.items():
            if not _ART_KEY_RE.match(key):
                raise ValueError(f"invalid art account key {key!r}: expected ^[a-z0-9_]{{1,32}}$")
            stripped = page.strip()
            if not stripped:
                raise ValueError(f"art account {key!r} has a blank page")
            cleaned[key] = stripped
        return cleaned

    @field_validator("gitleaks_path", mode="before")
    @classmethod
    def _blank_gitleaks(cls, v: object) -> object:
        return None if _is_blank(v) else v

    @field_validator("playwright_browsers_path", mode="before")
    @classmethod
    def _blank_browsers_path(cls, v: object) -> object:
        return None if _is_blank(v) else v

    @model_validator(mode="after")
    def _browsers_path_default(self) -> Settings:
        if self.playwright_browsers_path is None:
            self.playwright_browsers_path = self.data_dir / "ms-playwright"
        return self

    @field_validator("secrets_dir")
    @classmethod
    def _secrets_dir_absolute(cls, v: Path) -> Path:
        if not v.is_absolute():
            raise ValueError(
                "BSCODE_SECRETS_DIR must be an absolute path (a relative one would write "
                "OAuth tokens into the working directory)"
            )
        return v

    @model_validator(mode="after")
    def _secrets_dir_follows_data_dir(self) -> Settings:
        # Default secrets live under the data dir, also when BSCODE_DATA_DIR
        # comes from `.env` (not visible to the default factory via os.environ).
        if "secrets_dir" not in self.model_fields_set:
            self.secrets_dir = self.data_dir / "secrets"
        return self

    @model_validator(mode="after")
    def _refuse_all_interfaces(self) -> Settings:
        if self.bind_host in ALL_INTERFACES and not self.allow_all_interfaces:
            raise ValueError(
                f"bind_host {self.bind_host!r} exposes the panel on all interfaces; "
                "set ALLOW_ALL_INTERFACES=true to allow it"
            )
        return self

    @property
    def radar_db_path(self) -> Path:
        return self.data_dir / "bscode.db"

    @property
    def studio_db_path(self) -> Path:
        return self.data_dir / "studio.db"

    @property
    def media_dir(self) -> Path:
        return self.data_dir / "media"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def examples_clone_dir(self) -> Path:
        return self.data_dir / "examples"


@lru_cache
def get_settings() -> Settings:
    return Settings()
