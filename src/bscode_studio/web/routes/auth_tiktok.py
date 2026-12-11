"""Connect TikTok from the panel: Login Kit v2 + PKCE authorize redirect and callback."""

from __future__ import annotations

import html
import logging

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from bscode_studio.domain.enums import Platform
from bscode_studio.publish.base import PublishError
from bscode_studio.publish.tiktok_auth import auth_url, exchange_code, save_tiktok_token
from bscode_studio.publish.youtube_auth import AuthMissing
from bscode_studio.web.common import svc_of

router = APIRouter()
log = logging.getLogger(__name__)


def _error(message: str, status_code: int) -> HTMLResponse:
    body = (
        '<!doctype html><meta charset="utf-8"><title>TikTok · BSCode Studio</title>'
        f"<p>{html.escape(message)}</p>"
        '<p><a href="/status">Volver a Estado</a></p>'
    )
    return HTMLResponse(body, status_code=status_code)


@router.get("/auth/tiktok/start")
def start(request: Request):
    settings = svc_of(request).settings
    if not (
        settings.tiktok_client_key
        and settings.tiktok_client_secret
        and settings.tiktok_redirect_uri
    ):
        return _error(
            "Falta TIKTOK_CLIENT_KEY, TIKTOK_CLIENT_SECRET o TIKTOK_REDIRECT_URI en .env.", 400
        )
    state, challenge = request.app.state.tiktok_states.issue()
    return RedirectResponse(auth_url(settings, state, challenge), status_code=302)


@router.get("/auth/tiktok/callback")
def callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
):
    svc = svc_of(request)
    settings = svc.settings
    if error:
        if state:
            request.app.state.tiktok_states.consume(state)
        return _error("Conexión con TikTok cancelada. Puedes intentarlo de nuevo.", 400)
    verifier = request.app.state.tiktok_states.consume(state) if state else None
    if not verifier:
        return _error("Solicitud inválida o caducada. Pulsa «Conectar TikTok» otra vez.", 400)
    if not code:
        return _error("TikTok no devolvió un código de autorización.", 400)
    try:
        token = exchange_code(settings, code, verifier)
        save_tiktok_token(settings.secrets_dir, token)
    except (AuthMissing, PublishError) as exc:
        log.warning("tiktok connect failed: %s", type(exc).__name__)
        return _error(str(exc), 400)
    svc.refresh_publishers(Platform.tiktok)  # api mode now, no panel restart
    return RedirectResponse("/status?tiktok=ok", status_code=302)
