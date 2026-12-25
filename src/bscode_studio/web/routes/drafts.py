"""Draft page: player, media, publishing and draft-level decisions."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response

from bscode_studio.db.models import Draft
from bscode_studio.domain.enums import DraftState, Platform, PubStatus
from bscode_studio.domain.states import InvalidTransition
from bscode_studio.pipeline import approval, batch, discard, lyrics, terminal
from bscode_studio.pipeline.platforms import paused_platforms
from bscode_studio.pipeline.services import CAPTIONS, FINAL, PREVIEW, THUMB, VOICE_CLEAN
from bscode_studio.publish.base import TOO_CLOSE_ES, youtube_too_close
from bscode_studio.voice.clean import MAX_SECONDS, MIN_SECONDS, VoiceInputError, probe
from bscode_studio.web import tiktok_view
from bscode_studio.web.common import (
    DRAFT_STATE_LABELS,
    PAST_GRACE_SECONDS,
    PLATFORM_LABELS,
    flash,
    io_queue_of,
    parse_local,
    pubs_of,
    queue_of,
    regenerate_blocked,
    render,
    svc_of,
    tz_of,
)
from bscode_studio.web.draft_view import draft_ctx, platform_view
from bscode_studio.web.routes.status import job_response

router = APIRouter()
log = logging.getLogger(__name__)

MEDIA_WHITELIST = frozenset(
    {FINAL, PREVIEW, THUMB, VOICE_CLEAN} | {n for pair in CAPTIONS.values() for n in pair}
)


@router.get("/drafts/{draft_id}")
def draft_page(request: Request, draft_id: str, paso: str | None = None):
    return render(request, "draft.html", **draft_ctx(request, draft_id, paso))


@router.get("/drafts/{draft_id}/header")
def draft_header(request: Request, draft_id: str, paso: str | None = None):
    ctx = draft_ctx(request, draft_id, paso)
    return render(request, "partials/draft_head.html", oob_action_label=True, **ctx)


# --- media ---------------------------------------------------------------------------------


@router.get("/drafts/{draft_id}/media/{name:path}")
def media(request: Request, draft_id: str, name: str):
    if name not in MEDIA_WHITELIST:
        raise HTTPException(404)
    svc = svc_of(request)
    with svc.session_factory() as session:
        if session.get(Draft, draft_id) is None:
            raise HTTPException(404)
    root = svc.settings.media_dir.resolve()
    path = (svc.media_dir(draft_id) / name).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise HTTPException(404)
    media_type = {".vtt": "text/vtt", ".srt": "text/plain; charset=utf-8"}.get(path.suffix)
    return FileResponse(path, media_type=media_type, headers={"Cache-Control": "no-cache"})


def check_audio(path: Path) -> None:
    info = probe(path)
    if info.duration < MIN_SECONDS:
        raise VoiceInputError(
            f"Audio demasiado corto ({info.duration:.1f} s; mínimo 5 s) · Audio too short"
        )
    if info.duration > MAX_SECONDS:
        raise VoiceInputError(
            f"Audio demasiado largo ({info.duration:.1f} s; máximo 180 s) · Audio too long"
        )


# --- publishing & per-platform decisions ---------------------------------------------------


def _tiktok_choice(request: Request, form: dict[str, str]):
    """Direct Post choices validated against a fresh creator_info; (dict|None, error|None)."""
    svc = svc_of(request)
    if tiktok_view.direct_publisher(svc) is None:
        return None, None
    settings, errors = tiktok_view.parse_settings(form)
    try:
        info = tiktok_view.creator_info(svc, fresh=True)
    except Exception as exc:
        log.warning("tiktok creator_info failed: %s", type(exc).__name__)
        return None, "No se pudo consultar tu cuenta de TikTok; inténtalo de nuevo."
    settings, more = tiktok_view.check_against_creator(settings, info)
    errors += more
    return settings.to_dict(), (" ".join(errors) or None)


@router.post("/drafts/{draft_id}/publish")
async def publish_draft(request: Request, draft_id: str):
    form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
    return await run_in_threadpool(_publish_draft, request, draft_id, form)


def _publish_draft(request: Request, draft_id: str, form: dict[str, str]):
    svc = svc_of(request)
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        if draft is None:
            return flash(request, "Borrador no encontrado.", 404)
        state = DraftState(draft.state)
        pubs = pubs_of(session, draft_id)
        session.expunge(draft)
    if state not in approval.APPROVABLE_STATES:
        return flash(request, "El video aún no está listo para publicar.", 409)
    chosen = [p for p in Platform if form.get(f"red_{p.value}") in ("1", "on", "true")]
    if not chosen:
        return flash(request, "Elige al menos una red.", 422)
    paused = paused_platforms(svc)
    for p in chosen:
        if p not in svc.publishers:
            return flash(request, f"{PLATFORM_LABELS[p]} no está habilitada.", 409)
        if p in paused:
            return flash(
                request,
                f"{PLATFORM_LABELS[p]} está en pausa: actívala en Estado o quítala.",
                409,
            )
    pubs_by_plat = {Platform(pub.platform): pub for pub in pubs}
    pending = [
        p
        for p in chosen
        if (pub := pubs_by_plat.get(p)) is None
        or (PubStatus(pub.status) is PubStatus.rejected and not pub.external_id)
    ]
    if not pending:
        return flash(request, "Esas redes ya están decididas.", 409)
    now = svc.clock()
    tz = tz_of(svc)
    items: list[tuple[Platform, datetime]] = []
    for p in pending:
        label = PLATFORM_LABELS[p]
        try:
            when = parse_local(form.get(f"hora_{p.value}", ""), tz)
        except ValueError:
            return flash(request, f"{label}: fecha u hora inválida.", 422)
        if (now - when).total_seconds() > PAST_GRACE_SECONDS:
            return flash(request, f"{label}: esa hora ya pasó; elige una futura.", 422)
        if p is Platform.youtube and youtube_too_close(when, now):
            return flash(request, f"{label}: {TOO_CLOSE_ES}", 422)
        items.append((p, when))
    tiktok = None
    if (
        Platform.tiktok in pending
        and approval.publisher_for(svc, draft, Platform.tiktok).mode == "api"
    ):
        tiktok, error = _tiktok_choice(request, form)
        if error:
            return flash(request, error, 422)
    job_id = io_queue_of(request).submit(
        "publish",
        draft_id,
        lambda: approval.approve_many(svc, draft_id, items, tiktok=tiktok),
    )
    vals: dict[str, str] = {}
    for p, _ in items:
        vals[f"red_{p.value}"] = "1"
        vals[f"hora_{p.value}"] = form.get(f"hora_{p.value}", "")
    if tiktok is not None:
        for k, v in form.items():
            if k.startswith("tt_"):
                vals[k] = v
    request.app.state.job_meta[job_id] = {
        "url": f"/drafts/{draft_id}/publish",
        "vals": vals,
    }
    return job_response(request, job_id, 202)


@router.post("/drafts/{draft_id}/platforms/{platform}/reject")
def reject_platform(request: Request, draft_id: str, platform: Platform):
    svc = svc_of(request)
    try:
        approval.reject_platform(svc, draft_id, platform)
    except KeyError:
        raise HTTPException(404) from None
    except InvalidTransition as exc:
        return flash(request, str(exc), 409)
    paused = paused_platforms(svc)
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        if draft is None:
            raise HTTPException(404)
        view = platform_view(svc, session, draft, platform, pubs_of(session, draft_id), paused)
    return render(
        request,
        "partials/publish_row.html",
        headers={"HX-Trigger": "draft-changed"},
        p=view,
        draft_id=draft_id,
        announce=f"«{PLATFORM_LABELS[platform]}» no se publica en este video.",
    )


# --- draft-level actions -------------------------------------------------------------------


@router.post("/drafts/{draft_id}/regenerate")
def regenerate(request: Request, draft_id: str, note: str = Form("")):
    svc = svc_of(request)
    note = note.strip()[:500]
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        if draft is None:
            raise HTTPException(404)
        state = DraftState(draft.state)
        blocked = regenerate_blocked(pubs_of(session, draft_id))
    allowed = (DraftState.awaiting_voice, DraftState.ready_for_review, DraftState.failed)
    if blocked or state not in allowed:
        reason = (
            "Ya hay una publicación programada o publicada con este video."
            if blocked
            else f"El borrador está en «{DRAFT_STATE_LABELS[state]}»."
        )
        return render(
            request, "partials/regen_blocked.html", 409, draft_id=draft_id, reason=reason, note=note
        )
    if draft.content_line == lyrics.LINE:  # new code + render for the same song fragment
        job_id = queue_of(request).submit(
            "lyrics", draft_id, lambda: lyrics.rebuild_lyrics_draft(svc, draft_id)
        )
        return job_response(request, job_id, 202)
    if draft.content_line == terminal.LINE:
        job_id = queue_of(request).submit(
            "terminal", draft_id, lambda: terminal.rebuild_terminal_draft(svc, draft_id)
        )
        return job_response(request, job_id, 202)
    job_id = queue_of(request).submit(
        "regenerate", draft_id, lambda: batch.regenerate(svc, draft_id, note or "regenerate")
    )
    return job_response(request, job_id, 202)


@router.post("/drafts/{draft_id}/duplicate")
def duplicate(request: Request, draft_id: str, note: str = Form("")):
    svc = svc_of(request)
    try:
        new_id = batch.duplicate_draft(svc, draft_id)
    except KeyError:
        raise HTTPException(404) from None
    note = note.strip()[:500]
    job_id = queue_of(request).submit(
        "duplicate", new_id, lambda: batch.author_existing(svc, new_id, note)
    )
    return job_response(request, job_id, 202)


@router.post("/drafts/{draft_id}/reject")
def reject_draft(request: Request, draft_id: str):
    try:
        discard.discard_draft(svc_of(request), draft_id)
    except KeyError:
        raise HTTPException(404) from None
    except InvalidTransition as exc:
        return flash(request, f"No se puede descartar: {exc}", 409)
    return Response(status_code=200, headers={"HX-Redirect": "/"})


@router.post("/drafts/{draft_id}/delete")
def delete_draft(request: Request, draft_id: str, confirm: str = Form("")):
    if confirm != "eliminar":
        return flash(request, "Falta confirmar la eliminación.", 400)
    try:
        discard.delete_draft(svc_of(request), draft_id)
    except KeyError:
        raise HTTPException(404) from None
    except InvalidTransition as exc:
        return flash(request, f"No se puede eliminar: {exc}", 409)
    return Response(status_code=200, headers={"HX-Redirect": "/"})


@router.post("/drafts/{draft_id}/example/skip")
def skip_example(request: Request, draft_id: str):
    try:
        approval.skip_example(svc_of(request), draft_id)
    except KeyError:
        raise HTTPException(404) from None
    except InvalidTransition as exc:
        return flash(request, str(exc), 409)
    return Response(status_code=200, headers={"HX-Refresh": "true"})
