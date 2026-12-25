"""Pure renewal-date calculations for Meta OAuth tokens (no I/O)."""

from __future__ import annotations

from datetime import datetime, timedelta

from bscode_studio.metrics.accounts import AccountToken
from bscode_studio.publish.meta_auth import MetaToken

RENEW_AFTER = timedelta(days=90)
WARN_BEFORE = timedelta(days=14)
_USER_TOKEN_TTL = timedelta(days=60)


def renew_by(token: AccountToken | MetaToken) -> datetime | None:
    """When Meta data access for ``token`` should be re-authorized, or ``None`` if unknown."""
    if isinstance(token, MetaToken):
        if token.connected_at is not None:
            return token.connected_at + RENEW_AFTER
        if token.user_token_expires_at is not None:
            return (token.user_token_expires_at - _USER_TOKEN_TTL) + RENEW_AFTER
        return None
    if token.network == "facebook" or token.via_page:
        return token.refreshed_at + RENEW_AFTER if token.refreshed_at is not None else None
    return token.expires_at


def renewal_due(deadline: datetime | None, now: datetime) -> bool:
    """True when ``now`` is within ``WARN_BEFORE`` of ``deadline`` (or past it)."""
    return deadline is not None and now >= deadline - WARN_BEFORE
