"""Daily read-only collection of Instagram, Facebook and YouTube growth metrics."""

from __future__ import annotations

import logging
from datetime import datetime

import httpx
from sqlalchemy.orm import Session, sessionmaker

from bscode_studio.config import Settings
from bscode_studio.metrics.accounts import Account, load_token, readable
from bscode_studio.metrics.facebook import collect_facebook
from bscode_studio.metrics.instagram import collect_instagram
from bscode_studio.metrics.last_results import save_results
from bscode_studio.metrics.store import Result
from bscode_studio.metrics.youtube_collect import collect_youtube

log = logging.getLogger(__name__)


def _collect_account(
    settings: Settings,
    session_factory: sessionmaker[Session],
    account: Account,
    now: datetime,
    http: httpx.Client,
) -> Result:
    if account.network == "youtube":
        return collect_youtube(settings, session_factory, account, now, http)
    token = load_token(settings.secrets_dir, account.key)
    if token is None:
        return Result(account.key, account.network, "not_connected", "Sin conexión")
    if token.revoked_at is not None:
        return Result(account.key, account.network, "reconnect", "Token revocado; reconecta")
    if token.expires_at is not None and token.expires_at <= now:
        return Result(account.key, account.network, "reconnect", "Token caducado; reconecta")
    if account.network == "instagram":
        return collect_instagram(settings, session_factory, account, token, now, http)
    return collect_facebook(settings, session_factory, account, token, now, http)


def collect_all(
    settings: Settings,
    session_factory: sessionmaker[Session],
    now: datetime,
    http: httpx.Client | None = None,
    only: set[str] | None = None,
) -> list[Result]:
    """Collect metrics for all configured accounts (or ``only``). Never raises for one account."""
    accounts = [a for a in readable(settings) if only is None or a.key in only]
    results: list[Result] = []
    own = http is None
    client = http or httpx.Client(timeout=30)
    try:
        for account in accounts:
            try:
                results.append(_collect_account(settings, session_factory, account, now, client))
            except Exception as exc:
                log.warning("metrics %s: unexpected error (%s)", account.key, type(exc).__name__)
                results.append(
                    Result(
                        account.key,
                        account.network,
                        "error",
                        f"Error inesperado ({type(exc).__name__})",
                    )
                )
    finally:
        if own:
            client.close()
    try:
        save_results(settings.data_dir, results, now)
    except OSError as exc:
        log.warning("metrics: could not save last results (%s)", type(exc).__name__)
    return results
