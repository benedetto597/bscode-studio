"""Installable panel endpoints: web app manifest and root-scoped service worker."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import FileResponse

from bscode_studio.web.common import WEB_DIR

router = APIRouter()
APP_DIR = WEB_DIR / "static" / "app"
NO_CACHE = {"Cache-Control": "no-cache"}


@router.get("/manifest.webmanifest")
def manifest():
    return FileResponse(
        APP_DIR / "manifest.webmanifest",
        media_type="application/manifest+json",
        headers=NO_CACHE,
    )


# The worker must be served from the root because its scope is the whole panel.
@router.get("/sw.js")
def service_worker():
    return FileResponse(
        APP_DIR / "sw.js",
        media_type="text/javascript",
        headers=NO_CACHE,
    )
