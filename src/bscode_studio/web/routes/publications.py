"""Publications log: one card per video, reschedule, retry, manual package, mark published."""

from __future__ import annotations

import logging
import os
import tempfile
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import FileResponse
from sqlalchemy import select
from starlette.background import BackgroundTask

from bscode_studio.db.models import Draft, PlatformText, Publication
from bscode_studio.domain.enums import DraftState, Platform, PubStatus
from bscode_studio.domain.states import InvalidTransition
from bscode_studio.pipeline import approval
from bscode_studio.pipeline.platforms import paused_platforms
from bscode_studio.pipeline.services import FINAL, THUMB, Services
from bscode_studio.web.common import (
    PAST_GRACE_SECONDS,
    PLATFORM_LABELS,
    PUB_GLYPHS,
    PUB_LABELS,
    PubView,
    final_text,
    flash,
    fmt_local,
    idea_titles_map,
    in_tiktok_inbox,
    io_queue_of,
    is_missing_platform,
    kind_label,
    media_names,
    parse_local,
    pub_view,
    render,
    storyboard_of,
    svc_of,
    texts_of,
    tz_of,
)
from bscode_studio.web.routes.status import job_response

log = logging.getLogger(__name__)
router = APIRouter()

ACTION_STATUSES = frozenset({PubStatus.manual, PubStatus.failed})
UPCOMING_STATUSES = frozenset({PubStatus.pending, PubStatus.scheduled, PubStatus.publishing})
FOLD_LIMIT = 10
_MIN_DT = datetime.min.replace(tzinfo=UTC)
_MAX_DT = datetime.max.replace(tzinfo=UTC)

SECTIONS = (
    ("action", "Te toca", "tone-orange", "esperan tu acción"),
    ("upcoming", "Programadas", "tone-blue", "en cola para salir"),
    ("done", "Publicadas", "tone-green", "ya están en vivo"),
)


@dataclass
class VideoNetRow:
    platform: Platform
    label: str
    interactive: bool
    pv: PubView | None = None
    status_label: str = ""
    status_glyph: str = ""
    tone: str = "muted"
    when: str = ""
    url: str | None = None
    add_url: str | None = None
    is_published: bool = False


@dataclass
class VideoPubCard:
    id: str
    title: str
    kind: str
    thumb: bool
    rows: list[VideoNetRow]


@dataclass
class PubSection:
    key: str
    label: str
    tone: str
    sub: str
    total: int
    shown: list[VideoPubCard]
    rest: list[VideoPubCard]


def _row(request: Request, pub_id: str, status_code: int = 200, **extra):
    svc = svc_of(request)
    with svc.session_factory() as session:
        pub = session.get(Publication, pub_id)
        if pub is None:
            raise HTTPException(404)
        view = pub_view(svc, session, pub, session.get(Draft, pub.draft_id))
    return render(request, "partials/pub_row.html", status_code, pv=view, **extra)


def _clean_falta(svc: Services, raw: str | None) -> Platform | None:
    if not raw:
        return None
    try:
        plat = Platform(raw.strip().lower())
    except ValueError:
        return None
    return plat if plat in svc.publishers else None


def _compact_row(
    platform: Platform,
    pub: Publication | None,
    *,
    draft_id: str,
    paused: frozenset[Platform],
    falta_platform: Platform | None,
    tz,
) -> VideoNetRow:
    label = PLATFORM_LABELS[platform]
    if pub is None:
        if platform in paused:
            return VideoNetRow(
                platform=platform,
                label=label,
                interactive=False,
                status_label="En pausa",
                status_glyph="–",
                tone="muted",
                add_url=f"/drafts/{draft_id}?paso=publicar" if falta_platform is platform else None,
            )
        return VideoNetRow(
            platform=platform,
            label=label,
            interactive=False,
            status_label="Falta",
            status_glyph="○",
            tone="warn",
            add_url=f"/drafts/{draft_id}?paso=publicar",
        )
    st = PubStatus(pub.status)
    if st is PubStatus.rejected:
        return VideoNetRow(
            platform=platform,
            label=label,
            interactive=False,
            status_label="No se publica",
            status_glyph="✕",
            tone="muted",
        )
    if st is PubStatus.published:
        return VideoNetRow(
            platform=platform,
            label=label,
            interactive=False,
            status_label=PUB_LABELS[st],
            status_glyph=PUB_GLYPHS[st],
            tone="ok",
            when=fmt_local(pub.published_at, tz),
            url=pub.url,
            is_published=True,
        )
    inbox = in_tiktok_inbox(pub)
    tone = (
        "ok"
        if st is PubStatus.scheduled
        else ("accent" if st in (PubStatus.pending, PubStatus.publishing) else "warn")
    )
    return VideoNetRow(
        platform=platform,
        label=label,
        interactive=False,
        status_label="En bandeja" if inbox else PUB_LABELS[st],
        status_glyph="▸" if inbox else PUB_GLYPHS[st],
        tone=tone,
        when=fmt_local(pub.scheduled_at, tz),
        url=pub.url,
    )


def _video_section(pubs: list[Publication]) -> tuple[str, datetime]:
    live_pubs = [p for p in pubs if PubStatus(p.status) is not PubStatus.rejected]
    action = [p for p in live_pubs if PubStatus(p.status) in ACTION_STATUSES]
    if action:
        key_dt = min((p.scheduled_at or p.created_at or _MAX_DT) for p in action)
        return "action", key_dt
    upcoming = [p for p in live_pubs if PubStatus(p.status) in UPCOMING_STATUSES]
    if upcoming:
        key_dt = min((p.scheduled_at or p.created_at or _MAX_DT) for p in upcoming)
        return "upcoming", key_dt
    key_dt = max((p.published_at or p.scheduled_at or p.created_at or _MIN_DT) for p in live_pubs)
    return "done", key_dt


@router.get("/publications")
def publications(request: Request, falta: str | None = None):
    svc = svc_of(request)
    falta_platform = _clean_falta(svc, falta)
    paused = paused_platforms(svc)
    enabled = set(svc.publishers)
    tz = tz_of(svc)

    with svc.session_factory() as session:
        draft_ids = list(
            session.scalars(
                select(Publication.draft_id)
                .where(Publication.status != PubStatus.rejected)
                .distinct()
            )
        )
        drafts = (
            list(
                session.scalars(
                    select(Draft).where(Draft.id.in_(draft_ids), Draft.state != DraftState.rejected)
                )
            )
            if draft_ids
            else []
        )
        valid_ids = [d.id for d in drafts]
        pubs_by_draft: dict[str, list[Publication]] = {did: [] for did in valid_ids}
        if valid_ids:
            for pub in session.scalars(
                select(Publication).where(Publication.draft_id.in_(valid_ids))
            ):
                pubs_by_draft[pub.draft_id].append(pub)

        selected: list[Draft] = []
        for d in drafts:
            pubs = pubs_by_draft[d.id]
            pub_map = {Platform(p.platform): PubStatus(p.status) for p in pubs}
            if falta_platform is not None:
                if not is_missing_platform(d.state, pub_map, falta_platform):
                    continue
            selected.append(d)

        texts_by_key: dict[tuple[str, Platform], PlatformText] = {}
        if falta_platform is None:
            manual_draft_ids = [
                d.id
                for d in selected
                if any(PubStatus(p.status) is PubStatus.manual for p in pubs_by_draft[d.id])
            ]
            if manual_draft_ids:
                for row in session.scalars(
                    select(PlatformText).where(PlatformText.draft_id.in_(manual_draft_ids))
                ):
                    texts_by_key[(row.draft_id, Platform(row.platform))] = row

        no_sb = [d.id for d in selected if not d.storyboard_json or d.storyboard_json == "{}"]
        titles = idea_titles_map(session, no_sb)
        plat_order = (
            [falta_platform, *(p for p in Platform if p is not falta_platform)]
            if falta_platform is not None
            else list(Platform)
        )

        built: list[tuple[Draft, list[Publication], VideoPubCard]] = []
        for d in selected:
            pubs = pubs_by_draft[d.id]
            sb = storyboard_of(d)
            title = sb.title_es if sb is not None else titles.get(d.id, "Borrador sin título")
            by_plat = {Platform(p.platform): p for p in pubs}
            rows: list[VideoNetRow] = []
            for p in plat_order:
                if p not in enabled and p not in by_plat:
                    continue
                pub = by_plat.get(p)
                if (
                    falta_platform is None
                    and pub is not None
                    and PubStatus(pub.status) is not PubStatus.rejected
                ):
                    pv = pub_view(
                        svc,
                        session,
                        pub,
                        d,
                        sb=sb,
                        title=title,
                        text_row=texts_by_key.get((d.id, p)),
                        load_text=False,
                    )
                    if pv.can_mark or pv.can_retry or pv.can_reschedule:
                        rows.append(
                            VideoNetRow(
                                platform=p,
                                label=PLATFORM_LABELS[p],
                                interactive=True,
                                pv=pv,
                            )
                        )
                        continue
                rows.append(
                    _compact_row(
                        p,
                        pub,
                        draft_id=d.id,
                        paused=paused,
                        falta_platform=falta_platform,
                        tz=tz,
                    )
                )
            card = VideoPubCard(
                id=d.id,
                title=title,
                kind=kind_label(d.content_line),
                thumb=media_names(svc, d.id)["thumb.png"],
                rows=rows,
            )
            built.append((d, pubs, card))

    if falta_platform is not None:
        built.sort(key=lambda item: item[0].created_at or _MIN_DT, reverse=True)
        cards = [card for _, _, card in built]
        return render(
            request,
            "publications.html",
            nav="publications",
            falta_platform=falta_platform.value,
            falta_label=PLATFORM_LABELS[falta_platform],
            falta_paused=falta_platform in paused,
            falta_shown=cards[:FOLD_LIMIT],
            falta_rest=cards[FOLD_LIMIT:],
            falta_total=len(cards),
            sections=[],
        )

    grouped: dict[str, list[tuple[datetime, VideoPubCard]]] = defaultdict(list)
    for _, pubs, card in built:
        sec_key, sort_dt = _video_section(pubs)
        grouped[sec_key].append((sort_dt, card))

    sections: list[PubSection] = []
    for key, label, tone, sub in SECTIONS:
        entries = grouped.get(key, [])
        if not entries:
            continue
        entries.sort(key=lambda item: item[0], reverse=(key == "done"))
        cards = [card for _, card in entries]
        sections.append(
            PubSection(
                key=key,
                label=label,
                tone=tone,
                sub=sub,
                total=len(cards),
                shown=cards[:FOLD_LIMIT],
                rest=cards[FOLD_LIMIT:],
            )
        )

    return render(
        request,
        "publications.html",
        nav="publications",
        falta_platform=None,
        sections=sections,
    )


@router.post("/publications/{pub_id}/reschedule")
def reschedule(request: Request, pub_id: str, scheduled_at: str = Form(...)):
    svc = svc_of(request)
    try:
        when = parse_local(scheduled_at, tz_of(svc))
    except ValueError:
        return _row(
            request, pub_id, 422, error="Fecha u hora inválida.", error_field="scheduled_at"
        )
    if (svc.clock() - when).total_seconds() > PAST_GRACE_SECONDS:
        return _row(
            request,
            pub_id,
            422,
            error="Esa hora ya pasó: elige una futura.",
            error_field="scheduled_at",
        )
    try:
        approval.reschedule(svc, pub_id, when)
    except KeyError:
        raise HTTPException(404) from None
    except InvalidTransition as exc:
        return _row(request, pub_id, 409, error=str(exc), error_field="scheduled_at")
    return _row(request, pub_id, saved="Reprogramada.")


@router.post("/publications/{pub_id}/retry")
def retry(request: Request, pub_id: str):
    svc = svc_of(request)
    with svc.session_factory() as session:
        pub = session.get(Publication, pub_id)
        if pub is None:
            raise HTTPException(404)
        status, draft_id = PubStatus(pub.status), pub.draft_id
    if status is not PubStatus.failed:
        return _row(request, pub_id, 409, error="Solo se reintenta una publicación fallida.")
    job_id = io_queue_of(request).submit(
        "retry", draft_id, lambda: approval.retry_publication(svc, pub_id, svc.clock())
    )
    request.app.state.job_meta[job_id] = {"url": f"/publications/{pub_id}/retry", "vals": None}
    return job_response(request, job_id, 202)


@router.post("/publications/{pub_id}/mark-published")
def mark_published(request: Request, pub_id: str, url: str = Form("")):
    url = url.strip()
    if not url.startswith(("https://", "http://")) or len(url) > 500:
        return _row(
            request, pub_id, 422, error="Pega el enlace completo (https://…).", error_field="url"
        )
    try:
        approval.mark_manual_published(svc_of(request), pub_id, url)
    except KeyError:
        raise HTTPException(404) from None
    except InvalidTransition as exc:
        return _row(request, pub_id, 409, error=str(exc), error_field="url")
    return _row(request, pub_id, saved="Marcada como publicada.")


@router.get("/publications/{pub_id}/package")
def package(request: Request, pub_id: str):
    svc = svc_of(request)
    with svc.session_factory() as session:
        pub = session.get(Publication, pub_id)
        if pub is None:
            raise HTTPException(404)
        draft = session.get(Draft, pub.draft_id)
        platform = Platform(pub.platform)
        text = final_text(
            svc, draft, platform, texts_of(session.get(PlatformText, (draft.id, platform)))
        ).plain
        sb = storyboard_of(draft)
        slug = sb.example.slug if sb and sb.example else draft.id[:8]
    mdir = svc.media_dir(draft.id)
    if not (mdir / FINAL).is_file():
        return flash(request, "Falta el video final.", 404)
    fd, tmp = tempfile.mkstemp(suffix=".zip")
    os.close(fd)
    try:
        with zipfile.ZipFile(tmp, "w") as zf:
            zf.write(mdir / FINAL, "final.mp4", compress_type=zipfile.ZIP_STORED)
            if (mdir / THUMB).is_file():
                zf.write(mdir / THUMB, "thumb.png", compress_type=zipfile.ZIP_STORED)
            zf.writestr("caption.txt", text, compress_type=zipfile.ZIP_DEFLATED)
    except Exception:
        log.exception("could not build the package for %s", pub_id)
        os.unlink(tmp)
        return flash(request, "No se pudo armar el paquete (revisa el espacio en disco).", 500)
    return FileResponse(
        tmp,
        media_type="application/zip",
        filename=f"{slug}-{platform.value}.zip",
        background=BackgroundTask(os.unlink, tmp),
    )
