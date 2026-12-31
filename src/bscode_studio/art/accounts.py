"""Art accounts: registry, shared Facebook OAuth login, per-account tokens and Graph client.

Tokens, authorization codes and URLs with query strings are never logged or embedded in errors.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

import httpx

from bscode_studio.config import Settings
from bscode_studio.metrics.oauth import FB_PAGE_FIELDS, FB_SCOPES, missing_config
from bscode_studio.publish import meta_auth
from bscode_studio.publish.base import PublishError
from bscode_studio.publish.meta_auth import (
    MetaToken,
    dialog_oauth_url,
    exchange_user_token,
    find_page,
    list_pages,
    load_meta_token_file,
    mark_meta_revoked_file,
    save_meta_token_file,
)
from bscode_studio.publish.meta_graph import GraphClient
from bscode_studio.publish.youtube_auth import AuthMissing

ALL_ACCOUNTS = "art:all"  # OAuth state key; no metrics key can contain ':'
ART_SCOPES = ",".join(dict.fromkeys([*meta_auth.SCOPES.split(","), *FB_SCOPES.split(",")]))


class ArtAccount(NamedTuple):
    key: str
    page: str  # Page id or name


class ArtNotConnected(PublishError):
    """Art account lacks a usable publishing token; retryable until authorized."""

    def __init__(self, message: str) -> None:
        super().__init__(message, retryable=True)


def art_registry(settings: Settings) -> list[ArtAccount]:
    """Return configured art accounts in order."""
    return [ArtAccount(key, page) for key, page in settings.art_accounts.items()]


def _require_config(settings: Settings) -> None:
    missing = missing_config("facebook", settings)
    if missing:
        raise AuthMissing(f"Falta configurar en .env: {', '.join(missing)}.")


def art_auth_url(settings: Settings, state: str) -> str:
    """Build the Facebook OAuth dialog URL covering art publishing and metrics scopes."""
    _require_config(settings)
    return dialog_oauth_url(
        settings,
        state,
        redirect_uri=settings.meta_metrics_redirect_uri or "",
        scopes=ART_SCOPES,
    )


def art_exchange_code(
    settings: Settings,
    code: str,
    accounts: Sequence[ArtAccount],
    http: httpx.Client | None = None,
    now: datetime | None = None,
) -> dict[str, MetaToken]:
    """Turn one Facebook login into publishing tokens for authorized art pages with Instagram."""
    _require_config(settings)
    when = now or datetime.now(UTC)
    own = http is None
    client = http or httpx.Client(timeout=30)
    try:
        user_token, expires_at = exchange_user_token(
            settings,
            code,
            settings.meta_metrics_redirect_uri or "",
            client,
            now=when,
        )
        try:
            pages = list_pages(settings, user_token, client, fields=FB_PAGE_FIELDS)
        except PublishError as exc:
            raise AuthMissing(str(exc)) from None
        found: dict[str, MetaToken] = {}
        for account in accounts:
            page = find_page(settings, pages, account.page)
            if page is None:
                continue
            ig = page.get("instagram_business_account")
            if not isinstance(ig, dict) or not ig.get("id"):
                continue
            found[account.key] = MetaToken(
                page_id=str(page["id"]),
                page_name=str(page.get("name") or ""),
                page_token=str(page["access_token"]),
                ig_user_id=str(ig["id"]),
                ig_username=str(ig["username"]) if ig.get("username") else None,
                user_token_expires_at=expires_at,
                connected_at=when,
            )
        return found
    finally:
        if own:
            client.close()


def _token_path(secrets_dir: Path, key: str) -> Path:
    return secrets_dir / f"art_{key}.json"


def save_art_token(secrets_dir: Path, key: str, token: MetaToken) -> None:
    """Persist an art account's publishing token atomically."""
    save_meta_token_file(_token_path(secrets_dir, key), token)


def load_art_token(secrets_dir: Path, key: str) -> MetaToken | None:
    """Return the saved art token, or ``None`` if missing or damaged."""
    return load_meta_token_file(_token_path(secrets_dir, key))


def mark_art_revoked(
    secrets_dir: Path,
    key: str,
    now: datetime | None = None,
    *,
    rejected: str | None = None,
) -> None:
    """Record that Meta rejected the art token; a newer token (``rejected``) is left alone."""
    mark_meta_revoked_file(_token_path(secrets_dir, key), now, rejected=rejected)


def art_token_usable(account: ArtAccount, token: MetaToken | None) -> bool:
    """True when ``token`` is active and belongs to ``account``'s configured Facebook Page."""
    return (
        token is not None
        and token.revoked_at is None
        and account.page in (token.page_id, token.page_name)
    )


def art_client(settings: Settings, key: str) -> tuple[GraphClient, MetaToken]:
    """Load the saved token for ``key`` and return a ready Graph API client."""
    missing = ArtNotConnected(f"«{key}» no tiene permiso para publicar: autorízala en Estado")
    account = next((a for a in art_registry(settings) if a.key == key), None)
    if account is None:
        raise missing
    token = load_art_token(settings.secrets_dir, key)
    if token is None or not art_token_usable(account, token):
        raise missing
    return GraphClient(settings.meta_graph_version, token.page_token), token
