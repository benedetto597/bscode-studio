"""Status page (doctor checks, quota, idea queue) and job progress partials."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import select

from bscode_studio.db.models import Event, Job
from bscode_studio.domain.enums import JobStatus
from bscode_studio.publish.meta_auth import load_meta_token
from bscode_studio.publish.tiktok_auth import load_tiktok_token
from bscode_studio.publish.youtube_auth import AuthMissing
from bscode_studio.web.common import JOB_LABELS, has_processing, render, svc_of

router = APIRouter()

QUOTA_TZ = ZoneInfo("America/Los_Angeles")  # YouTube Data API quota resets at midnight PT
QUOTA_DAILY = 10_000


_ERRORS = {
    "InvalidTransition": "El borrador cambió de estado mientras tanto. Recarga para verlo.",
    "PublishError": "La plataforma rechazó la publicación.",
    "RenderError": "Falló el render del video.",
    "AuthMissing": "Falta autorizar YouTube: ejecuta `bscode-studio auth youtube` en el PC.",
    "FFmpegError": "ffmpeg no pudo procesar el audio o el video.",
}


def friendly_error(raw: str | None) -> str:
    """Short Spanish message for a job error (``Type: detail``); details stay collapsible."""
    raw = (raw or "").strip()
    if raw == "interrupted":
        return "Se interrumpió porque el panel se reinició. Vuelve a intentarlo."
    kind, _, detail = raw.partition(": ")
    if kind == "VoiceInputError":
        return detail or "El audio no sirve."
    return _ERRORS.get(kind, "Algo falló en este trabajo.")


def job_response(request: Request, job_id: str, status_code: int = 200):
    with svc_of(request).session_factory() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise HTTPException(404)
        session.expunge(job)
    status = JobStatus(job.status)
    headers: dict[str, str] = {}
    if status is JobStatus.done and request.headers.get("hx-request"):
        if job.kind == "duplicate" and job.draft_id:
            headers["HX-Redirect"] = f"/drafts/{job.draft_id}"
        else:
            headers["HX-Refresh"] = "true"
    started = job.started_at or job.created_at
    end = job.finished_at or svc_of(request).clock()
    elapsed = max(int((end - started).total_seconds()), 0) if started else 0
    return render(
        request,
        "partials/job.html",
        status_code,
        headers=headers,
        job=job,
        status=status.value,
        label=JOB_LABELS.get(job.kind, job.kind),
        elapsed=elapsed,
        active=status in (JobStatus.queued, JobStatus.running),
        message=friendly_error(job.error) if status is JobStatus.failed else "",
        retry=request.app.state.job_meta.get(job.id),
    )


@router.get("/jobs/{job_id}")
def job(request: Request, job_id: str):
    return job_response(request, job_id)


def quota_today(svc) -> int:
    now = svc.clock().astimezone(QUOTA_TZ)
    start = datetime.combine(now.date(), time(0), tzinfo=QUOTA_TZ)
    end = start + timedelta(days=1)
    total = 0
    with svc.session_factory() as session:
        for payload in session.scalars(
            select(Event.payload).where(
                Event.type == "publish_result", Event.at >= start, Event.at < end
            )
        ):
            try:
                total += int((payload or {}).get("quota_units") or 0)
            except (TypeError, ValueError):
                continue
    return total


def _status_checks_ctx(request: Request) -> dict:
    svc = svc_of(request)
    checks = request.app.state.checks(svc.settings)
    with svc.session_factory() as session:
        poll = has_processing(session)
    return {
        "checks": checks,
        "failing": sum(1 for c in checks if not c.ok and c.required),
        "poll": poll,
    }


@router.get("/status/checks")
def status_checks(request: Request):
    return render(request, "partials/status_checks.html", **_status_checks_ctx(request))


@router.get("/status")
def status_page(request: Request):
    from bscode_studio.web.routes.today import IDEA_LOW, usable_ideas

    svc = svc_of(request)
    checks_ctx = _status_checks_ctx(request)
    usable = usable_ideas(svc)
    try:
        meta = load_meta_token(svc.settings.secrets_dir)
    except AuthMissing:
        meta = None
    try:
        tiktok = load_tiktok_token(svc.settings.secrets_dir)
    except AuthMissing:
        tiktok = None
    tiktok_flash = "TikTok conectado." if request.query_params.get("tiktok") == "ok" else None
    return render(
        request,
        "status.html",
        nav="status",
        meta_connected=meta is not None and meta.revoked_at is None,
        meta_revoked=meta is not None and meta.revoked_at is not None,
        meta_page=meta.page_name if meta else None,
        meta_ig=meta.ig_username if meta else None,
        tiktok_connected=tiktok is not None and tiktok.revoked_at is None,
        tiktok_revoked=tiktok is not None and tiktok.revoked_at is not None,
        tiktok_flash=tiktok_flash,
        quota=quota_today(svc),
        quota_daily=QUOTA_DAILY,
        usable=usable,
        idea_low=usable is not None and usable < IDEA_LOW,
        adapters=[(p.value, pub.mode) for p, pub in svc.publishers.items()],
        timezone=svc.settings.timezone,
        **checks_ctx,
    )
