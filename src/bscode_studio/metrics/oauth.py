"""OAuth flows for read-only Instagram and Facebook metrics accounts.

Secrets, authorization codes, tokens and URLs with query strings are never logged or
embedded in error messages.
"""

from __future__ import annotations

import secrets
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

import httpx

from bscode_studio.config import Settings
from bscode_studio.metrics.accounts import AccountToken
from bscode_studio.publish.base import PublishError
from bscode_studio.publish.meta_auth import dialog_oauth_url, exchange_user_token, pick_page
from bscode_studio.publish.meta_graph import GraphClient
from bscode_studio.publish.youtube_auth import AuthMissing

IG_GRAPH_HOST = "https://graph.instagram.com"
IG_AUTH_URL = "https://www.instagram.com/oauth/authorize"
IG_TOKEN_URL = "https://api.instagram.com/oauth/access_token"
IG_LONG_URL = f"{IG_GRAPH_HOST}/access_token"
IG_REFRESH_URL = f"{IG_GRAPH_HOST}/refresh_access_token"

IG_SCOPES = "instagram_business_basic,instagram_business_manage_insights"
FB_SCOPES = "pages_show_list,pages_read_engagement,read_insights,pages_manage_engagement"

STATE_TTL_SECONDS = 600
_NETWORK_MESSAGE = "No se pudo contactar con Meta; inténtalo de nuevo."


def missing_config(network: str, settings: Settings) -> list[str]:
    """Return the missing env variable names required to connect an account of ``network``."""
    missing: list[str] = []
    if network == "instagram":
        if not settings.ig_app_id:
            missing.append("IG_APP_ID")
        if settings.ig_app_secret is None:
            missing.append("IG_APP_SECRET")
        if not settings.ig_redirect_uri:
            missing.append("IG_REDIRECT_URI")
    elif network == "facebook":
        if not settings.meta_app_id:
            missing.append("META_APP_ID")
        if settings.meta_app_secret is None:
            missing.append("META_APP_SECRET")
        if not settings.meta_metrics_redirect_uri:
            missing.append("META_METRICS_REDIRECT_URI")
    return missing


def _require_config(network: str, settings: Settings) -> None:
    missing = missing_config(network, settings)
    if missing:
        joined = ", ".join(missing)
        raise AuthMissing(f"Falta configurar en .env: {joined}.")


def _json_or_none(resp: httpx.Response) -> object:
    try:
        return resp.json()
    except ValueError:
        return None


def _expires_at(now: datetime, raw_expires_in: object) -> datetime | None:
    if isinstance(raw_expires_in, bool):
        return None
    if isinstance(raw_expires_in, int | float) and raw_expires_in > 0:
        return now + timedelta(seconds=int(raw_expires_in))
    return None


def instagram_auth_url(settings: Settings, state: str) -> str:
    _require_config("instagram", settings)
    query = urlencode(
        {
            "client_id": settings.ig_app_id or "",
            "redirect_uri": settings.ig_redirect_uri or "",
            "response_type": "code",
            "scope": IG_SCOPES,
            "state": state,
            "force_reauth": "true",
        }
    )
    return f"{IG_AUTH_URL}?{query}"


def instagram_exchange_code(
    settings: Settings,
    code: str,
    http: httpx.Client | None = None,
    now: datetime | None = None,
) -> AccountToken:
    _require_config("instagram", settings)
    assert settings.ig_app_secret is not None
    secret = settings.ig_app_secret.get_secret_value()
    clean_code = code.removesuffix("#_")
    when = now or datetime.now(UTC)
    own = http is None
    client = http or httpx.Client(timeout=30)
    try:
        try:
            resp = client.post(
                IG_TOKEN_URL,
                data={
                    "client_id": settings.ig_app_id or "",
                    "client_secret": secret,
                    "grant_type": "authorization_code",
                    "redirect_uri": settings.ig_redirect_uri or "",
                    "code": clean_code,
                },
            )
        except httpx.HTTPError:
            raise AuthMissing(_NETWORK_MESSAGE) from None
        body = _json_or_none(resp)
        item: dict = {}
        if isinstance(body, dict):
            data = body.get("data")
            if isinstance(data, list) and data and isinstance(data[0], dict):
                item = data[0]
            else:
                item = body
        short_token = item.get("access_token")
        if resp.status_code != 200 or not isinstance(short_token, str) or not short_token:
            raise AuthMissing(
                "Instagram rechazó la autorización (código caducado o credenciales inválidas); "
                "vuelve a intentarlo."
            )

        try:
            long_resp = client.get(
                IG_LONG_URL,
                params={
                    "grant_type": "ig_exchange_token",
                    "client_secret": secret,
                    "access_token": short_token,
                },
            )
        except httpx.HTTPError:
            raise AuthMissing(_NETWORK_MESSAGE) from None
        long_body = _json_or_none(long_resp)
        long_token = long_body.get("access_token") if isinstance(long_body, dict) else None
        if long_resp.status_code != 200 or not isinstance(long_token, str) or not long_token:
            raise AuthMissing(
                "Instagram no devolvió un token de larga duración; vuelve a intentarlo."
            )
        expires = _expires_at(when, long_body.get("expires_in"))

        try:
            me = GraphClient(
                settings.meta_graph_version,
                long_token,
                http=client,
                host=IG_GRAPH_HOST,
                token_in_query=True,
            ).get("me", fields="user_id,username")
        except PublishError:
            raise AuthMissing(
                "No se pudo leer el perfil de Instagram tras autorizar; vuelve a intentarlo."
            ) from None
        user_id = me.get("user_id")
        if not user_id:
            raise AuthMissing("Instagram no devolvió el identificador de la cuenta.")
        username = str(me.get("username") or "")
        return AccountToken(
            network="instagram",
            account_id=str(user_id),
            username=username,
            access_token=long_token,
            expires_at=expires,
            refreshed_at=when,
        )
    finally:
        if own:
            client.close()


def instagram_refresh(
    token: AccountToken,
    http: httpx.Client | None = None,
    now: datetime | None = None,
) -> AccountToken:
    when = now or datetime.now(UTC)
    own = http is None
    client = http or httpx.Client(timeout=30)
    try:
        try:
            resp = client.get(
                IG_REFRESH_URL,
                params={
                    "grant_type": "ig_refresh_token",
                    "access_token": token.access_token,
                },
            )
        except httpx.HTTPError:
            raise AuthMissing(_NETWORK_MESSAGE) from None
        body = _json_or_none(resp)
        new_token = body.get("access_token") if isinstance(body, dict) else None
        if resp.status_code != 200 or not isinstance(new_token, str) or not new_token:
            raise AuthMissing("Instagram rechazó la renovación del token.")
        expires = _expires_at(when, body.get("expires_in"))
        return AccountToken(
            network=token.network,
            account_id=token.account_id,
            username=token.username,
            access_token=new_token,
            expires_at=expires if expires is not None else token.expires_at,
            refreshed_at=when,
            revoked_at=None,
        )
    finally:
        if own:
            client.close()


def facebook_auth_url(settings: Settings, state: str) -> str:
    _require_config("facebook", settings)
    return dialog_oauth_url(
        settings,
        state,
        redirect_uri=settings.meta_metrics_redirect_uri or "",
        scopes=FB_SCOPES,
    )


def facebook_exchange_code(
    settings: Settings,
    code: str,
    expected: str | None = None,
    http: httpx.Client | None = None,
    now: datetime | None = None,
) -> AccountToken:
    _require_config("facebook", settings)
    when = now or datetime.now(UTC)
    own = http is None
    client = http or httpx.Client(timeout=30)
    try:
        user_token, _expires = exchange_user_token(
            settings,
            code,
            settings.meta_metrics_redirect_uri or "",
            client,
            now=when,
        )
        try:
            page = pick_page(settings, user_token, client, expected=expected)
        except PublishError as exc:
            raise AuthMissing(str(exc)) from None
        return AccountToken(
            network="facebook",
            account_id=str(page["id"]),
            username=str(page.get("name") or ""),
            access_token=str(page["access_token"]),
            expires_at=None,
            refreshed_at=when,
        )
    finally:
        if own:
            client.close()


class KeyStateStore:
    """In-memory CSRF states bound to an account key: single use, expire after ``ttl`` seconds."""

    def __init__(
        self, ttl: float = STATE_TTL_SECONDS, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._ttl = ttl
        self._clock = clock
        self._issued: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()

    def issue(self, key: str) -> str:
        state = secrets.token_urlsafe(24)
        with self._lock:
            now = self._clock()
            self._issued = {
                s: pair for s, pair in self._issued.items() if now - pair[1] <= self._ttl
            }
            self._issued[state] = (key, now)
        return state

    def consume(self, state: str) -> str | None:
        with self._lock:
            pair = self._issued.pop(state, None)
        if pair is None:
            return None
        key, issued = pair
        return key if self._clock() - issued <= self._ttl else None
