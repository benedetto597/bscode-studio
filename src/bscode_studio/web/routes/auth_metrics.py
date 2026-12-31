"""Connect and disconnect read-only metrics accounts (Instagram and Facebook) from the panel."""

from __future__ import annotations

import html
import logging

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from bscode_studio.art.accounts import (
    ALL_ACCOUNTS,
    art_auth_url,
    art_exchange_code,
    art_registry,
    art_token_usable,
    load_art_token,
    save_art_token,
)
from bscode_studio.config import Settings
from bscode_studio.metrics.accounts import (
    Account,
    ConnectRefused,
    connect,
    delete_token,
    registry,
)
from bscode_studio.metrics.oauth import (
    facebook_auth_url,
    facebook_exchange_code,
    instagram_auth_url,
    instagram_exchange_code,
    missing_config,
)
from bscode_studio.publish.base import PublishError
from bscode_studio.publish.youtube_auth import AuthMissing
from bscode_studio.web.common import svc_of

router = APIRouter()
log = logging.getLogger(__name__)


def _error(message: str, status_code: int) -> HTMLResponse:
    body = (
        '<!doctype html><meta charset="utf-8"><title>Métricas · BSCode Studio</title>'
        f"<p>{html.escape(message)}</p>"
        '<p><a href="/status">Volver a Estado</a></p>'
    )
    return HTMLResponse(body, status_code=status_code)


def _find_account(request: Request, key: str) -> Account | None:
    settings = svc_of(request).settings
    return next((a for a in registry(settings) if a.key == key), None)


@router.get("/auth/metrics/{key}/start")
def start(request: Request, key: str):
    account = _find_account(request, key)
    if account is None:
        raise HTTPException(404)
    settings = svc_of(request).settings
    missing = missing_config(account.login, settings)
    if missing:
        return _error(f"Falta configurar en .env: {', '.join(missing)}.", 400)
    state = request.app.state.metrics_states.issue(account.key)
    url = (
        instagram_auth_url(settings, state)
        if account.login == "instagram"
        else facebook_auth_url(settings, state)
    )
    return RedirectResponse(url, status_code=302)


@router.get("/auth/art/start")
def start_art(request: Request):
    settings = svc_of(request).settings
    if not art_registry(settings):
        raise HTTPException(404)
    missing = missing_config("facebook", settings)
    if missing:
        return _error(f"Falta configurar en .env: {', '.join(missing)}.", 400)
    state = request.app.state.metrics_states.issue(ALL_ACCOUNTS)
    return RedirectResponse(art_auth_url(settings, state), status_code=302)


def _connect_art(request: Request, code: str):
    svc = svc_of(request)
    settings = svc.settings
    accounts = art_registry(settings)
    try:
        found = art_exchange_code(settings, code, accounts, now=svc.clock())
    except (AuthMissing, PublishError) as exc:
        log.warning("art connect failed: %s", type(exc).__name__)
        return _error(str(exc), 400)
    if not found:
        return _error(
            "No se autorizó ninguna página de arte. "
            "Vuelve a intentarlo y deja marcadas todas las páginas.",
            400,
        )
    for key, token in found.items():
        save_art_token(settings.secrets_dir, key, token)
    still_missing = [
        acc
        for acc in accounts
        if not art_token_usable(acc, load_art_token(settings.secrets_dir, acc.key))
    ]
    result = "partial" if still_missing else "ok"
    return RedirectResponse(f"/status?art={result}", status_code=302)


def _connect_pages(settings: Settings, account: Account, code: str) -> None:
    """One Facebook login connects every account read through a page, ``account`` among them."""
    accounts = [a for a in registry(settings) if a.login == "facebook"]
    tokens = facebook_exchange_code(settings, code, accounts)
    for other in accounts:
        if other.key in tokens and other.key != account.key:
            try:
                connect(settings, other, tokens[other.key])
            except ConnectRefused as exc:
                log.warning("metrics connect skipped for %s: %s", other.key, exc)
    if account.key not in tokens:
        page = account.expected or settings.meta_page_id or settings.meta_page_name
        reason = (
            "no se autorizó o no tiene un Instagram enlazado"
            if account.via_page
            else "no se autorizó"
        )
        raise AuthMissing(f"La página «{page}» {reason}. Vuelve a conectar y márcala.")
    connect(settings, account, tokens[account.key])


def _callback(
    request: Request,
    login: str,
    code: str | None,
    state: str | None,
    error: str | None,
):
    settings = svc_of(request).settings
    if error:
        if state:
            request.app.state.metrics_states.consume(state)
        return _error("Conexión cancelada. Puedes intentarlo de nuevo.", 400)
    if not state:
        return _error("Solicitud inválida o caducada. Vuelve a conectar desde Estado.", 400)
    key = request.app.state.metrics_states.consume(state)
    if not key:
        return _error("Solicitud inválida o caducada. Vuelve a conectar desde Estado.", 400)
    if key == ALL_ACCOUNTS:
        if login != "facebook":
            return _error("La solicitud no corresponde a esta red. Vuelve a intentarlo.", 400)
        if not code:
            return _error("No se recibió un código de autorización.", 400)
        return _connect_art(request, code)
    account = _find_account(request, key)
    if account is None or account.login != login:
        return _error("La solicitud no corresponde a esta red. Vuelve a intentarlo.", 400)
    if not code:
        return _error("No se recibió un código de autorización.", 400)
    try:
        if login == "instagram":
            connect(settings, account, instagram_exchange_code(settings, code))
        else:
            _connect_pages(settings, account, code)
    except (AuthMissing, ConnectRefused, PublishError) as exc:
        log.warning("metrics connect failed for %s: %s", account.key, type(exc).__name__)
        return _error(str(exc), 400)
    return RedirectResponse(f"/status?metrics={account.key}", status_code=302)


@router.get("/auth/metrics/instagram/callback")
def instagram_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
):
    return _callback(request, "instagram", code, state, error)


@router.get("/auth/metrics/facebook/callback")
def facebook_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
):
    return _callback(request, "facebook", code, state, error)


@router.post("/auth/metrics/{key}/disconnect")
def disconnect(request: Request, key: str):
    account = _find_account(request, key)
    if account is None:
        raise HTTPException(404)
    delete_token(svc_of(request).settings.secrets_dir, account.key)
    return RedirectResponse("/status", status_code=303)
