"""Shared panel helpers: templates, local-time conversion, view models, final texts."""

from __future__ import annotations

import hashlib
import json
import stat
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from bscode_studio.art.accounts import art_registry, load_art_token
from bscode_studio.db.models import Draft, Event, Job, PlatformText, Publication
from bscode_studio.domain.enums import DraftState, JobStatus, Platform, PubStatus
from bscode_studio.domain.states import can_regenerate
from bscode_studio.jobs.queue import JobQueue
from bscode_studio.metadata.build import build_caption, build_youtube
from bscode_studio.metrics.accounts import AccountToken, load_token, registry
from bscode_studio.metrics.renewal import renew_by, renewal_due
from bscode_studio.pipeline.board import Bucket, Placement
from bscode_studio.pipeline.services import FINAL, PREVIEW, THUMB, Services, load_storyboard
from bscode_studio.publish.meta_auth import MetaToken, load_meta_token
from bscode_studio.publish.youtube_auth import AuthMissing
from bscode_studio.storyboard.schema import PlatformTextDraft, Storyboard

WEB_DIR = Path(__file__).resolve().parent
STATIC_DIR = WEB_DIR / "static"
PAST_GRACE_SECONDS = 300  # a schedule this far in the past is still accepted
templates = Jinja2Templates(directory=WEB_DIR / "templates")
_STATIC_DIGESTS: dict[Path, tuple[int, int, str]] = {}


def static_url(name: str) -> str:
    """Return ``/static/{name}?v={digest}`` using a cached 10-hex SHA-256 prefix."""
    path = STATIC_DIR / name
    st = path.stat()
    if not stat.S_ISREG(st.st_mode):
        raise FileNotFoundError(path)
    cached = _STATIC_DIGESTS.get(path)
    if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        digest = cached[2]
    else:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()[:10]
        _STATIC_DIGESTS[path] = (st.st_mtime_ns, st.st_size, digest)
    return f"/static/{name}?v={digest}"


templates.env.globals["static_url"] = static_url

PLATFORM_LABELS = {
    Platform.youtube: "YouTube",
    Platform.instagram: "Instagram",
    Platform.facebook: "Facebook",
    Platform.tiktok: "TikTok",
}
PLATFORM_SHORT = {
    Platform.youtube: "YT",
    Platform.instagram: "IG",
    Platform.facebook: "FB",
    Platform.tiktok: "TT",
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
    "publish": "Programando en tus redes",
    "retry": "Reintentando la publicación",
    "regenerate": "Escribiendo un guion nuevo",
    "duplicate": "Creando un borrador nuevo",
    "terminal": "Dibujando la referencia en la terminal",
    "ai_draft": "Escribiendo el guion y creando las imágenes",
    "visual": "Cambiando la imagen de la escena",
    "art": "Preparando una publicación de arte",
}
_DAYS = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")
_MONTHS = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")


def svc_of(request: Request) -> Services:
    return request.app.state.svc


def queue_of(request: Request) -> JobQueue:
    return request.app.state.queue


def io_queue_of(request: Request) -> JobQueue:
    return request.app.state.io_queue


def _current_next(request: Request) -> str:
    path = request.url.path or "/"
    if request.url.query:
        path = f"{path}?{request.url.query}"
    return quote(path, safe="/")


def render(
    request: Request, name: str, status_code: int = 200, headers: dict | None = None, **ctx: Any
) -> HTMLResponse:
    base_ctx = {
        "request": request,
        "panel_locked": getattr(request.state, "panel_locked", False),
        "pin_enabled": getattr(request.state, "pin_enabled", False),
        "unlock_next": _current_next(request),
        "has_art": bool(svc_of(request).settings.art_accounts),
    }
    base_ctx.update(ctx)
    return templates.TemplateResponse(
        request, name, base_ctx, status_code=status_code, headers=headers
    )


def flash(
    request: Request,
    message: str,
    status_code: int = 200,
    kind: str = "error",
    *,
    link_href: str | None = None,
    link_text: str | None = None,
    link_blank: bool = False,
):
    """Short message; HTMX shows it in the bottom toast instead of the request's target."""
    headers = {"HX-Retarget": "#toast", "HX-Reswap": "innerHTML"}
    return render(
        request,
        "partials/flash.html",
        status_code,
        headers=headers,
        message=message,
        kind=kind,
        link_href=link_href,
        link_text=link_text,
        link_blank=link_blank,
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


def pub_view(
    svc: Services,
    session: Session,
    pub: Publication,
    draft: Draft,
    *,
    sb: Storyboard | None = None,
    title: str | None = None,
    text_row: PlatformText | None = None,
    load_text: bool = True,
) -> PubView:
    tz = tz_of(svc)
    status = PubStatus(pub.status)
    platform = Platform(pub.platform)
    if title is None:
        if sb is None:
            sb = storyboard_of(draft)
        title = draft_title(session, draft, sb)
    row = text_row
    if row is None and load_text and status is PubStatus.manual:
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
        title=title,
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


# --- board / cards / network summaries -----------------------------------------------------


def kind_slug(content_line: str | None) -> str:
    """Filter slug for a draft's content line: 'lyrics', 'arte', or 'shorts'."""
    if content_line == "lyrics":
        return "lyrics"
    if content_line == "terminal":
        return "arte"
    return "shorts"


def kind_label(content_line: str | None) -> str:
    """Human-readable Spanish kind label for a draft's content line."""
    if content_line == "lyrics":
        return "Lyrics"
    if content_line == "terminal":
        return "Terminal"
    return "Short"


def join_es(items: Sequence[str]) -> str:
    """Join Spanish labels with commas and 'y' (or 'e' before i/hi)."""
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    last = items[-1]
    conj = "e" if last.lower().startswith(("i", "hi")) else "y"
    return f"{', '.join(items[:-1])} {conj} {last}"


def missing_sentence(platforms: Sequence[Platform]) -> str:
    """'Falta TikTok' / 'Faltan Facebook y TikTok'."""
    if not platforms:
        return ""
    names = [PLATFORM_LABELS[p] for p in platforms]
    verb = "Falta" if len(names) == 1 else "Faltan"
    return f"{verb} {join_es(names)}"


def is_missing_platform(
    state: DraftState | str,
    pub_map: Mapping[Platform, PubStatus],
    platform: Platform,
) -> bool:
    """True when a non-rejected video has >=1 non-rejected publication and no row for platform."""
    if DraftState(state) is DraftState.rejected:
        return False
    if platform in pub_map:
        return False
    return any(s is not PubStatus.rejected for s in pub_map.values())


@dataclass(frozen=True)
class NetState:
    platform: Platform
    label: str
    short: str
    glyph: str
    tone: str
    state_text: str
    sentence: str


def network_state(
    platform: Platform,
    pub: Publication | None,
    paused: Collection[Platform],
) -> NetState:
    """Compact visual state + screen-reader sentence for one network on a draft."""
    label = PLATFORM_LABELS[platform]
    short = PLATFORM_SHORT[platform]
    if pub is not None:
        st = PubStatus(pub.status)
        if st is PubStatus.published:
            text, glyph, tone = "publicado", "✓", "ok"
        elif st is PubStatus.scheduled:
            text, glyph, tone = "programado", "◷", "ok"
        elif st is PubStatus.pending:
            text, glyph, tone = "en cola", "◌", "accent"
        elif st is PubStatus.publishing:
            text, glyph, tone = "publicando", "◌", "accent"
        elif st is PubStatus.manual:
            text = "en bandeja" if in_tiktok_inbox(pub) else "publicar a mano"
            glyph, tone = "▸", "warn"
        elif st is PubStatus.failed:
            text, glyph, tone = "falló", "⚠", "warn"
        else:
            text, glyph, tone = "no se publica", "✕", "muted"
    elif platform in paused:
        text, glyph, tone = "en pausa", "–", "muted"
    else:
        text, glyph, tone = "falta", "○", "warn"
    return NetState(
        platform=platform,
        label=label,
        short=short,
        glyph=glyph,
        tone=tone,
        state_text=text,
        sentence=f"{label}: {text}",
    )


def network_states(
    pubs: Sequence[Publication],
    paused: Collection[Platform],
) -> list[NetState]:
    """Four network states in Platform order, or empty list when no network is decided yet."""
    if not pubs:
        return []
    by_plat = {Platform(p.platform): p for p in pubs}
    return [network_state(p, by_plat.get(p), paused) for p in Platform]


def idea_titles_map(session: Session, draft_ids: Sequence[str]) -> dict[str, str]:
    """Batch-load idea title hints for drafts without storyboards (one query)."""
    if not draft_ids:
        return {}
    rows = session.scalars(
        select(Event).where(Event.draft_id.in_(draft_ids), Event.type == "idea").order_by(Event.id)
    )
    out: dict[str, str] = {}
    for ev in rows:
        if ev.draft_id and ev.draft_id not in out:
            hint = (ev.payload or {}).get("title_hint")
            if hint:
                out[ev.draft_id] = hint
    return out


@dataclass
class DraftCard:
    id: str
    title: str
    bucket: str
    kind: str
    status_label: str
    status_glyph: str
    status_tone: str
    duration: str
    thumb: bool
    action: str
    href: str = ""
    note: str = ""
    tip: str = ""  # what the learning says about recording it now
    networks: list[NetState] = field(default_factory=list)
    can_discard: bool = False
    can_delete: bool = False


_BUCKET_ACTIONS = {
    Bucket.review: "Revisar",
    Bucket.manual: "Publicar a mano",
    Bucket.missing: "Elegir redes",
    Bucket.voice: "Grabar voz",
    Bucket.processing: "Ver avance",
    Bucket.scheduled: "Ver",
    Bucket.failed: "Ver error",
    Bucket.done: "Ver",
}


def card_status(
    draft: Draft,
    pubs: Sequence[Publication],
    placement: Placement,
) -> tuple[str, str, str]:
    """Single status chip (label, glyph, tone) derived from placement."""
    b = placement.bucket
    state = DraftState(draft.state)
    if b is Bucket.review:
        return "Por revisar", "◆", "accent"
    if b is Bucket.manual:
        manual_pubs = [p for p in pubs if PubStatus(p.status) is PubStatus.manual]
        if manual_pubs and all(in_tiktok_inbox(p) for p in manual_pubs):
            return "En bandeja de TikTok", "▸", "warn"
        return "Publicar a mano", "▸", "warn"
    if b is Bucket.missing:
        return missing_sentence(placement.missing), "○", "warn"
    if b is Bucket.voice:
        return "Falta tu voz", "◉", "warn"
    if b is Bucket.processing:
        if draft.content_line in ("lyrics", "terminal"):
            return "Creando el video", "◌", "accent"
        if state is DraftState.authoring:
            return "Escribiendo guion", "◌", "accent"
        return "Procesando voz", "◌", "accent"
    if b is Bucket.scheduled:
        return "Programado", "◷", "ok"
    if b is Bucket.failed:
        failed_plats = [
            p
            for p in Platform
            if any(
                Platform(pub.platform) is p and PubStatus(pub.status) is PubStatus.failed
                for pub in pubs
            )
        ]
        if failed_plats:
            return f"Falló en {join_es([PLATFORM_LABELS[p] for p in failed_plats])}", "⚠", "warn"
        return "Con error", "⚠", "warn"
    return "Publicado", "✓", "ok"


def draft_error_text(raw: str | None) -> str:
    """Short Spanish summary of a draft or pipeline error for Hoy cards."""
    text = (raw or "").strip()
    if not text:
        return "Algo falló."
    low = text.lower()
    if "interrupted" in low:
        return "Se interrumpió porque el panel se reinició."
    if low.startswith("authoring failed"):
        return "No se pudo escribir el guion."
    if low.startswith("storing draft failed"):
        return "No se pudo guardar el borrador."
    if low.startswith("footage import failed"):
        return "No se pudo importar el video."
    if low.startswith("example push failed"):
        return "No se pudo subir el ejemplo."
    if "render" in low:
        return "Falló el render del video."
    if "voice" in low or "audio" in low:
        return "No se pudo procesar el audio."
    if "lrclib" in low or "lyrics" in low:
        return "No se encontró la letra de la canción."
    return "Algo falló."


def build_draft_card(
    svc: Services,
    draft: Draft,
    pubs: Sequence[Publication],
    placement: Placement,
    paused: Collection[Platform],
    *,
    idea_titles: Mapping[str, str],
    can_discard: bool = False,
    can_delete: bool = False,
) -> DraftCard:
    """Build a DraftCard; parses storyboard only for this shown draft."""
    sb = storyboard_of(draft)
    title = sb.title_es if sb is not None else idea_titles.get(draft.id, "Borrador sin título")
    secs = duration_of(draft, sb)
    label, glyph, tone = card_status(draft, pubs, placement)

    note = ""
    inbox = any(in_tiktok_inbox(p) for p in pubs)
    if inbox:
        other_manual = sum(PubStatus(p.status) is PubStatus.manual for p in pubs) - sum(
            in_tiktok_inbox(p) for p in pubs
        )
        note = (
            f"{other_manual} a mano, en tu bandeja de TikTok"
            if other_manual > 0
            else "En tu bandeja de TikTok"
        )
    elif placement.bucket is Bucket.failed:
        failed_err = next(
            (
                p.last_error
                for p in pubs
                if PubStatus(p.status) is PubStatus.failed and p.last_error
            ),
            None,
        )
        raw_err = draft.error or failed_err
        note = draft_error_text(raw_err) if raw_err else ""

    return DraftCard(
        id=draft.id,
        title=title,
        bucket=placement.bucket.value,
        kind=kind_label(draft.content_line),
        status_label=label,
        status_glyph=glyph,
        status_tone=tone,
        duration=f"{secs:.0f} s" if secs else "",
        thumb=media_names(svc, draft.id)["thumb.png"],
        action=_BUCKET_ACTIONS[placement.bucket],
        href=(
            f"/drafts/{draft.id}?paso=publicar"
            if placement.bucket in (Bucket.missing, Bucket.manual)
            else f"/drafts/{draft.id}"
        ),
        note=note,
        networks=network_states(pubs, paused),
        can_discard=can_discard,
        can_delete=can_delete,
    )


# --- Meta renewal --------------------------------------------------------------------------


@dataclass(frozen=True)
class MetaRenewal:
    date: str  # ISO local date (YYYY-MM-DD)
    due: bool
    past: bool


def _active_deadline(token: MetaToken | AccountToken | None) -> datetime | None:
    if token is None or token.revoked_at is not None:
        return None
    return renew_by(token)


def token_renewal(
    token: MetaToken | AccountToken | None, now: datetime, tz: ZoneInfo
) -> MetaRenewal | None:
    """Renewal date and warning state for one non-revoked Meta token."""
    deadline = _active_deadline(token)
    if deadline is None:
        return None
    return MetaRenewal(
        date=deadline.astimezone(tz).date().isoformat(),
        due=renewal_due(deadline, now),
        past=now >= deadline,
    )


def meta_renewal_notice(svc: Services) -> MetaRenewal | None:
    """Earliest non-revoked Meta token (publishing, art or metrics) due for renewal.

    Reads each token once; missing or damaged files are ignored and never raise.
    """
    try:
        publishing: MetaToken | None = load_meta_token(svc.settings.secrets_dir)
    except AuthMissing:
        publishing = None
    tokens: list[MetaToken | AccountToken | None] = [
        publishing,
        *(load_token(svc.settings.secrets_dir, acc.key) for acc in registry(svc.settings)),
        *(load_art_token(svc.settings.secrets_dir, acc.key) for acc in art_registry(svc.settings)),
    ]
    deadlines = [dl for tok in tokens if (dl := _active_deadline(tok)) is not None]
    if not deadlines:
        return None
    now = svc.clock()
    earliest = min(deadlines)
    if not renewal_due(earliest, now):
        return None
    return MetaRenewal(
        date=earliest.astimezone(tz_of(svc)).date().isoformat(),
        due=True,
        past=now >= earliest,
    )
