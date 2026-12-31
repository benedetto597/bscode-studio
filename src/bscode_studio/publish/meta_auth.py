"""Meta (Facebook/Instagram) OAuth: authorize URL, code exchange, token file, CSRF state.

Meta's token endpoint takes ``client_secret`` and ``code`` as query params by design, so the
request URL is a secret: it is never logged and transport errors are mapped to fixed messages.
"""

from __future__ import annotations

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
from bscode_studio.publish.meta_graph import GRAPH_HOST, GraphClient
from bscode_studio.publish.token_store import load_json, save_json_atomic, was_rejected
from bscode_studio.publish.youtube_auth import AuthMissing

TOKEN_FILE = "meta_token.json"
SCOPES = (
    "instagram_basic,instagram_content_publish,pages_show_list,"
    "pages_read_engagement,pages_manage_posts,business_management"
)
STATE_TTL_SECONDS = 600
ACCOUNTS_LIMIT = 100
_NETWORK_MESSAGE = "No se pudo contactar con Meta; inténtalo de nuevo"
_TOKEN_LOCK = threading.Lock()  # a reconnection and a late rejection never interleave


@dataclass
class MetaToken:
    page_id: str
    page_name: str
    page_token: str
    ig_user_id: str | None
    ig_username: str | None
    user_token_expires_at: datetime | None
    revoked_at: datetime | None = None  # set when Meta answered 190 (token invalid/revoked)
    connected_at: datetime | None = None


def dialog_oauth_url(settings: Settings, state: str, *, redirect_uri: str, scopes: str) -> str:
    query = urlencode(
        {
            "client_id": settings.meta_app_id or "",
            "redirect_uri": redirect_uri,
            "state": state,
            "scope": scopes,
            "response_type": "code",
        }
    )
    return f"https://www.facebook.com/{settings.meta_graph_version}/dialog/oauth?{query}"


def auth_url(settings: Settings, state: str) -> str:
    return dialog_oauth_url(
        settings, state, redirect_uri=settings.meta_redirect_uri or "", scopes=SCOPES
    )


def _token_request(settings: Settings, http: httpx.Client, **params: str) -> dict:
    assert settings.meta_app_secret is not None
    query = {
        "client_id": settings.meta_app_id or "",
        "client_secret": settings.meta_app_secret.get_secret_value(),
        **params,
    }
    url = f"{GRAPH_HOST}/{settings.meta_graph_version}/oauth/access_token"
    try:
        resp = http.get(url, params=query)
    except httpx.HTTPError:
        raise AuthMissing(_NETWORK_MESSAGE) from None  # exception text may embed the URL
    try:
        body = resp.json()
    except ValueError:
        body = None
    token = body.get("access_token") if isinstance(body, dict) else None
    if resp.status_code != 200 or not token:
        raise AuthMissing(
            "Meta rechazó la autorización (código caducado o credenciales de la app inválidas); "
            "vuelve a pulsar «Conectar Meta»"
        )
    return body


def exchange_user_token(
    settings: Settings,
    code: str,
    redirect_uri: str,
    http: httpx.Client,
    *,
    now: datetime | None = None,
) -> tuple[str, datetime | None]:
    """Exchange an authorization code for a long-lived Facebook user token."""
    short = _token_request(settings, http, redirect_uri=redirect_uri, code=code)
    long = _token_request(
        settings,
        http,
        grant_type="fb_exchange_token",
        fb_exchange_token=short["access_token"],
    )
    user_token = long["access_token"]
    expires_in = long.get("expires_in")
    when = now or datetime.now(UTC)
    expires_at = (
        when + timedelta(seconds=int(expires_in))
        if isinstance(expires_in, int | float) and expires_in > 0
        else None
    )
    return str(user_token), expires_at


def list_pages(
    settings: Settings,
    user_token: str,
    http: httpx.Client,
    *,
    fields: str = "id,name,access_token",
) -> list[dict]:
    """Return the Facebook Pages the person authorized, each with its access_token."""
    accounts = GraphClient(settings.meta_graph_version, user_token, http=http).get(
        "me/accounts", fields=fields, limit=ACCOUNTS_LIMIT
    )
    return [p for p in accounts.get("data") or [] if isinstance(p, dict)]


def find_page(settings: Settings, pages: list[dict], expected: str | None = None) -> dict | None:
    """Pick a page by id or name (default: the publishing one). None if absent or without token."""
    if expected:
        page = next((p for p in pages if expected in (p.get("id"), p.get("name"))), None)
    elif settings.meta_page_id:
        page = next((p for p in pages if p.get("id") == settings.meta_page_id), None)
    else:
        page = next((p for p in pages if p.get("name") == settings.meta_page_name), None)
    return page if page and page.get("access_token") else None


def pick_page(settings: Settings, user_token: str, http: httpx.Client) -> dict:
    """List ``me/accounts`` and return the publishing Facebook Page dict (with its access_token)."""
    page = find_page(settings, list_pages(settings, user_token, http))
    if page is None:
        wanted = settings.meta_page_id or settings.meta_page_name
        raise AuthMissing(
            f"Página '{wanted}' no encontrada entre las primeras {ACCOUNTS_LIMIT} páginas de "
            "tu cuenta de Meta; revisa META_PAGE_NAME "
            "o META_PAGE_ID y que concediste acceso a esa página"
        )
    return page


def exchange_code(settings: Settings, code: str, http: httpx.Client | None = None) -> MetaToken:
    if not settings.meta_app_id or settings.meta_app_secret is None:
        raise AuthMissing("Falta META_APP_ID o META_APP_SECRET en .env")
    own = http is None
    client = http or httpx.Client(timeout=30)
    now = datetime.now(UTC)
    try:
        user_token, expires_at = exchange_user_token(
            settings, code, settings.meta_redirect_uri or "", client, now=now
        )
        page = pick_page(settings, user_token, client)
        page_token = page["access_token"]
        info = GraphClient(settings.meta_graph_version, page_token, http=client).get(
            str(page["id"]), fields="instagram_business_account{id,username}"
        )
        ig = info.get("instagram_business_account") or {}
        return MetaToken(
            page_id=str(page["id"]),
            page_name=str(page.get("name") or ""),
            page_token=page_token,
            ig_user_id=str(ig["id"]) if ig.get("id") else None,
            ig_username=ig.get("username") or None,
            user_token_expires_at=expires_at,
            connected_at=now,
        )
    finally:
        if own:
            client.close()


def save_meta_token_file(path: Path, token: MetaToken) -> None:
    """Persist ``token`` atomically to ``path`` (clears any previous ``revoked_at``)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    expires = token.user_token_expires_at
    connected = token.connected_at
    data = {
        "page_id": token.page_id,
        "page_name": token.page_name,
        "page_token": token.page_token,
        "ig_user_id": token.ig_user_id,
        "ig_username": token.ig_username,
        "user_token_expires_at": expires.isoformat() if expires else None,
        "connected_at": connected.isoformat() if connected else None,
    }
    with _TOKEN_LOCK:
        save_json_atomic(path, data)


def save_meta_token(secrets_dir: Path, token: MetaToken) -> None:
    save_meta_token_file(secrets_dir / TOKEN_FILE, token)


def mark_meta_revoked_file(
    path: Path, now: datetime | None = None, *, rejected: str | None = None
) -> None:
    """Record that Meta rejected the token at ``path`` (error 190). Keeps the other fields.

    With ``rejected`` (``token_id`` of the refused token), a token saved since then is left alone.
    """
    with _TOKEN_LOCK:
        data = load_json(path)
        if not data or not was_rejected(data.get("page_token"), rejected):
            return
        data["revoked_at"] = (now or datetime.now(UTC)).isoformat()
        save_json_atomic(path, data)


def mark_meta_revoked(
    secrets_dir: Path, now: datetime | None = None, *, rejected: str | None = None
) -> None:
    """Record that Meta rejected the stored token (error 190). Keeps the other fields.

    With ``rejected`` (``token_id`` of the refused token), a token saved since then is left alone.
    """
    mark_meta_revoked_file(secrets_dir / TOKEN_FILE, now, rejected=rejected)


def load_meta_token_file(path: Path) -> MetaToken | None:
    """Load a ``MetaToken`` from ``path``, or return ``None`` if missing or damaged."""
    data = load_json(path)
    if not data:
        return None
    try:
        raw = data.get("user_token_expires_at")
        expires = datetime.fromisoformat(raw) if raw else None
        if expires is not None and expires.tzinfo is None:
            expires = expires.replace(tzinfo=UTC)
        page_id, page_name, page_token = data["page_id"], data["page_name"], data["page_token"]
    except (KeyError, TypeError, ValueError):
        return None
    if not (page_id and page_token):
        return None
    return MetaToken(
        page_id=str(page_id),
        page_name=str(page_name),
        page_token=str(page_token),
        ig_user_id=data.get("ig_user_id"),
        ig_username=data.get("ig_username"),
        user_token_expires_at=expires,
        revoked_at=_parse_dt(data.get("revoked_at")),
        connected_at=_parse_dt(data.get("connected_at")),
    )


def load_meta_token(secrets_dir: Path) -> MetaToken:
    token = load_meta_token_file(secrets_dir / TOKEN_FILE)
    if token is None:
        raise AuthMissing("Meta no está conectado: pulsa «Conectar Meta» en la página Estado")
    return token


def _parse_dt(raw: object) -> datetime | None:
    if not raw:
        return None
    try:
        value = datetime.fromisoformat(str(raw))
    except ValueError:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


class StateStore:
    """In-memory CSRF states: single use, expire after ``ttl`` seconds."""

    def __init__(
        self, ttl: float = STATE_TTL_SECONDS, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._ttl = ttl
        self._clock = clock
        self._issued: dict[str, float] = {}
        self._lock = threading.Lock()

    def issue(self) -> str:
        state = secrets.token_urlsafe(24)
        with self._lock:
            now = self._clock()
            self._issued = {s: t for s, t in self._issued.items() if now - t <= self._ttl}
            self._issued[state] = now
        return state

    def consume(self, state: str) -> bool:
        with self._lock:
            issued = self._issued.pop(state, None)
        return issued is not None and self._clock() - issued <= self._ttl
