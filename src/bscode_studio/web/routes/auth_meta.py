"""Connect Meta (Instagram + Facebook) from the panel: authorize redirect and callback."""

from __future__ import annotations

import html
import logging

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from bscode_studio.domain.enums import Platform
from bscode_studio.publish.base import PublishError
from bscode_studio.publish.meta_auth import auth_url, exchange_code, save_meta_token
from bscode_studio.publish.youtube_auth import AuthMissing
from bscode_studio.web.common import svc_of

router = APIRouter()
log = logging.getLogger(__name__)


def _error(message: str, status_code: int) -> HTMLResponse:
    body = (
        '<!doctype html><meta charset="utf-8"><title>Meta · BSCode Studio</title>'
        f"<p>{html.escape(message)}</p>"
        '<p><a href="/status">Volver a Estado</a></p>'
    )
    return HTMLResponse(body, status_code=status_code)


@router.get("/auth/meta/start")
def start(request: Request):
    settings = svc_of(request).settings
    if not (settings.meta_app_id and settings.meta_app_secret and settings.meta_redirect_uri):
        return _error("Falta META_APP_ID, META_APP_SECRET o META_REDIRECT_URI en .env.", 400)
    state = request.app.state.meta_states.issue()
    return RedirectResponse(auth_url(settings, state), status_code=302)


@router.get("/auth/meta/callback")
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
            request.app.state.meta_states.consume(state)
        return _error("Conexión con Meta cancelada. Puedes intentarlo de nuevo.", 400)
    if not state or not request.app.state.meta_states.consume(state):
        return _error("Solicitud inválida o caducada. Pulsa «Conectar Meta» otra vez.", 400)
    if not code:
        return _error("Meta no devolvió un código de autorización.", 400)
    try:
        token = exchange_code(settings, code)  # sync route: FastAPI runs it in the threadpool
        save_meta_token(settings.secrets_dir, token)
    except (AuthMissing, PublishError) as exc:
        log.warning("meta connect failed: %s", type(exc).__name__)
        return _error(str(exc), 400)
    svc.refresh_publishers(Platform.instagram, Platform.facebook)  # no panel restart
    return RedirectResponse("/status?meta=ok", status_code=302)
