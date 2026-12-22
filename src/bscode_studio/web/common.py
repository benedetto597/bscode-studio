"""Shared panel helpers: templates, local-time conversion, view models, final texts."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from bscode_studio.db.models import Draft, Event, Job, PlatformText, Publication
from bscode_studio.domain.enums import DraftState, JobStatus, Platform, PubStatus
from bscode_studio.domain.states import can_regenerate
from bscode_studio.jobs.queue import JobQueue
from bscode_studio.metadata.build import build_caption, build_youtube
from bscode_studio.pipeline.services import FINAL, PREVIEW, THUMB, Services, load_storyboard
from bscode_studio.storyboard.schema import PlatformTextDraft, Storyboard

WEB_DIR = Path(__file__).resolve().parent
PAST_GRACE_SECONDS = 300  # a schedule this far in the past is still accepted
templates = Jinja2Templates(directory=WEB_DIR / "templates")

PLATFORM_LABELS = {
    Platform.youtube: "YouTube",
    Platform.instagram: "Instagram",
    Platform.facebook: "Facebook",
    Platform.tiktok: "TikTok",
}
DRAFT_STATE_LABELS = {
    DraftState.authoring: "Escribiendo guion",
    DraftState.awaiting_voice: "Falta tu voz",
    DraftState.processing_voice: "Procesando voz",
    DraftState.ready_for_review: "Listo para revisar",
    DraftState.approved: "Aprobado",
    DraftState.rejected: "Descartado",
    DraftState.failed: "Con error",
}
DRAFT_STATE_GLYPHS = {
    DraftState.authoring: "◌",
    DraftState.awaiting_voice: "◉",
    DraftState.processing_voice: "◌",
    DraftState.ready_for_review: "◆",
    DraftState.approved: "✓",
    DraftState.rejected: "✕",
    DraftState.failed: "⚠",
}
PUB_LABELS = {
    PubStatus.pending: "En cola",
    PubStatus.scheduled: "Programado",
    PubStatus.publishing: "Publicando",
    PubStatus.published: "Publicado",
    PubStatus.rejected: "Rechazado",
    PubStatus.failed: "Falló",
    PubStatus.manual: "Publicar a mano",
}
PUB_GLYPHS = {
    PubStatus.pending: "◌",
    PubStatus.scheduled: "◷",
    PubStatus.publishing: "◌",
    PubStatus.published: "✓",
    PubStatus.rejected: "✕",
    PubStatus.failed: "⚠",
    PubStatus.manual: "▸",
}
JOB_LABELS = {
    "voice": "Procesando tu voz y renderizando el video",
    "rerender": "Renderizando con los cortes nuevos",
    "approve": "Programando la publicación",
    "retry": "Reintentando la publicación",
    "regenerate": "Escribiendo un guion nuevo",
    "duplicate": "Creando un borrador nuevo",
    "terminal": "Dibujando la referencia en la terminal",
}
_DAYS = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")
_MONTHS = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")


def svc_of(request: Request) -> Services:
    return request.app.state.svc


def queue_of(request: Request) -> JobQueue:
    return request.app.state.queue


def io_queue_of(request: Request) -> JobQueue:
    return request.app.state.io_queue


def render(
    request: Request, name: str, status_code: int = 200, headers: dict | None = None, **ctx: Any
) -> HTMLResponse:
    return templates.TemplateResponse(
        request, name, {"request": request, **ctx}, status_code=status_code, headers=headers
    )


def flash(request: Request, message: str, status_code: int = 200, kind: str = "error"):
    """Short message; HTMX shows it in the bottom toast instead of the request's target."""
    headers = {"HX-Retarget": "#toast", "HX-Reswap": "innerHTML"}
    return render(
        request, "partials/flash.html", status_code, headers=headers, message=message, kind=kind
    )


# --- time ----------------------------------------------------------------------------------


def tz_of(svc: Services) -> ZoneInfo:
    return ZoneInfo(svc.settings.timezone)


def parse_local(value: str, tz: ZoneInfo) -> datetime:
    """``YYYY-MM-DDTHH:MM`` in the panel timezone -> aware UTC. Raises ValueError."""
    dt = datetime.fromisoformat(value.strip())
    if dt.tzinfo is not None:
        raise ValueError("expected a local date and time without offset")
    return dt.replace(tzinfo=tz).astimezone(UTC)


def fmt_local(dt: datetime | None, tz: ZoneInfo) -> str:
    if dt is None:
        return ""
    loc = dt.astimezone(tz)
    return f"{_DAYS[loc.weekday()]} {loc.day} {_MONTHS[loc.month - 1]}, {loc:%H:%M}"


def input_local(dt: datetime, tz: ZoneInfo) -> str:
    return dt.astimezone(tz).strftime("%Y-%m-%dT%H:%M")


def default_slot(svc: Services, platform: Platform, now: datetime) -> datetime:
    """Next default publish time for the platform (today if still 30 min away, else tomorrow)."""
    tz = tz_of(svc)
    hh, mm = (
        int(x) for x in svc.settings.schedule_defaults.get(platform.value, "18:00").split(":")
    )
    local_now = now.astimezone(tz)
    slot = datetime.combine(local_now.date(), time(hh, mm), tzinfo=tz)
    if slot < local_now + timedelta(minutes=30):
        slot += timedelta(days=1)
    return slot.astimezone(UTC)


# --- drafts --------------------------------------------------------------------------------


def storyboard_of(draft: Draft) -> Storyboard | None:
    try:
        return load_storyboard(draft.storyboard_json) if draft.storyboard_json else None
    except ValueError:
        return None


def idea_title(session: Session, draft: Draft) -> str:
    ev = session.scalars(
        select(Event).where(Event.draft_id == draft.id, Event.type == "idea").order_by(Event.id)
    ).first()
    return (ev.payload.get("title_hint") if ev else None) or "Borrador sin título"


def draft_title(session: Session, draft: Draft, sb: Storyboard | None) -> str:
    return sb.title_es if sb is not None else idea_title(session, draft)


def alignment_of(draft: Draft) -> dict | None:
    if not draft.alignment_json:
        return None
    try:
        return json.loads(draft.alignment_json)
    except ValueError:
        return None


def duration_of(draft: Draft, sb: Storyboard | None) -> float | None:
    al = alignment_of(draft)
    if al and al.get("beats"):
        return float(al["beats"][-1]["end"])
    if sb is not None:
        return sum(b.est_seconds for b in sb.beats)
    return None


def media_names(svc: Services, draft_id: str) -> dict[str, bool]:
    mdir = svc.media_dir(draft_id)
    return {n: (mdir / n).is_file() for n in (FINAL, PREVIEW, THUMB)}


def video_frozen(pubs: list[Publication]) -> bool:
    """Same rule as the voice pipeline: no new take/render once a platform used the video."""
    return not can_regenerate(PubStatus(p.status) for p in pubs) or any(
        PubStatus(p.status) in (PubStatus.pending, PubStatus.publishing) or p.external_id
        for p in pubs
    )


def regenerate_blocked(pubs: list[Publication]) -> bool:
    return not can_regenerate(PubStatus(p.status) for p in pubs) or any(p.external_id for p in pubs)


def pubs_of(session: Session, draft_id: str) -> list[Publication]:
    return list(session.scalars(select(Publication).where(Publication.draft_id == draft_id)))


PROCESSING_STATES = (DraftState.authoring, DraftState.processing_voice)
ACTIVE_JOB_STATUSES = (JobStatus.queued, JobStatus.running)


def has_processing(session: Session) -> bool:
    """True while any draft is processing or any job is queued/running."""
    busy_draft = session.scalars(
        select(Draft.id).where(Draft.state.in_(PROCESSING_STATES)).limit(1)
    ).first()
    if busy_draft is not None:
        return True
    busy_job = session.scalars(
        select(Job.id).where(Job.status.in_(ACTIVE_JOB_STATUSES)).limit(1)
    ).first()
    return busy_job is not None


def draft_is_processing(session: Session, draft: Draft) -> bool:
    """True while this specific draft is processing or has a queued/running job."""
    if DraftState(draft.state) in PROCESSING_STATES:
        return True
    return (
        session.scalars(
            select(Job.id)
            .where(Job.draft_id == draft.id, Job.status.in_(ACTIVE_JOB_STATUSES))
            .limit(1)
        ).first()
        is not None
    )


# --- final texts ---------------------------------------------------------------------------


def texts_of(row: PlatformText | None) -> PlatformTextDraft:
    if row is None:
        return PlatformTextDraft.model_construct(
            title_es="", title_en="", body_es="", body_en="", hashtags=[]
        )
    return PlatformTextDraft.model_construct(
        title_es=row.title_es or "",
        title_en=row.title_en or "",
        body_es=row.body_es or "",
        body_en=row.body_en or "",
        hashtags=list(row.hashtags or []),
    )


@dataclass
class FinalText:
    """What gets posted: a caption, or YouTube title + description (ES and EN)."""

    caption: str = ""
    yt_title_es: str = ""
    yt_desc_es: str = ""
    yt_title_en: str = ""
    yt_desc_en: str = ""
    tags: list[str] = field(default_factory=list)

    @property
    def plain(self) -> str:
        if self.caption:
            return self.caption
        return f"{self.yt_title_es}\n\n{self.yt_desc_es}"


def repo_url_of(svc: Services, draft: Draft) -> str:
    return draft.repo_url or svc.settings.default_repo_url


def final_text(
    svc: Services, draft: Draft, platform: Platform, texts: PlatformTextDraft
) -> FinalText:
    repo, handle = repo_url_of(svc, draft), svc.settings.handle
    if platform is Platform.youtube:
        sb = storyboard_of(draft)
        meta = build_youtube(texts, repo, handle, draft.synthetic_voice, sb.keywords if sb else ())
        return FinalText(
            yt_title_es=meta.title_es,
            yt_desc_es=meta.description_es,
            yt_title_en=meta.title_en,
            yt_desc_en=meta.description_en,
            tags=meta.tags,
        )
    return FinalText(caption=build_caption(platform, texts, repo, handle, draft.synthetic_voice))


def fixed_lengths(svc: Services, draft: Draft, platform: Platform) -> dict[str, int]:
    """Characters the builders add around Edgar's text (JS counters add them back)."""
    empty = PlatformTextDraft.model_construct(
        title_es="", title_en="", body_es="", body_en="", hashtags=[]
    )
    ft = final_text(svc, draft, platform, empty)
    if platform is Platform.youtube:
        return {"desc_es": len(ft.yt_desc_es), "desc_en": len(ft.yt_desc_en)}
    return {"caption": len(ft.caption)}


def normalize_hashtags(raw: str) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for token in raw.replace(",", " ").split():
        tag = "#" + token.lstrip("#")
        if len(tag) > 1 and tag.lower() not in seen:
            seen.add(tag.lower())
            out.append(tag)
    return out


# --- publications --------------------------------------------------------------------------


@dataclass
class PubView:
    id: str
    draft_id: str
    platform: Platform
    label: str
    status: PubStatus
    status_label: str
    status_glyph: str
    title: str
    when: str
    when_input: str
    url: str | None
    error: str | None
    adapter: str
    can_reschedule: bool
    can_retry: bool
    can_mark: bool
    has_final: bool
    caption: str
    overdue: bool = False
    inbox: bool = False  # sent to the TikTok inbox: the creator posts it from the app


TIKTOK_INBOX_LABEL = "En tu bandeja de TikTok: ábrelo y publícalo"


def in_tiktok_inbox(pub: Publication) -> bool:
    return (
        Platform(pub.platform) is Platform.tiktok
        and PubStatus(pub.status) is PubStatus.manual
        and (pub.external_id or "").startswith("ttp:")
    )


def pub_view(svc: Services, session: Session, pub: Publication, draft: Draft) -> PubView:
    tz = tz_of(svc)
    status = PubStatus(pub.status)
    platform = Platform(pub.platform)
    sb = storyboard_of(draft)
    row = session.get(PlatformText, (draft.id, platform))
    when = pub.published_at if status is PubStatus.published else pub.scheduled_at
    inbox = in_tiktok_inbox(pub)
    reschedulable = (not inbox and status in (PubStatus.pending, PubStatus.manual)) or (
        status in (PubStatus.scheduled, PubStatus.failed) and not pub.external_id
    )
    return PubView(
        id=pub.id,
        draft_id=draft.id,
        platform=platform,
        label=PLATFORM_LABELS[platform],
        status=status,
        status_label=TIKTOK_INBOX_LABEL if inbox else PUB_LABELS[status],
        status_glyph="▸" if inbox else PUB_GLYPHS[status],
        title=draft_title(session, draft, sb),
        when=fmt_local(when, tz),
        when_input=input_local(pub.scheduled_at, tz) if pub.scheduled_at else "",
        url=pub.url,
        error=pub.last_error,
        adapter=pub.adapter or "",
        can_reschedule=reschedulable,
        can_retry=status is PubStatus.failed,
        can_mark=status is PubStatus.manual,
        has_final=(svc.media_dir(draft.id) / FINAL).is_file(),
        caption=final_text(svc, draft, platform, texts_of(row)).plain
        if status is PubStatus.manual
        else "",
        inbox=inbox,
        overdue=status is PubStatus.manual
        and not inbox
        and pub.scheduled_at is not None
        and pub.scheduled_at <= svc.clock(),
    )
