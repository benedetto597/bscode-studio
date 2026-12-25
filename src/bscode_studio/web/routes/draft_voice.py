"""Voice upload, beat boundary nudging and video re-render routes."""

from __future__ import annotations

import json
import uuid
from functools import partial
from pathlib import Path

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from bscode_studio.db.models import Draft
from bscode_studio.domain.enums import DraftState
from bscode_studio.domain.states import InvalidTransition
from bscode_studio.pipeline import voice_job
from bscode_studio.pipeline.services import ALIGNMENT
from bscode_studio.pipeline.services import write_json as _write_json
from bscode_studio.voice.align import BeatTiming, nudge
from bscode_studio.voice.clean import MAX_BYTES, MAX_SECONDS, MIN_SECONDS, VoiceInputError, probe
from bscode_studio.voice.transcribe import Word
from bscode_studio.web.common import (
    DRAFT_STATE_LABELS,
    alignment_of,
    flash,
    pubs_of,
    queue_of,
    render,
    svc_of,
    video_frozen,
)
from bscode_studio.web.draft_beats import beats_ctx
from bscode_studio.web.draft_view import load
from bscode_studio.web.routes.status import job_response

router = APIRouter()

AUDIO_EXTS = {".wav", ".m4a", ".mp3", ".webm", ".ogg"}
AUDIO_TYPES = {
    "audio/webm": ".webm",
    "audio/ogg": ".ogg",
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/aac": ".m4a",
    "audio/mpeg": ".mp3",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/wave": ".wav",
}
NUDGE_DELTAS = {-0.25, 0.25}
UPLOAD_SLACK = 1024 * 1024  # multipart overhead on top of the 50 MB audio limit


def _upload_ext(upload: UploadFile) -> str:
    ext = Path(upload.filename or "").suffix.lower()
    if ext in AUDIO_EXTS:
        return ext
    ctype = (upload.content_type or "").split(";")[0].strip().lower()
    if ctype in AUDIO_TYPES:
        return AUDIO_TYPES[ctype]
    raise VoiceInputError("Formato no soportado (wav, m4a, mp3, webm u ogg) · Unsupported format")


def _check_audio(path: Path) -> None:
    info = probe(path)
    if info.duration < MIN_SECONDS:
        raise VoiceInputError(
            f"Audio demasiado corto ({info.duration:.1f} s; mínimo 5 s) · Audio too short"
        )
    if info.duration > MAX_SECONDS:
        raise VoiceInputError(
            f"Audio demasiado largo ({info.duration:.1f} s; máximo 180 s) · Audio too long"
        )


async def _save_upload(upload: UploadFile, dst: Path) -> int:
    size = 0
    with dst.open("wb") as fh:
        while chunk := await upload.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_BYTES:
                raise VoiceInputError("Archivo demasiado grande (máximo 50 MB) · File too large")
            fh.write(chunk)
    if size == 0:
        raise VoiceInputError("Archivo vacío: la grabación no tiene audio · Empty file")
    return size


@router.post("/drafts/{draft_id}/voice")
async def upload_voice(request: Request, draft_id: str):
    svc = svc_of(request)
    draft = load(request, draft_id)
    if DraftState(draft.state) not in (DraftState.awaiting_voice, DraftState.ready_for_review):
        return flash(request, f"El borrador está en «{DRAFT_STATE_LABELS[draft.state]}».", 409)
    length = int(request.headers.get("content-length") or 0)
    if length > MAX_BYTES + UPLOAD_SLACK:
        return flash(request, "Archivo demasiado grande (máximo 50 MB) · File too large", 422)
    form = await request.form(max_files=1, max_fields=4)
    upload = form.get("file")
    if not isinstance(upload, UploadFile):
        return flash(request, "Falta el archivo de audio · Missing audio file", 422)
    mdir = svc.media_dir(draft_id)
    mdir.mkdir(parents=True, exist_ok=True)
    # Unique name per request: a double tap never truncates another upload, and voice_raw.*
    # is written only by the job that won the claim (it copies and consumes this file).
    tmp: Path | None = None
    try:
        ext = _upload_ext(upload)
        tmp = mdir / f"voice_upload-{uuid.uuid4().hex}{ext}"
        await _save_upload(upload, tmp)
        await run_in_threadpool(_check_audio, tmp)
        job_id = await run_in_threadpool(
            partial(voice_job.enqueue_voice, consume=True), svc, queue_of(request), draft_id, tmp
        )
        tmp = None  # owned by the queued job now
    except VoiceInputError as exc:
        return flash(request, str(exc), 422)
    except InvalidTransition:
        return flash(request, "Ya hay una toma en proceso o el video está congelado.", 409)
    finally:
        await upload.close()
        if tmp is not None:
            tmp.unlink(missing_ok=True)
    return job_response(request, job_id, 202)


def _timings(al: dict) -> list[BeatTiming]:
    return [
        BeatTiming(b["start"], b["end"], b["confidence"], [Word(**w) for w in b.get("words", [])])
        for b in al["beats"]
    ]


def _timings_json(timings: list[BeatTiming]) -> list[dict]:
    return [
        {
            "start": round(t.start, 3),
            "end": round(t.end, 3),
            "confidence": t.confidence,
            "words": [w.__dict__ for w in t.words],
        }
        for t in timings
    ]


def _nudgeable(svc, session, draft_id: str) -> tuple[Draft, dict]:
    draft = session.get(Draft, draft_id)
    if draft is None:
        raise HTTPException(404)
    al = alignment_of(draft)
    if not al or not al.get("beats"):
        raise HTTPException(409, "no alignment yet")
    if DraftState(draft.state) is not DraftState.ready_for_review or video_frozen(
        pubs_of(session, draft_id)
    ):
        raise HTTPException(409, "the video is frozen")
    return draft, al


@router.post("/drafts/{draft_id}/beats/{boundary}/nudge")
def nudge_boundary(request: Request, draft_id: str, boundary: int, delta: float = Form(...)):
    svc = svc_of(request)
    if delta not in NUDGE_DELTAS:
        return flash(request, "Solo se puede mover ±0,25 s.", 422)
    with svc.session_factory() as session:
        try:
            draft, al = _nudgeable(svc, session, draft_id)
        except HTTPException as exc:
            if exc.status_code == 404:
                raise
            return flash(request, "Ya no se pueden mover los cortes de este video.", 409)
        try:
            timings = nudge(_timings(al), boundary, delta)
        except IndexError:
            return flash(request, "Ese corte no existe.", 422)
        al = {**al, "beats": _timings_json(timings), "dirty": True}
        draft.alignment_json = json.dumps(al, ensure_ascii=False)
        session.commit()
        _write_json(svc.media_dir(draft_id) / ALIGNMENT, al)
        ctx = beats_ctx(svc, session, draft)
    return render(request, "partials/beats.html", announce="Corte actualizado.", **ctx)


@router.post("/drafts/{draft_id}/rerender")
def rerender(request: Request, draft_id: str):
    svc = svc_of(request)
    with svc.session_factory() as session:
        try:
            _, al = _nudgeable(svc, session, draft_id)
        except HTTPException as exc:
            if exc.status_code == 404:
                raise
            return flash(request, "Ya no se puede re-renderizar este video.", 409)
    try:
        job_id = voice_job.enqueue_rerender(svc, queue_of(request), draft_id, _timings(al))
    except InvalidTransition as exc:
        return flash(request, f"No se pudo re-renderizar: {exc}", 409)
    return job_response(request, job_id, 202)
