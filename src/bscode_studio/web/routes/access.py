"""PIN unlock and device lock routes."""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from bscode_studio.web import pin as pin_mod
from bscode_studio.web.common import render

router = APIRouter()


def safe_next(value: str | None) -> str:
    """Allow only local relative paths without protocol-relative prefixes or control chars."""
    if not value or not value.startswith("/"):
        return "/"
    if value.startswith(("//", "/\\")):
        return "/"
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        return "/"
    return value


def _is_https(request: Request) -> bool:
    if request.url.scheme == "https":
        return True
    forwarded = request.headers.get("x-forwarded-proto", "")
    return forwarded.split(",", 1)[0].strip().lower() == "https"


@router.get("/unlock")
def unlock_page(request: Request, next: str = "/"):  # noqa: A002 - query parameter name
    target = safe_next(next)
    if not getattr(request.state, "panel_locked", False):
        return RedirectResponse(target, status_code=303)
    return render(request, "unlock.html", nav="unlock", next=target, error=None)


@router.post("/unlock")
def unlock_submit(
    request: Request,
    pin: str = Form(""),
    next: str = Form("/"),  # noqa: A002 - form field name
):
    target = safe_next(next)
    if not getattr(request.state, "panel_locked", False):
        return RedirectResponse(target, status_code=303)
    gate: pin_mod.PinGate = request.app.state.pin_gate
    try:
        cookie_value = gate.try_unlock(pin)
    except pin_mod.PinBlockedError as exc:
        return render(
            request,
            "unlock.html",
            status_code=429,
            nav="unlock",
            next=target,
            error=f"Demasiados intentos. Prueba en {exc.retry_after} s.",
        )
    if cookie_value is None:
        return render(
            request,
            "unlock.html",
            status_code=401,
            nav="unlock",
            next=target,
            error="PIN incorrecto.",
        )
    response = RedirectResponse(target, status_code=303)
    response.set_cookie(
        key=pin_mod.COOKIE,
        value=cookie_value,
        max_age=pin_mod.SESSION_SECONDS,
        path="/",
        httponly=True,
        samesite="lax",
        secure=_is_https(request),
    )
    return response


@router.post("/lock")
def lock_device(request: Request):
    response = RedirectResponse("/status", status_code=303)
    response.delete_cookie(
        key=pin_mod.COOKIE,
        path="/",
        httponly=True,
        samesite="lax",
        secure=_is_https(request),
    )
    return response
