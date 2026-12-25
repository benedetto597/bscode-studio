"""TikTok Login Kit v2 OAuth (authorization code + PKCE S256): authorize URL, exchange, refresh.

Tokens, authorization codes, CSRF states, PKCE verifiers and client secrets are never logged;
transport errors are mapped to fixed Spanish messages so request details never leak.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode

import httpx

from bscode_studio.config import Settings
from bscode_studio.publish.base import PublishError
from bscode_studio.publish.token_store import (
    load_json,
    save_json_atomic,
    token_id,
    was_rejected,
)
from bscode_studio.publish.youtube_auth import AuthMissing

TOKEN_FILE = "tiktok_token.json"
SCOPES = "user.info.basic,video.upload"
DIRECT_POST_SCOPES = f"{SCOPES},video.publish"


def scopes_for(settings: Settings) -> str:
    return DIRECT_POST_SCOPES if settings.tiktok_direct_post else SCOPES


AUTHORIZE_URL = "https://www.tiktok.com/v2/auth/authorize/"
TOKEN_URL = "https://open.tiktokapis.com/v2/oauth/token/"
STATE_TTL_SECONDS = 600
REFRESH_MARGIN = timedelta(minutes=10)
_NETWORK_MESSAGE = "No se pudo contactar con TikTok; inténtalo de nuevo"

_REFRESH_LOCK = threading.RLock()


@dataclass
class TikTokToken:
    access_token: str
    refresh_token: str
    open_id: str
    scope: str
    expires_at: datetime
    refresh_expires_at: datetime | None = None
    revoked_at: datetime | None = None


def pkce_challenge(verifier: str) -> str:
    """RFC 7636 S256 code_challenge = BASE64URL-ENCODE(SHA256(ASCII(verifier))) without padding."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def auth_url(settings: Settings, state: str, code_challenge: str) -> str:
    query = urlencode(
        {
            "client_key": settings.tiktok_client_key or "",
            "response_type": "code",
            "scope": scopes_for(settings),
            "redirect_uri": settings.tiktok_redirect_uri or "",
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
    )
    return f"{AUTHORIZE_URL}?{query}"


def _parse_dt(raw: object) -> datetime | None:
    if not raw:
        return None
    try:
        value = datetime.fromisoformat(str(raw))
    except ValueError:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _expiry(now: datetime, raw_seconds: object) -> datetime | None:
    if (
        isinstance(raw_seconds, int | float)
        and not isinstance(raw_seconds, bool)
        and raw_seconds > 0
    ):
        return now + timedelta(seconds=int(raw_seconds))
    return None


def _post_token(
    http: httpx.Client,
    form: dict[str, str],
    *,
    retryable_network: bool,
    reject_message: str,
) -> dict:
    try:
        resp = http.post(TOKEN_URL, data=form)
    except httpx.HTTPError:
        if retryable_network:
            raise PublishError(_NETWORK_MESSAGE, retryable=True) from None
        raise AuthMissing(_NETWORK_MESSAGE) from None
    if retryable_network and (resp.status_code == 429 or resp.status_code >= 500):
        raise PublishError(
            f"TikTok respondió HTTP {resp.status_code}",
            retryable=True,
            http_status=resp.status_code,
        )
    try:
        body = resp.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise AuthMissing(reject_message)
    err = body.get("error")
    has_err = bool(err) and (not isinstance(err, dict) or (err.get("code") not in (None, "", "ok")))
    token = body.get("access_token")
    if resp.status_code != 200 or has_err or not token:
        raise AuthMissing(reject_message)
    return body


def exchange_code(
    settings: Settings,
    code: str,
    code_verifier: str,
    *,
    http: httpx.Client | None = None,
    now: datetime | None = None,
) -> TikTokToken:
    if not settings.tiktok_client_key or settings.tiktok_client_secret is None:
        raise AuthMissing("Falta TIKTOK_CLIENT_KEY o TIKTOK_CLIENT_SECRET en .env")
    own = http is None
    client = http or httpx.Client(timeout=30)
    try:
        body = _post_token(
            client,
            {
                "client_key": settings.tiktok_client_key,
                "client_secret": settings.tiktok_client_secret.get_secret_value(),
                "code": code,
                "grant_type": "authorization_code",
                "redirect_uri": settings.tiktok_redirect_uri or "",
                "code_verifier": code_verifier,
            },
            retryable_network=False,
            reject_message=(
                "TikTok rechazó la autorización (código caducado o credenciales de la app "
                "inválidas); vuelve a pulsar «Conectar TikTok»"
            ),
        )
    finally:
        if own:
            client.close()

    current = now or datetime.now(UTC)
    access_token = str(body["access_token"])
    refresh_token = str(body.get("refresh_token") or "")
    open_id = str(body.get("open_id") or "")
    if not refresh_token or not open_id:
        raise AuthMissing(
            "TikTok no devolvió un token renovable completo; vuelve a pulsar «Conectar TikTok»"
        )
    expires_at = _expiry(current, body.get("expires_in")) or current
    refresh_expires_at = _expiry(current, body.get("refresh_expires_in"))
    return TikTokToken(
        access_token=access_token,
        refresh_token=refresh_token,
        open_id=open_id,
        scope=str(body.get("scope") or SCOPES),
        expires_at=expires_at,
        refresh_expires_at=refresh_expires_at,
    )


def refresh_tiktok_token(
    settings: Settings,
    token: TikTokToken,
    *,
    http: httpx.Client | None = None,
    now: datetime | None = None,
) -> TikTokToken:
    if not settings.tiktok_client_key or settings.tiktok_client_secret is None:
        raise AuthMissing("Falta TIKTOK_CLIENT_KEY o TIKTOK_CLIENT_SECRET en .env")
    own = http is None
    client = http or httpx.Client(timeout=30)
    try:
        body = _post_token(
            client,
            {
                "client_key": settings.tiktok_client_key,
                "client_secret": settings.tiktok_client_secret.get_secret_value(),
                "grant_type": "refresh_token",
                "refresh_token": token.refresh_token,
            },
            retryable_network=True,
            reject_message=(
                "TikTok rechazó la renovación del token; vuelve a pulsar «Conectar TikTok» "
                "en la página Estado"
            ),
        )
    finally:
        if own:
            client.close()

    current = now or datetime.now(UTC)
    rotated_refresh = str(body.get("refresh_token") or token.refresh_token)
    expires_at = _expiry(current, body.get("expires_in")) or current
    refresh_expires_at = (
        _expiry(current, body.get("refresh_expires_in")) or token.refresh_expires_at
    )
    return TikTokToken(
        access_token=str(body["access_token"]),
        refresh_token=rotated_refresh,
        open_id=str(body.get("open_id") or token.open_id),
        scope=str(body.get("scope") or token.scope),
        expires_at=expires_at,
        refresh_expires_at=refresh_expires_at,
    )


def save_tiktok_token(secrets_dir: Path, token: TikTokToken) -> None:
    secrets_dir.mkdir(parents=True, exist_ok=True)
    save_json_atomic(
        secrets_dir / TOKEN_FILE,
        {
            "access_token": token.access_token,
            "refresh_token": token.refresh_token,
            "open_id": token.open_id,
            "scope": token.scope,
            "expires_at": token.expires_at.astimezone(UTC).isoformat(),
            "refresh_expires_at": (
                token.refresh_expires_at.astimezone(UTC).isoformat()
                if token.refresh_expires_at is not None
                else None
            ),
        },
    )


def mark_tiktok_revoked(
    secrets_dir: Path, now: datetime | None = None, *, rejected: str | None = None
) -> None:
    """Record that TikTok rejected the stored token. Keeps the other fields.

    With ``rejected`` (``token_id`` of the refused token), a token saved since then is left alone.
    """
    with _REFRESH_LOCK:
        path = secrets_dir / TOKEN_FILE
        data = load_json(path)
        if not data or not was_rejected(data.get("access_token"), rejected):
            return
        data["revoked_at"] = (now or datetime.now(UTC)).isoformat()
        save_json_atomic(path, data)


def load_tiktok_token(secrets_dir: Path) -> TikTokToken:
    missing = AuthMissing("TikTok no está conectado: pulsa «Conectar TikTok» en la página Estado")
    data = load_json(secrets_dir / TOKEN_FILE)
    if not data:
        raise missing
    try:
        access_token = data["access_token"]
        refresh_token = data["refresh_token"]
        open_id = data["open_id"]
        expires_at = _parse_dt(data["expires_at"])
    except (KeyError, TypeError, ValueError):
        raise missing from None
    if not (access_token and refresh_token and open_id and expires_at is not None):
        raise missing
    return TikTokToken(
        access_token=str(access_token),
        refresh_token=str(refresh_token),
        open_id=str(open_id),
        scope=str(data.get("scope") or ""),
        expires_at=expires_at,
        refresh_expires_at=_parse_dt(data.get("refresh_expires_at")),
        revoked_at=_parse_dt(data.get("revoked_at")),
    )


def ensure_valid_tiktok_token(
    settings: Settings,
    *,
    force_refresh: bool = False,
    stale_access_token: str | None = None,
    http: httpx.Client | None = None,
    now: datetime | None = None,
) -> TikTokToken:
    """Thread-safe load + proactive refresh when <= 10 min remain (or forced after 401)."""
    with _REFRESH_LOCK:
        token = load_tiktok_token(settings.secrets_dir)
        if token.revoked_at is not None:
            raise AuthMissing("TikTok desconectado: reconecta TikTok en el panel")
        current = now or datetime.now(UTC)
        if force_refresh:
            if stale_access_token is not None and token.access_token != stale_access_token:
                return token
            needs_refresh = True
        else:
            needs_refresh = (token.expires_at - current) <= REFRESH_MARGIN
        if not needs_refresh:
            return token
        try:
            refreshed = refresh_tiktok_token(settings, token, http=http, now=current)
        except AuthMissing as exc:
            exc.rejected = token_id(token.access_token)
            raise
        save_tiktok_token(settings.secrets_dir, refreshed)
        return refreshed


class PKCEStateStore:
    """In-memory CSRF states paired with PKCE verifiers: single use, expire after ``ttl``."""

    def __init__(
        self, ttl: float = STATE_TTL_SECONDS, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._ttl = ttl
        self._clock = clock
        self._issued: dict[str, tuple[float, str]] = {}
        self._lock = threading.Lock()

    def issue(self) -> tuple[str, str]:
        """Issue ``(state, code_challenge)`` and retain ``code_verifier`` server-side."""
        state = secrets.token_urlsafe(24)
        verifier = secrets.token_urlsafe(48)
        challenge = pkce_challenge(verifier)
        with self._lock:
            now = self._clock()
            self._issued = {
                s: pair for s, pair in self._issued.items() if now - pair[0] <= self._ttl
            }
            self._issued[state] = (now, verifier)
        return state, challenge

    def consume(self, state: str) -> str | None:
        """Consume ``state`` once and return its ``code_verifier``, or None if invalid/expired."""
        with self._lock:
            entry = self._issued.pop(state, None)
        if entry is None:
            return None
        issued_at, verifier = entry
        return verifier if self._clock() - issued_at <= self._ttl else None
