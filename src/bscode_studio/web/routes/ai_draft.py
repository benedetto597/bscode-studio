"""Panel routes for AI-visual drafts, per-scene visual edits, and the Google AI plan."""

from __future__ import annotations

import logging
import os
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response
from sqlalchemy import select
from starlette.datastructures import FormData, UploadFile

from bscode_studio.db.models import Draft, Job
from bscode_studio.pipeline import ai_draft, batch, restyle, visual_edits, worlds
from bscode_studio.pipeline.services import Services
from bscode_studio.visuals.plan import GooglePlan, save_plan
from bscode_studio.visuals.spec import Engine, VisualError
from bscode_studio.visuals.store import image_path, valid_beat_id
from bscode_studio.visuals.styles import AUTO, parse_styles
from bscode_studio.web.ai_scenes import ai_plan_ctx
from bscode_studio.web.ai_styles import new_draft_picker
from bscode_studio.web.common import (
    ACTIVE_JOB_STATUSES,
    flash,
    queue_of,
    render,
    storyboard_of,
    svc_of,
)
from bscode_studio.web.routes.create import _redirect
from bscode_studio.web.routes.status import job_response

router = APIRouter()
log = logging.getLogger(__name__)

MAX_MB = 200
MAX_BYTES = MAX_MB * 1024 * 1024
UPLOAD_EXTS = visual_edits.IMAGE_TYPES | visual_edits.CLIP_TYPES
_BUSY = "Ya hay un trabajo en curso para este borrador. Espera a que termine."
_VISUAL_LOCK = threading.Lock()


# --- creating an AI draft ------------------------------------------------------------------


def _parse_engine_styles(
    engines: list[str] | None,
    style_claude: str,
    style_gemini: str,
    style_huggingface: str,
) -> tuple[frozenset[Engine], dict[str, str]] | str:
    """Validate ticked engines and their styles; returns ``(engines, styles)`` or an error text."""
    if not engines:
        return "Elige al menos un motor de IA."
    try:
        chosen = frozenset(Engine(name) for name in engines)
    except ValueError:
        return "Motor de IA no reconocido."
    raw = {
        Engine.claude.value: style_claude.strip() or AUTO,
        Engine.gemini.value: style_gemini.strip() or AUTO,
        Engine.huggingface.value: style_huggingface.strip() or AUTO,
    }
    try:
        parsed = parse_styles(chosen, raw)
    except ValueError:
        return "Estilo no reconocido."
    return chosen, {engine.value: key for engine, key in parsed.items()}


@router.get("/create/ai")
def create_ai(request: Request):
    """Form to turn a saved idea into a draft with AI visuals."""
    svc = svc_of(request)
    try:
        ideas = ai_draft.usable_ideas(svc)
    except Exception as exc:
        log.warning("usable_ideas failed: %s", type(exc).__name__)
        ideas = []
    return render(
        request,
        "create_ai.html",
        nav="create",
        ideas=ideas,
        engine_picker=new_draft_picker(),
    )


@router.post("/ai-drafts")
def start_ai_draft(
    request: Request,
    idea: str = Form(""),
    engines: Annotated[list[str] | None, Form()] = None,
    style_claude: str = Form(AUTO),
    style_gemini: str = Form(AUTO),
    style_huggingface: str = Form(AUTO),
):
    """Claim a saved idea, queue authoring + visuals, and open the new draft."""
    source, sep, raw_id = idea.strip().partition(":")
    idea_id = raw_id.strip()
    if not sep or source not in ("manual", "radar") or not idea_id:
        return flash(request, "Elige una idea válida.", 422)
    parsed = _parse_engine_styles(engines, style_claude, style_gemini, style_huggingface)
    if isinstance(parsed, str):
        return flash(request, parsed, 422)
    chosen, styles = parsed
    svc = svc_of(request)
    try:
        draft_id = ai_draft.create_ai_draft(svc, idea_id, source, chosen, styles)
    except ai_draft.IdeaTaken:
        return flash(request, "Esa idea ya tiene un borrador.", 409)
    queue_of(request).submit(
        "ai_draft", draft_id, lambda: batch.author_existing(svc, draft_id, None)
    )
    return _redirect(request, f"/drafts/{draft_id}")


# --- per-scene images & edits --------------------------------------------------------------


@router.get("/drafts/{draft_id}/visuals/{beat}")
def visual_image(request: Request, draft_id: str, beat: str):
    """Serve the processed JPEG backdrop of one scene."""
    if not valid_beat_id(beat):
        raise HTTPException(404)
    svc = svc_of(request)
    with svc.session_factory() as session:
        if session.get(Draft, draft_id) is None:
            raise HTTPException(404)
    mdir = svc.media_dir(draft_id).resolve()
    path = image_path(mdir, beat).resolve()
    if not path.is_relative_to(mdir) or not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "no-cache"})


def _check_scene(svc: Services, draft_id: str, beat: str) -> str | None:
    """Validate draft and scene (404 if absent/unsupported), returning any blocker text."""
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        if draft is None:
            raise HTTPException(404)
        sb = storyboard_of(draft)
    if sb is None or beat not in {b.id for b in visual_edits.editable_beats(svc, draft_id, sb)}:
        raise HTTPException(404)
    return visual_edits.visual_blocker(svc, draft_id)


def _has_active_job(svc: Services, draft_id: str) -> bool:
    with svc.session_factory() as session:
        return (
            session.scalars(
                select(Job.id)
                .where(Job.draft_id == draft_id, Job.status.in_(ACTIVE_JOB_STATUSES))
                .limit(1)
            ).first()
            is not None
        )


def _submit_visual(
    request: Request, draft_id: str, fn: Callable[[], None], *, cleanup: Path | None = None
) -> Response:
    """Atomically verify no active job exists for ``draft_id`` and enqueue one visual job."""
    svc = svc_of(request)
    try:
        with _VISUAL_LOCK:
            if _has_active_job(svc, draft_id):
                if cleanup is not None:
                    cleanup.unlink(missing_ok=True)
                return flash(request, _BUSY, 409)
            job_id = queue_of(request).submit("visual", draft_id, fn)
    except BaseException:
        if cleanup is not None:
            cleanup.unlink(missing_ok=True)
        raise
    return job_response(request, job_id, 202)


@router.post("/drafts/{draft_id}/style")
def restyle_draft(
    request: Request,
    draft_id: str,
    engines: Annotated[list[str] | None, Form()] = None,
    style_claude: str = Form(AUTO),
    style_gemini: str = Form(AUTO),
    style_huggingface: str = Form(AUTO),
):
    """Queue remaking all scenes of a draft in another engine/style."""
    svc = svc_of(request)
    with svc.session_factory() as session:
        if session.get(Draft, draft_id) is None:
            raise HTTPException(404)
    blocker = visual_edits.visual_blocker(svc, draft_id)
    if blocker:
        return flash(request, blocker, 409)
    parsed = _parse_engine_styles(engines, style_claude, style_gemini, style_huggingface)
    if isinstance(parsed, str):
        return flash(request, parsed, 422)
    chosen, styles = parsed
    return _submit_visual(request, draft_id, lambda: restyle.restyle(svc, draft_id, chosen, styles))


@router.post("/drafts/{draft_id}/visuals/{beat}/redo")
def redo_visual(
    request: Request,
    draft_id: str,
    beat: str,
    wish: str = Form(""),
    look: str = Form(""),
):
    """Queue generating a fresh AI visual for one scene, optionally as Edgar describes it."""
    svc = svc_of(request)
    blocker = _check_scene(svc, draft_id, beat)
    if blocker:
        return flash(request, blocker, 409)
    look = look.strip()
    if look and look not in worlds.LOOKS:
        return flash(request, "Opción no reconocida.", 422)
    return _submit_visual(
        request, draft_id, lambda: visual_edits.redo_visual(svc, draft_id, beat, wish, look)
    )


@router.post("/drafts/{draft_id}/visuals/{beat}/remove")
def remove_visual(request: Request, draft_id: str, beat: str):
    """Queue removing the AI backdrop from one scene."""
    svc = svc_of(request)
    blocker = _check_scene(svc, draft_id, beat)
    if blocker:
        return flash(request, blocker, 409)
    return _submit_visual(
        request, draft_id, lambda: visual_edits.remove_visual(svc, draft_id, beat)
    )


def _content_length(request: Request) -> int:
    try:
        return int(request.headers.get("content-length") or 0)
    except ValueError:
        return 0


def _save_upload(form: FormData, root: Path) -> Path:
    """Validate and copy an uploaded image/clip to a unique path under ``root``."""
    upload = form.get("file")
    if not isinstance(upload, UploadFile) or not upload.filename:
        raise VisualError("Elige una imagen o un clip para subir.")
    ext = Path(upload.filename).suffix.lower()
    if ext not in UPLOAD_EXTS:
        kinds = ", ".join(sorted(e[1:].upper() for e in UPLOAD_EXTS))
        raise VisualError(f"Ese tipo de archivo no sirve aquí. Acepto {kinds}.")
    root.mkdir(parents=True, exist_ok=True)
    fd, raw = tempfile.mkstemp(prefix="visual-", suffix=ext, dir=root)
    dst = Path(raw)
    total = 0
    try:
        with os.fdopen(fd, "wb") as fh:
            while chunk := upload.file.read(1024 * 1024):
                total += len(chunk)
                if total > MAX_BYTES:
                    raise VisualError(f"El archivo pesa demasiado (máximo {MAX_MB} MB).")
                fh.write(chunk)
        if total == 0:
            raise VisualError("El archivo está vacío.")
    except BaseException:
        dst.unlink(missing_ok=True)
        raise
    return dst


@router.post("/drafts/{draft_id}/visuals/{beat}/upload")
async def upload_visual(request: Request, draft_id: str, beat: str):
    """Save an uploaded picture/clip and queue replacing the scene's backdrop."""
    svc = svc_of(request)
    blocker = await run_in_threadpool(_check_scene, svc, draft_id, beat)
    if blocker:
        return flash(request, blocker, 409)
    if _content_length(request) > MAX_BYTES:
        return flash(request, f"El archivo pesa demasiado (máximo {MAX_MB} MB).", 422)
    if await run_in_threadpool(_has_active_job, svc, draft_id):
        return flash(request, _BUSY, 409)
    tmp_root = svc.settings.data_dir / "tmp"
    try:
        async with request.form(max_files=1, max_fields=4) as form:
            saved = await run_in_threadpool(_save_upload, form, tmp_root)
    except VisualError as exc:
        return flash(request, str(exc), 422)

    def run() -> None:
        try:
            visual_edits.replace_visual(svc, draft_id, beat, saved)
        finally:
            saved.unlink(missing_ok=True)

    return await run_in_threadpool(_submit_visual, request, draft_id, run, cleanup=saved)


# --- Google AI plan switch in Estado -------------------------------------------------------


@router.post("/ai-plan")
def set_ai_plan(request: Request, plan: str = Form("")):
    """Switch between Google AI Pro and AI Plus and re-render the Estado card."""
    try:
        chosen = GooglePlan(plan.strip())
    except ValueError:
        return flash(request, "Plan no válido.", 422)
    svc = svc_of(request)
    save_plan(svc.settings.data_dir, chosen)
    label = "AI Pro" if chosen is GooglePlan.pro else "AI Plus"
    return render(
        request,
        "partials/ai_plan.html",
        announce=f"Plan cambiado a {label}.",
        **ai_plan_ctx(svc),
    )
