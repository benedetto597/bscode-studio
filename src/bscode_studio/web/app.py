"""FastAPI app factory for the approval panel.

Slow work never runs on a request: voice, re-render and regenerate go to the serial CPU
``queue`` (from ``serve``); approvals and retries (network uploads) go to a second, light
``io_queue`` so a YouTube upload does not wait behind a render. Both persist ``jobs`` rows
that ``GET /jobs/{id}`` polls.
"""

from __future__ import annotations

import time
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from bscode_studio.brand_tokens import css_tokens, font_faces
from bscode_studio.doctor import run_checks
from bscode_studio.jobs.queue import JobQueue
from bscode_studio.metrics.oauth import KeyStateStore
from bscode_studio.pipeline.services import Services
from bscode_studio.publish.meta_auth import StateStore
from bscode_studio.publish.tiktok_auth import PKCEStateStore
from bscode_studio.web.common import WEB_DIR
from bscode_studio.web.routes import (
    auth_meta,
    auth_metrics,
    auth_tiktok,
    create,
    draft_texts,
    draft_voice,
    drafts,
    learning,
    publications,
    status,
    terminal,
    today,
)

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
CHECKS_TTL_SECONDS = 60


def _same_origin(request: Request) -> bool:
    """Origin (or Referer) host must be the host the browser talked to.

    Behind ``tailscale serve`` the Host header may be rewritten to the local bind address, so
    X-Forwarded-Host is accepted too; a cross-site page cannot set either header on a form post.
    """
    source = request.headers.get("origin") or request.headers.get("referer")
    if not source or source == "null":
        return False
    netloc = urlsplit(source).netloc.lower()
    allowed = {
        h.strip().lower()
        for h in (request.headers.get("host", ""), request.headers.get("x-forwarded-host", ""))
        if h.strip()
    }
    return bool(netloc) and netloc in allowed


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

    # Blocks DNS rebinding: only loopback, the tailnet and explicit extras may reach the panel.
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=["127.0.0.1", "localhost", "*.ts.net", *svc.settings.allowed_hosts],
    )

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.method in UNSAFE_METHODS and not _same_origin(request):
            return PlainTextResponse("cross-site request refused", status_code=403)
        response = await call_next(request)
        if response.headers.get("content-type", "").startswith("text/html"):
            response.headers["Cache-Control"] = "no-store"
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault("X-Frame-Options", "DENY")
        return response

    tokens_stylesheet = css_tokens(svc.brand) + "\n" + font_faces(svc.brand, "/static/fonts")

    @app.get("/tokens.css")
    def tokens_css():
        return Response(content=tokens_stylesheet, media_type="text/css")

    @app.get("/logo.png")
    def brand_logo():
        path = svc.brand_dir / svc.brand.logo
        if not path.is_file():
            return PlainTextResponse("not found", status_code=404)
        return FileResponse(path, headers={"Cache-Control": "public, max-age=86400"})

    app.mount("/static/fonts", StaticFiles(directory=svc.brand_dir / "fonts"), name="fonts")
    app.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")
    for module in (
        today,
        create,
        drafts,
        draft_voice,
        draft_texts,
        terminal,
        publications,
        learning,
        status,
        auth_meta,
        auth_metrics,
        auth_tiktok,
    ):
        app.include_router(module.router)
    return app
