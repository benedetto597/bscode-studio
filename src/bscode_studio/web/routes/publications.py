"""Publications log: reschedule, retry, manual share package, mark as published."""

from __future__ import annotations

import logging
import os
import tempfile
import zipfile

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import FileResponse
from sqlalchemy import select
from starlette.background import BackgroundTask

from bscode_studio.db.models import Draft, PlatformText, Publication
from bscode_studio.domain.enums import Platform, PubStatus
from bscode_studio.domain.states import InvalidTransition
from bscode_studio.pipeline import approval
from bscode_studio.pipeline.services import FINAL, THUMB
from bscode_studio.web.common import (
    PAST_GRACE_SECONDS,
    final_text,
    flash,
    io_queue_of,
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

SECTIONS = (
    ("action", "Te toca", (PubStatus.manual, PubStatus.failed)),
    ("upcoming", "Programadas", (PubStatus.pending, PubStatus.scheduled, PubStatus.publishing)),
    ("done", "Publicadas", (PubStatus.published,)),
)
LIMIT = 150


def _row(request: Request, pub_id: str, status_code: int = 200, **extra):
    svc = svc_of(request)
    with svc.session_factory() as session:
        pub = session.get(Publication, pub_id)
        if pub is None:
            raise HTTPException(404)
        view = pub_view(svc, session, pub, session.get(Draft, pub.draft_id))
    return render(request, "partials/pub_row.html", status_code, pv=view, **extra)


@router.get("/publications")
def publications(request: Request):
    svc = svc_of(request)
    sections = []
    with svc.session_factory() as session:
        pubs = list(
            session.scalars(
                select(Publication)
                .where(Publication.status != PubStatus.rejected)
                .order_by(Publication.scheduled_at.desc())
                .limit(LIMIT)
            )
        )
        drafts = {d.id: d for d in session.scalars(select(Draft))} if pubs else {}
        views = [pub_view(svc, session, p, drafts[p.draft_id]) for p in pubs]
    for key, label, statuses in SECTIONS:
        items = [v for v in views if v.status in statuses]
        if key != "done":
            items.reverse()  # soonest first; published stays newest first
        sections.append((key, label, items))
    return render(request, "publications.html", nav="publications", sections=sections)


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
