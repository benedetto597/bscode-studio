"""FastAPI app factory for the approval panel.

Slow work never runs on a request: voice, re-render and regenerate go to the serial CPU
``queue`` (from ``serve``); approvals and retries (network uploads) go to a second, light
``io_queue`` so a YouTube upload does not wait behind a render. Both persist ``jobs`` rows
that ``GET /jobs/{id}`` polls.
"""

from __future__ import annotations

import time
from contextlib import asynccontextmanager
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from bscode_studio.art.intake import ArtError
from bscode_studio.brand_tokens import css_tokens, font_faces
from bscode_studio.doctor import run_checks
from bscode_studio.jobs.queue import JobQueue
from bscode_studio.metrics.oauth import KeyStateStore
from bscode_studio.pipeline.services import Services
from bscode_studio.publish.meta_auth import StateStore
from bscode_studio.publish.tiktok_auth import PKCEStateStore
from bscode_studio.web import pin as pin_mod
from bscode_studio.web.common import WEB_DIR, flash
from bscode_studio.web.routes import (
    access,
    ai_draft,
    art,
    auth_meta,
    auth_metrics,
    auth_tiktok,
    create,
    draft_texts,
    draft_voice,
    drafts,
    learning,
    publications,
    pwa,
    status,
    terminal,
    today,
)

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
CHECKS_TTL_SECONDS = 60
CONTENT_SECURITY_POLICY = (
    "default-src 'none'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "style-src-attr 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "media-src 'self' blob:; "
    "font-src 'self'; "
    "connect-src 'self'; "
    "manifest-src 'self'; "
    "worker-src 'self'; "
    "form-action 'self'; "
    "base-uri 'none'; "
    "frame-ancestors 'none'"
)


def _allowed_hosts(request: Request) -> set[str]:
    return {
        h.strip().lower()
        for h in (request.headers.get("host", ""), request.headers.get("x-forwarded-host", ""))
        if h.strip()
    }


def _same_origin(request: Request) -> bool:
    """Origin (or Referer) host must be the host the browser talked to.

    Behind ``tailscale serve`` the Host header may be rewritten to the local bind address, so
    X-Forwarded-Host is accepted too; a cross-site page cannot set either header on a form post.
    """
    source = request.headers.get("origin") or request.headers.get("referer")
    if not source or source == "null":
        return False
    netloc = urlsplit(source).netloc.lower()
    return bool(netloc) and netloc in _allowed_hosts(request)


def _referer_next(request: Request) -> str:
    referer = request.headers.get("referer")
    if not referer:
        return "/"
    parts = urlsplit(referer)
    if not parts.netloc or parts.netloc.lower() not in _allowed_hosts(request):
        return "/"
    candidate = parts.path + (f"?{parts.query}" if parts.query else "")
    return access.safe_next(candidate)


def _is_auth_start(request: Request) -> bool:
    path = request.url.path
    return request.method == "GET" and path.startswith("/auth/") and path.endswith("/start")


class _NoCacheStaticFiles(StaticFiles):
    """StaticFiles that requires revalidation before the browser reuses a file."""

    async def get_response(self, path: str, scope) -> Response:
        response = await super().get_response(path, scope)
        if response.status_code in (200, 304):
            response.headers["Cache-Control"] = "no-cache"
        return response


def _apply_security_headers(response: Response) -> Response:
    if response.headers.get("content-type", "").startswith("text/html"):
        response.headers["Cache-Control"] = "no-store"
    response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("X-Frame-Options", "DENY")
    return response


def create_app(svc: Services, queue: JobQueue, *, io_queue: JobQueue | None = None) -> FastAPI:
    own_io = io_queue is None
    io = io_queue or JobQueue(svc.session_factory)
    if own_io:
        io.start()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        if own_io:
            io.stop()

    app = FastAPI(
        title="BSCode Studio", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan
    )
    app.state.svc = svc
    app.state.queue = queue
    app.state.io_queue = io
    app.state.meta_states = StateStore()
    app.state.tiktok_states = PKCEStateStore()
    app.state.metrics_states = KeyStateStore()
    app.state.pin_gate = pin_mod.PinGate(svc.settings.secrets_dir)
    app.state.job_meta = {}  # job id -> retry action (memory only; Recargar still works)
    checks_cache: dict[str, tuple[float, list]] = {}

    def checks(settings):  # looked up at call time so tests can patch ``run_checks``
        hit = checks_cache.get("v")
        if hit and time.monotonic() - hit[0] < CHECKS_TTL_SECONDS:
            return hit[1]
        result = run_checks(settings)
        checks_cache["v"] = (time.monotonic(), result)
        return result

    app.state.checks = checks
    app.add_exception_handler(ArtError, lambda request, exc: flash(request, str(exc), 422))

    # Blocks DNS rebinding: only loopback, the tailnet and explicit extras may reach the panel.
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=["127.0.0.1", "localhost", "*.ts.net", *svc.settings.allowed_hosts],
    )

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.method in UNSAFE_METHODS and not _same_origin(request):
            return _apply_security_headers(
                PlainTextResponse("cross-site request refused", status_code=403)
            )
        pin_enabled, panel_locked = app.state.pin_gate.state(request.cookies.get(pin_mod.COOKIE))
        request.state.pin_enabled = pin_enabled
        request.state.panel_locked = panel_locked
        if panel_locked:
            is_unsafe = request.method in UNSAFE_METHODS and not (
                request.method == "POST" and request.url.path == "/unlock"
            )
            is_auth_start = _is_auth_start(request)
            if is_unsafe or is_auth_start:
                if is_unsafe and request.headers.get("hx-request"):
                    response = flash(
                        request,
                        "Este dispositivo está bloqueado.",
                        status_code=401,
                        link_href="/unlock",
                        link_text="Desbloquear con PIN",
                        link_blank=True,
                    )
                else:
                    target = "/status" if is_auth_start else _referer_next(request)
                    response = RedirectResponse(
                        f"/unlock?next={quote(target, safe='/')}", status_code=303
                    )
                return _apply_security_headers(response)
        response = await call_next(request)
        return _apply_security_headers(response)

    tokens_stylesheet = css_tokens(svc.brand) + "\n" + font_faces(svc.brand, "/static/fonts")

    @app.get("/tokens.css")
    def tokens_css():
        return Response(
            content=tokens_stylesheet,
            media_type="text/css",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/logo.png")
    def brand_logo():
        path = svc.brand_dir / svc.brand.logo
        if not path.is_file():
            return PlainTextResponse("not found", status_code=404)
        return FileResponse(path, headers={"Cache-Control": "public, max-age=86400"})

    app.mount("/static/fonts", StaticFiles(directory=svc.brand_dir / "fonts"), name="fonts")
    app.mount("/static", _NoCacheStaticFiles(directory=WEB_DIR / "static"), name="static")
    for module in (
        access,
        pwa,
        today,
        create,
        ai_draft,
        drafts,
        draft_voice,
        draft_texts,
        terminal,
        art,
        publications,
        learning,
        status,
        auth_meta,
        auth_metrics,
        auth_tiktok,
    ):
        app.include_router(module.router)
    return app
