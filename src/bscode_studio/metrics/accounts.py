"""Metrics account registry, per-account OAuth token files and connection checks."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from bscode_studio.config import Settings
from bscode_studio.publish.token_store import load_json, save_json_atomic, was_rejected

log = logging.getLogger(__name__)

KEY_RE = re.compile(r"^[a-z0-9_]{1,32}$")
NETWORKS = frozenset({"instagram", "facebook"})
# An Instagram read with the permissions of the Facebook page it is linked to.
VIA_PAGE = "instagram_page"
# The channel BSCode Studio publishes to. It needs no entry in METRICS_ACCOUNTS.
YOUTUBE_KEY = "bscode_yt"


@dataclass(frozen=True)
class Account:
    """``expected`` is the username, or the page (id or name) when a page gives the access."""

    key: str
    network: str
    expected: str | None = None
    via_page: bool = False

    @property
    def login(self) -> str:
        """Where the account is authorized: one Facebook login covers every page."""
        return "facebook" if self.via_page else self.network


@dataclass
class AccountToken:
    network: str
    account_id: str
    username: str
    access_token: str
    expires_at: datetime | None = None
    refreshed_at: datetime | None = None
    revoked_at: datetime | None = None
    via_page: bool = False


class ConnectRefused(ValueError):
    """Raised when an authorized account does not match the configured slot."""


def registry(settings: Settings) -> list[Account]:
    """Return configured metrics accounts in order, skipping invalid entries with a warning."""
    accounts: list[Account] = []
    for key, raw_spec in settings.metrics_accounts.items():
        if not isinstance(key, str) or not KEY_RE.match(key):
            log.warning("metrics: skipping invalid account key %r", key)
            continue
        if not isinstance(raw_spec, str):
            log.warning("metrics: skipping account %r with non-string spec", key)
            continue
        network, sep, raw_expected = raw_spec.partition(":")
        network = network.strip()
        via_page = network == VIA_PAGE
        if via_page:
            network = "instagram"
        if network not in NETWORKS:
            log.warning("metrics: skipping account %r with unsupported network %r", key, network)
            continue
        expected = raw_expected.strip() or None if sep else None
        accounts.append(Account(key=key, network=network, expected=expected, via_page=via_page))
    return accounts


def readable(settings: Settings) -> list[Account]:
    """Every account the daily reading covers: the configured ones and the YouTube channel."""
    accounts = registry(settings)
    if settings.enable_youtube:
        accounts.append(Account(key=YOUTUBE_KEY, network="youtube"))
    return accounts


def token_path(secrets_dir: Path, key: str) -> Path:
    return secrets_dir / f"metrics_{key}.json"


def _parse_dt(raw: object) -> datetime | None:
    if raw is None or raw == "":
        return None
    if not isinstance(raw, str):
        raise ValueError("invalid datetime")
    dt = datetime.fromisoformat(raw)
    return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)


def save_token(secrets_dir: Path, key: str, token: AccountToken) -> None:
    secrets_dir.mkdir(parents=True, exist_ok=True)
    save_json_atomic(
        token_path(secrets_dir, key),
        {
            "network": token.network,
            "account_id": token.account_id,
            "username": token.username,
            "access_token": token.access_token,
            "expires_at": token.expires_at.isoformat() if token.expires_at else None,
            "refreshed_at": token.refreshed_at.isoformat() if token.refreshed_at else None,
            "revoked_at": token.revoked_at.isoformat() if token.revoked_at else None,
            "via_page": token.via_page,
        },
    )


def load_token(secrets_dir: Path, key: str) -> AccountToken | None:
    data = load_json(token_path(secrets_dir, key))
    if not data:
        return None
    try:
        network = data["network"]
        account_id = data["account_id"]
        username = data["username"]
        access_token = data["access_token"]
        if not (
            isinstance(network, str)
            and network in NETWORKS
            and isinstance(account_id, str)
            and account_id
            and isinstance(username, str)
            and isinstance(access_token, str)
            and access_token
        ):
            return None
        return AccountToken(
            network=network,
            account_id=account_id,
            username=username,
            access_token=access_token,
            expires_at=_parse_dt(data.get("expires_at")),
            refreshed_at=_parse_dt(data.get("refreshed_at")),
            revoked_at=_parse_dt(data.get("revoked_at")),
            via_page=data.get("via_page") is True,
        )
    except (KeyError, TypeError, ValueError):
        return None


def delete_token(secrets_dir: Path, key: str) -> bool:
    try:
        token_path(secrets_dir, key).unlink()
        return True
    except FileNotFoundError:
        return False


def mark_revoked(
    secrets_dir: Path, key: str, now: datetime | None = None, *, rejected: str | None = None
) -> None:
    """Record that Meta rejected the token; one saved since then (``rejected``) is left alone."""
    path = token_path(secrets_dir, key)
    data = load_json(path)
    if not data or not was_rejected(data.get("access_token"), rejected):
        return
    data["revoked_at"] = (now or datetime.now(UTC)).isoformat()
    save_json_atomic(path, data)


def connect(settings: Settings, account: Account, token: AccountToken) -> None:
    """Validate slot ownership and expected username before saving the account token."""
    if account.login == "instagram" and account.expected:
        wanted = account.expected.lstrip("@")
        actual = token.username.lstrip("@")
        if wanted.lower() != actual.lower():
            raise ConnectRefused(
                f"Se esperaba la cuenta @{wanted}, pero se autorizó @{actual or '(sin usuario)'}."
            )
    for other in registry(settings):
        if other.key == account.key or other.network != account.network:
            continue
        existing = load_token(settings.secrets_dir, other.key)
        if existing is not None and existing.account_id == token.account_id:
            raise ConnectRefused(f"Esta cuenta ya está conectada en «{other.key}».")
    save_token(settings.secrets_dir, account.key, token)
