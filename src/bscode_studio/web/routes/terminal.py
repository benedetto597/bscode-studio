"""Terminal art: new draft from a file or a link, and another moment or sound for an old one."""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from starlette.datastructures import FormData, UploadFile

from bscode_studio.db.models import Draft
from bscode_studio.domain.enums import DraftState
from bscode_studio.pipeline import terminal
from bscode_studio.terminal_art.spec import TerminalArtError
from bscode_studio.web.common import flash, pubs_of, queue_of, regenerate_blocked, svc_of
from bscode_studio.web.routes.status import job_response

router = APIRouter()

MAX_MB = 200
VISUAL_EXTS = frozenset(".png .jpg .jpeg .webp .gif .mp4 .mov .m4v .webm .mkv".split())
SOUND_EXTS = frozenset(".mp3 .m4a .aac .wav .ogg .opus .flac .mp4 .mov .webm".split())
BUSY = "El borrador está ocupado o su video ya se programó o publicó."


def form_text(form: FormData, name: str, limit: int = 500) -> str:
    value = form.get(name)
    return value.strip()[:limit] if isinstance(value, str) else ""


def save_upload(form: FormData, name: str, allowed: frozenset[str], folder: Path) -> Path | None:
    """The uploaded file on disk, or None when the field was left empty."""
    upload = form.get(name)
    if not isinstance(upload, UploadFile) or not upload.filename:
        return None
    ext = Path(upload.filename).suffix.lower()
    if ext not in allowed:
        kinds = ", ".join(sorted(e[1:].upper() for e in allowed))
        raise TerminalArtError(f"Ese tipo de archivo no sirve aquí. Acepto {kinds}.")
    dst = folder / f"{name}{ext}"
    with dst.open("wb") as fh:
        shutil.copyfileobj(upload.file, fh, 1024 * 1024)
    if dst.stat().st_size == 0:
        raise TerminalArtError("El archivo está vacío")
    return dst


@contextmanager
def _inbox(request: Request) -> Iterator[Path]:
    """Folder on the media disk where uploads wait until they are checked and moved."""
    root = svc_of(request).settings.data_dir / "tmp"
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="terminal-", dir=root) as tmp:
        yield Path(tmp)


async def _with_form[T](request: Request, work: Callable[[FormData, Path], T]) -> T:
    """Run ``work(form, folder)`` in a thread with the uploads still open."""
    if int(request.headers.get("content-length") or 0) > MAX_MB * 1024 * 1024:
        raise TerminalArtError(f"El archivo pesa demasiado (máximo {MAX_MB} MB)")
    async with request.form(max_files=2, max_fields=12) as form:
        with _inbox(request) as folder:
            return await run_in_threadpool(work, form, folder)


def _sound(form: FormData, folder: Path) -> terminal.SoundChoice:
    sound = form_text(form, "sound") or "reference"
    return terminal.SoundChoice(
        sound=sound,
        link=form_text(form, "sound_link") if sound == "link" else "",
        start=form_text(form, "sound_start", 12) if sound != "none" else "",
        file=save_upload(form, "sound_file", SOUND_EXTS, folder) if sound == "file" else None,
    )


@router.post("/terminal")
async def add_terminal(request: Request):
    """The draft row exists at once; the job downloads, draws and renders."""
    svc = svc_of(request)

    def create(form: FormData, folder: Path) -> str:
        return terminal.create_terminal_draft(
            svc,
            subject=form_text(form, "subject", 80),
            link=form_text(form, "link"),
            file=save_upload(form, "file", VISUAL_EXTS, folder),
            start=form_text(form, "start", 12),
            sound=_sound(form, folder),
        )

    try:
        draft_id = await _with_form(request, create)
    except TerminalArtError as exc:
        return flash(request, str(exc), 422)
    queue_of(request).submit(
        "terminal", draft_id, lambda: terminal.build_terminal_draft(svc, draft_id)
    )
    url = f"/drafts/{draft_id}"
    if request.headers.get("hx-request"):
        return Response(status_code=200, headers={"HX-Redirect": url})
    return Response(status_code=303, headers={"Location": url})


@router.post("/drafts/{draft_id}/terminal")
async def redo_terminal(request: Request, draft_id: str):
    """Same reference with another moment or sound. The texts are kept."""
    svc = svc_of(request)
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        if draft is None or draft.content_line != terminal.LINE:
            raise HTTPException(404)
        free = DraftState(draft.state) in (DraftState.ready_for_review, DraftState.failed)
        if not free or regenerate_blocked(pubs_of(session, draft_id)):
            return flash(request, BUSY, 409)

    def change(form: FormData, folder: Path) -> None:
        terminal.change_options(
            svc, draft_id, start=form_text(form, "start", 12), sound=_sound(form, folder)
        )

    try:
        await _with_form(request, change)
    except TerminalArtError as exc:
        return flash(request, str(exc), 422)
    job_id = queue_of(request).submit(
        "terminal", draft_id, lambda: terminal.rebuild_terminal_draft(svc, draft_id)
    )
    return job_response(request, job_id, 202)
