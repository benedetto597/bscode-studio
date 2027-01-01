"""Status page (networks, doctor checks, quota, idea queue) and job progress partials."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import func, select

from bscode_studio.art.accounts import art_registry, art_token_usable, load_art_token
from bscode_studio.db.models import Event, Job, SocialMetric
from bscode_studio.domain.enums import JobStatus, Platform
from bscode_studio.metrics.accounts import load_token, readable
from bscode_studio.metrics.last_results import load_results
from bscode_studio.pipeline.platforms import paused_platforms, set_paused
from bscode_studio.publish.meta_auth import load_meta_token
from bscode_studio.publish.tiktok_auth import load_tiktok_token
from bscode_studio.publish.youtube_auth import TOKEN_FILE as YOUTUBE_TOKEN_FILE
from bscode_studio.publish.youtube_auth import AuthMissing
from bscode_studio.web.ai_scenes import ai_plan_ctx
from bscode_studio.web.common import (
    ACTIVE_JOB_STATUSES,
    JOB_LABELS,
    PLATFORM_LABELS,
    flash,
    has_processing,
    render,
    svc_of,
    token_renewal,
    tz_of,
)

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


@dataclass(frozen=True)
class NetworkRow:
    key: str
    label: str
    mode: str
    connection: str
    paused: bool


_NETWORK_LABELS = {
    "instagram": "Instagram",
    "facebook": "Facebook",
    "youtube": "YouTube",
}
_FAILURE_LABELS = {
    "error": "Falló",
    "partial": "Incompleta",
}


@dataclass(frozen=True)
class MetricsRow:
    key: str
    network: str
    network_label: str
    state: str
    username: str | None
    last_reading: str | None
    failure: str | None = None
    failure_detail: str = ""
    failure_date: str | None = None
    renew_by: str | None = None
    renew_soon: bool = False
    web_login: bool = True


@dataclass(frozen=True)
class ArtAccountRow:
    key: str
    state: str
    page_name: str | None
    ig_username: str | None
    renew_by: str | None = None
    renew_soon: bool = False


def friendly_error(raw: str | None) -> str:
    """Short Spanish message for a job error (``Type: detail``); details stay collapsible."""
    raw = (raw or "").strip()
    if raw == "interrupted":
        return "Se interrumpió porque el panel se reinició. Vuelve a intentarlo."
    kind, _, detail = raw.partition(": ")
    if kind == "VoiceInputError":
        return detail or "El audio no sirve."
    if kind in ("VisualError", "QuotaExhausted"):
        return detail or "No se pudo cambiar la imagen."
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


@router.get("/busy")
def busy(request: Request) -> dict[str, list[str]]:
    with svc_of(request).session_factory() as session:
        kinds = session.scalars(
            select(Job.kind).where(Job.status.in_(ACTIVE_JOB_STATUSES)).order_by(Job.created_at)
        )
        return {"busy": list(dict.fromkeys(kinds))}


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


def _tokens(svc):
    try:
        meta = load_meta_token(svc.settings.secrets_dir)
    except AuthMissing:
        meta = None
    try:
        tiktok = load_tiktok_token(svc.settings.secrets_dir)
    except AuthMissing:
        tiktok = None
    return meta, tiktok


def _network_mode_label(platform: Platform, pub: object) -> str:
    if getattr(pub, "mode", "") != "api":
        return "Te deja un paquete para subirlo tú"
    if platform is Platform.youtube:
        return "Sube y programa solo"
    if platform is Platform.tiktok and not getattr(pub, "direct", False):
        return "Llega a la bandeja de la app"
    return "Publica solo a la hora elegida"


def _network_rows(svc, meta=None, tiktok=None) -> list[NetworkRow]:
    paused = paused_platforms(svc)
    rows: list[NetworkRow] = []
    for p in Platform:
        pub = svc.publishers.get(p)
        if pub is None:
            continue
        mode = _network_mode_label(p, pub)
        conn = ""
        if p in (Platform.instagram, Platform.facebook):
            if meta is not None and meta.revoked_at is None:
                conn = (
                    f"conectada (@{meta.ig_username})"
                    if p is Platform.instagram and meta.ig_username
                    else (
                        f"conectada ({meta.page_name})"
                        if p is Platform.facebook and meta.page_name
                        else "conectada"
                    )
                )
            elif meta is not None and meta.revoked_at is not None:
                conn = "desconectada"
        elif p is Platform.tiktok:
            if tiktok is not None and tiktok.revoked_at is None:
                conn = "conectada"
            elif tiktok is not None and tiktok.revoked_at is not None:
                conn = "desconectada"
        rows.append(
            NetworkRow(
                key=p.value,
                label=PLATFORM_LABELS[p],
                mode=mode,
                connection=conn,
                paused=p in paused,
            )
        )
    return rows


@router.post("/networks/{platform}")
def toggle_network(
    request: Request,
    platform: str,
    paused: str | None = Form(None),
    refresh: str = Form(""),
):
    svc = svc_of(request)
    try:
        plat = Platform(platform)
    except ValueError:
        raise HTTPException(404) from None
    if plat not in svc.publishers:
        raise HTTPException(404)
    if paused not in ("0", "1"):
        return flash(request, "Valor inválido.", 422)
    is_paused = paused == "1"
    try:
        set_paused(svc, plat, is_paused)
    except ValueError:
        return flash(request, "Deja al menos una red activa.", 409)
    if refresh == "1":
        return Response(status_code=200, headers={"HX-Refresh": "true"})
    meta, tiktok = _tokens(svc)
    announce = (
        f"{PLATFORM_LABELS[plat]} en pausa." if is_paused else f"{PLATFORM_LABELS[plat]} activa."
    )
    return render(
        request,
        "partials/networks.html",
        networks=_network_rows(svc, meta, tiktok),
        announce=announce,
    )


@router.get("/status/checks")
def status_checks(request: Request):
    return render(request, "partials/status_checks.html", **_status_checks_ctx(request))


def _metrics_rows(svc) -> list[MetricsRow]:
    tz = tz_of(svc)
    now = svc.clock()
    last_results = load_results(svc.settings.data_dir)
    with svc.session_factory() as session:
        latest = dict(
            session.execute(
                select(SocialMetric.account_key, func.max(SocialMetric.fetched_at)).group_by(
                    SocialMetric.account_key
                )
            ).all()
        )
    rows: list[MetricsRow] = []
    for acc in readable(svc.settings):
        last = last_results.get(acc.key)
        web_login = acc.network != "youtube"
        renew_date: str | None = None
        renew_soon = False
        if not web_login:
            if not (svc.settings.secrets_dir / YOUTUBE_TOKEN_FILE).exists():
                state = "not_connected"
            elif last is not None and last.status == "reconnect":
                state = "reconnect"
            else:
                state = "connected"
            username = svc.settings.handle.lstrip("@") or None
        else:
            token = load_token(svc.settings.secrets_dir, acc.key)
            if token is None:
                state = "not_connected"
            elif token.revoked_at is not None or (
                token.expires_at is not None and token.expires_at <= now
            ):
                state = "reconnect"
            else:
                state = "connected"
            username = token.username if token is not None else None
            renewal = token_renewal(token, now, tz)
            if renewal is not None:
                renew_date = renewal.date
                renew_soon = renewal.due
        failure_label = (
            _FAILURE_LABELS.get(last.status)
            if state in ("connected", "reconnect") and last is not None
            else None
        )
        fetched = latest.get(acc.key)
        last_reading = fetched.astimezone(tz).date().isoformat() if fetched is not None else None
        rows.append(
            MetricsRow(
                key=acc.key,
                network=acc.network,
                network_label=_NETWORK_LABELS.get(acc.network, acc.network.capitalize()),
                state=state,
                username=username,
                last_reading=last_reading,
                failure=failure_label,
                failure_detail=last.detail if failure_label and last is not None else "",
                failure_date=(
                    last.at.astimezone(tz).date().isoformat()
                    if failure_label and last is not None
                    else None
                ),
                renew_by=renew_date,
                renew_soon=renew_soon,
                web_login=web_login,
            )
        )
    return rows


def _art_account_rows(svc) -> list[ArtAccountRow]:
    tz = tz_of(svc)
    now = svc.clock()
    rows: list[ArtAccountRow] = []
    for acc in art_registry(svc.settings):
        token = load_art_token(svc.settings.secrets_dir, acc.key)
        renew_date: str | None = None
        renew_soon = False
        if token is None:
            state = "not_connected"
        elif not art_token_usable(acc, token):
            state = "reconnect"
        else:
            state = "connected"
            renewal = token_renewal(token, now, tz)
            if renewal is not None:
                renew_date = renewal.date
                renew_soon = renewal.due
        rows.append(
            ArtAccountRow(
                key=acc.key,
                state=state,
                page_name=token.page_name if state == "connected" and token else None,
                ig_username=token.ig_username if state == "connected" and token else None,
                renew_by=renew_date,
                renew_soon=renew_soon,
            )
        )
    return rows


@router.get("/status")
def status_page(request: Request):
    from bscode_studio.web.routes.today import IDEA_LOW, usable_ideas

    svc = svc_of(request)
    checks_ctx = _status_checks_ctx(request)
    usable = usable_ideas(svc)
    meta, tiktok = _tokens(svc)
    metrics_rows = _metrics_rows(svc)
    art_rows = _art_account_rows(svc)
    connected_key = request.query_params.get("metrics")
    metrics_flash = (
        f"Cuenta {connected_key} conectada."
        if connected_key and any(r.key == connected_key for r in metrics_rows)
        else None
    )
    art_param = request.query_params.get("art")
    art_flash: str | None = None
    art_flash_warn = False
    if art_rows:
        if art_param == "ok":
            art_flash = "Permiso guardado."
        elif art_param == "partial":
            missing_art = [r.key for r in art_rows if r.state != "connected"]
            if missing_art:
                art_flash = (
                    f"Permiso guardado. Falta: {', '.join(missing_art)}. "
                    "Vuelve a autorizar y marca su página."
                )
                art_flash_warn = True
            else:
                art_flash = "Permiso guardado."
    tiktok_flash = "TikTok conectado." if request.query_params.get("tiktok") == "ok" else None
    meta_renewal = token_renewal(meta, svc.clock(), tz_of(svc))
    return render(
        request,
        "status.html",
        nav="status",
        networks=_network_rows(svc, meta, tiktok),
        **ai_plan_ctx(svc),
        metrics=metrics_rows,
        metrics_flash=metrics_flash,
        art_accounts=art_rows,
        art_flash=art_flash,
        art_flash_warn=art_flash_warn,
        meta_connected=meta is not None and meta.revoked_at is None,
        meta_revoked=meta is not None and meta.revoked_at is not None,
        meta_page=meta.page_name if meta else None,
        meta_ig=meta.ig_username if meta else None,
        meta_renewal=meta_renewal,
        tiktok_connected=tiktok is not None and tiktok.revoked_at is None,
        tiktok_revoked=tiktok is not None and tiktok.revoked_at is not None,
        tiktok_flash=tiktok_flash,
        quota=quota_today(svc),
        quota_daily=QUOTA_DAILY,
        usable=usable,
        idea_low=usable is not None and usable < IDEA_LOW,
        timezone=svc.settings.timezone,
        **checks_ctx,
    )
