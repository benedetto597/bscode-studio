"""Draft page: player, teleprompter + voice upload, beats, per-platform texts and decisions."""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response
from sqlalchemy import select
from starlette.datastructures import UploadFile

from bscode_studio.db.models import Draft, Event, Example, Job, PlatformText, Publication
from bscode_studio.db.session import record_event
from bscode_studio.domain.enums import DraftState, ExampleValidation, JobStatus, Platform, PubStatus
from bscode_studio.domain.states import InvalidTransition
from bscode_studio.lyrics.fragment import clock
from bscode_studio.metadata.build import validate_field
from bscode_studio.metadata.limits import LIMITS
from bscode_studio.pipeline import approval, batch, discard, lyrics, terminal, voice_job
from bscode_studio.pipeline.custom_scenes import refused_scenes
from bscode_studio.pipeline.services import (
    ALIGNMENT,
    CAPTIONS,
    CUSTOM_CODE,
    FINAL,
    PREVIEW,
    THUMB,
    VOICE_CLEAN,
)
from bscode_studio.pipeline.services import write_json as _write_json
from bscode_studio.publish.base import TOO_CLOSE_ES, youtube_too_close
from bscode_studio.storyboard.schema import PlatformTextDraft, Storyboard
from bscode_studio.voice.align import LOW_CONFIDENCE, BeatTiming, nudge
from bscode_studio.voice.clean import MAX_BYTES, MAX_SECONDS, MIN_SECONDS, VoiceInputError, probe
from bscode_studio.voice.transcribe import Word
from bscode_studio.web import tiktok_view
from bscode_studio.web.common import (
    DRAFT_STATE_GLYPHS,
    DRAFT_STATE_LABELS,
    PAST_GRACE_SECONDS,
    PLATFORM_LABELS,
    FinalText,
    PubView,
    alignment_of,
    default_slot,
    draft_is_processing,
    draft_title,
    duration_of,
    final_text,
    fixed_lengths,
    flash,
    input_local,
    io_queue_of,
    media_names,
    normalize_hashtags,
    parse_local,
    pub_view,
    pubs_of,
    queue_of,
    regenerate_blocked,
    render,
    storyboard_of,
    svc_of,
    texts_of,
    tz_of,
    video_frozen,
)
from bscode_studio.web.routes.status import job_response

router = APIRouter()
log = logging.getLogger(__name__)

MEDIA_WHITELIST = frozenset(
    {FINAL, PREVIEW, THUMB, VOICE_CLEAN} | {n for pair in CAPTIONS.values() for n in pair}
)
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
DRAFT_STEPS = ("Grabar", "Procesando", "Revisar", "Aprobar", "Publicado")


def _step_index(state: DraftState, pubs: list, *, has_sb: bool, has_final: bool) -> int:
    if state is DraftState.awaiting_voice:
        return 0
    if state in (DraftState.authoring, DraftState.processing_voice):
        return 1
    if state is DraftState.ready_for_review:
        return 2
    if state is DraftState.approved:
        active = [p for p in pubs if PubStatus(p.status) is not PubStatus.rejected]
        if active and all(PubStatus(p.status) is PubStatus.published for p in active):
            return 4
        return 3
    if state is DraftState.rejected:
        return 2 if has_final else 0
    return 2 if has_final else (0 if has_sb else 1)


# --- view model ----------------------------------------------------------------------------


@dataclass
class PlatformView:
    platform: Platform
    label: str
    enabled: bool
    adapter: str
    values: dict[str, str]
    edited: bool
    limits: dict[str, int]
    fixed: dict[str, int]
    final: FinalText
    pub: PubView | None
    slot: str
    can_approve: bool
    can_reject: bool
    tiktok: tiktok_view.TikTokForm | None = None


def _load(request: Request, draft_id: str) -> Draft:
    with svc_of(request).session_factory() as session:
        draft = session.get(Draft, draft_id)
        if draft is None:
            raise HTTPException(404, "draft not found")
        session.expunge(draft)
        return draft


def _platform_view(
    svc, session, draft: Draft, platform: Platform, pubs, values=None, edited=None
) -> PlatformView:
    row = session.get(PlatformText, (draft.id, platform))
    texts = texts_of(row)
    if values is None:
        values = {
            "title_es": texts.title_es,
            "title_en": texts.title_en,
            "body_es": texts.body_es,
            "body_en": texts.body_en,
            "hashtags": " ".join(texts.hashtags),
        }
    else:
        texts = PlatformTextDraft.model_construct(
            title_es=values.get("title_es", texts.title_es),
            title_en=values.get("title_en", texts.title_en),
            body_es=values["body_es"],
            body_en=values["body_en"],
            hashtags=normalize_hashtags(values["hashtags"]),
        )
    pub = next((p for p in pubs if p.platform == platform), None)
    ready = DraftState(draft.state) is DraftState.ready_for_review
    status = PubStatus(pub.status) if pub else None
    enabled = platform in svc.publishers
    can_approve = (
        enabled
        and ready
        and (status is None or (status is PubStatus.rejected and not pub.external_id))
    )
    tiktok = None
    if (
        platform is Platform.tiktok
        and can_approve
        and tiktok_view.direct_publisher(svc) is not None
        and approval.publisher_for(svc, draft, platform).mode == "api"
    ):
        tiktok = tiktok_view.form_for(svc, duration_of(draft, storyboard_of(draft)))
    return PlatformView(
        platform=platform,
        label=PLATFORM_LABELS[platform],
        enabled=enabled,
        adapter=approval.publisher_for(svc, draft, platform).mode if enabled else "",
        values=values,
        edited=bool(row and row.edited_by_user) if edited is None else edited,
        limits=LIMITS[platform],
        fixed=fixed_lengths(svc, draft, platform),
        final=final_text(svc, draft, platform, texts),
        pub=pub_view(svc, session, pub, draft) if pub else None,
        slot=input_local(
            pub.scheduled_at
            if pub and pub.scheduled_at
            else default_slot(svc, platform, svc.clock()),
            tz_of(svc),
        ),
        can_approve=can_approve,
        tiktok=tiktok,
        can_reject=ready
        and (status is None or (status is PubStatus.pending and not pub.external_id)),
    )


def _beats(draft: Draft) -> list[dict]:
    sb = storyboard_of(draft)
    al = alignment_of(draft) or {}
    timings = al.get("beats") or []
    out = []
    durs: list[float] = []
    for i, beat in enumerate(sb.beats if sb else []):
        t = timings[i] if i < len(timings) else None
        dur = (
            max(float(t["end"]) - float(t["start"]), 0.0)
            if t
            else max(float(beat.est_seconds), 0.1)
        )
        durs.append(dur)
        out.append(
            {
                "index": i,
                "kind": beat.kind,
                "on_screen": beat.on_screen_text,
                "narration": beat.narration_es,
                "start": t["start"] if t else None,
                "end": t["end"] if t else None,
                "dur": dur,
                "pct": 0.0,
                "conf": t["confidence"] if t else None,
                "low": bool(t and t["confidence"] < LOW_CONFIDENCE),
            }
        )
    if out:
        total = sum(durs)
        acc = 0.0
        for i, item in enumerate(out):
            if i == len(out) - 1:
                item["pct"] = round(100.0 - acc, 2)
            else:
                pct = round((durs[i] / total * 100.0) if total > 0 else (100.0 / len(out)), 2)
                item["pct"] = pct
                acc += pct
    return out


def _refused_cached_scenes(svc, draft: Draft, sb: Storyboard) -> int:
    """Custom beats a render today would replace, judged from the draft's cached code."""
    try:
        codes = json.loads((svc.media_dir(draft.id) / CUSTOM_CODE).read_text(encoding="utf-8"))
    except (OSError, ValueError):  # scenes not written yet, or an unreadable cache
        return 0
    return len(refused_scenes(sb, codes))


def _custom_fallbacks(svc, session, draft: Draft, pubs: list[Publication]) -> int:
    """How many beats show a keyword card instead of their animated scene."""
    sb = storyboard_of(draft)
    if sb is None:
        return 0
    # a published video keeps the scenes it was rendered with, whatever today's rules say
    refused = 0 if video_frozen(pubs) else _refused_cached_scenes(svc, draft, sb)
    event = session.scalars(
        select(Event)
        .where(Event.draft_id == draft.id, Event.type == "custom_fallback")
        .order_by(Event.id.desc())
        .limit(1)
    ).first()
    if event is None:
        return refused
    keyword_ids = {b.id for b in sb.beats if b.kind == "keyword"}
    return refused + len(keyword_ids & set((event.payload or {}).get("beats", [])))


def _beats_ctx(svc, session, draft: Draft) -> dict:
    al = alignment_of(draft) or {}
    pubs = pubs_of(session, draft.id)
    return {
        "draft_id": draft.id,
        "custom_fallbacks": _custom_fallbacks(svc, session, draft, pubs),
        "beats": _beats(draft),
        "aligned": bool(al.get("beats")),
        "dirty": bool(al.get("dirty")),
        "can_nudge": DraftState(draft.state) is DraftState.ready_for_review
        and not video_frozen(pubs),
    }


def _draft_ctx(request: Request, draft_id: str) -> dict:
    svc = svc_of(request)
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        if draft is None:
            raise HTTPException(404, "draft not found")
        sb = storyboard_of(draft)
        pubs = pubs_of(session, draft_id)
        state = DraftState(draft.state)
        media = media_names(svc, draft_id)
        jobs = list(
            session.scalars(
                select(Job)
                .where(
                    Job.draft_id == draft_id,
                    Job.status.in_([JobStatus.queued, JobStatus.running]),
                )
                .order_by(Job.created_at)
            )
        )
        latest = session.scalars(
            select(Job).where(Job.draft_id == draft_id).order_by(Job.created_at.desc()).limit(1)
        ).first()
        if latest is not None and JobStatus(latest.status) is JobStatus.failed:
            jobs.append(latest)  # stays visible until a newer job exists
        example = session.get(Example, draft_id)
        is_lyrics = draft.content_line == lyrics.LINE
        is_terminal = draft.content_line == terminal.LINE
        scripted = not (is_lyrics or is_terminal)  # has a narration to write and record
        sound = sb.sound if sb else None
        vtt_name = CAPTIONS["es"][1]
        vtt_url = (
            f"/drafts/{draft_id}/media/{vtt_name}"
            if media[FINAL] and (svc.media_dir(draft_id) / vtt_name).is_file()
            else None
        )
        step_index = _step_index(state, pubs, has_sb=sb is not None, has_final=media[FINAL])
        poll = draft_is_processing(session, draft)
        return {
            "is_lyrics": is_lyrics,
            "is_terminal": is_terminal,
            "terminal_opts": terminal.load_request(svc, draft_id) if is_terminal else None,
            "can_redo_terminal": is_terminal
            and state in (DraftState.ready_for_review, DraftState.failed)
            and not regenerate_blocked(pubs),
            "sound": sound,
            "sound_from": clock(sound.start_seconds) if sound else "",
            "sound_to": clock(sound.end_seconds) if sound else "",
            "can_rebuild": is_lyrics
            and state in (DraftState.ready_for_review, DraftState.failed)
            and not regenerate_blocked(pubs),
            "nav": "today",
            "draft": draft,
            "title": draft_title(session, draft, sb),
            "state": state,
            "state_label": DRAFT_STATE_LABELS[state],
            "state_glyph": DRAFT_STATE_GLYPHS[state],
            "steps": DRAFT_STEPS,
            "step_index": step_index,
            "poll": poll,
            "sb": sb,
            "teleprompter": " ".join(b.narration_es for b in sb.beats) if sb else "",
            "video": FINAL if media[FINAL] else (PREVIEW if media[PREVIEW] else None),
            "is_final": media[FINAL],
            "vtt_url": vtt_url,
            "thumb": media[THUMB],
            "can_record": scripted
            and state in (DraftState.awaiting_voice, DraftState.ready_for_review)
            and not video_frozen(pubs),
            "jobs": [j.id for j in jobs],
            "platforms": [_platform_view(svc, session, draft, p, pubs) for p in Platform],
            "example": example,
            "example_skippable": example is not None
            and not example.commit_sha
            and ExampleValidation(example.validation) is not ExampleValidation.skipped,
            "can_regenerate": scripted
            and state in (DraftState.awaiting_voice, DraftState.ready_for_review, DraftState.failed)
            and not regenerate_blocked(pubs),
            "can_reject_draft": discard.discard_blocker(state, pubs) is None,
            "can_delete_draft": discard.delete_blocker(state, pubs, example) is None,
            **_beats_ctx(svc, session, draft),
        }


@router.get("/drafts/{draft_id}")
def draft_page(request: Request, draft_id: str):
    return render(request, "draft.html", **_draft_ctx(request, draft_id))


@router.get("/drafts/{draft_id}/header")
def draft_header(request: Request, draft_id: str):
    ctx = _draft_ctx(request, draft_id)
    return render(request, "partials/draft_head.html", **ctx)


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


# --- voice ---------------------------------------------------------------------------------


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
    draft = _load(request, draft_id)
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


# --- texts ---------------------------------------------------------------------------------


def _validate_texts(
    svc, draft: Draft, platform: Platform, values: dict[str, str]
) -> tuple[list[str], set[str]]:
    tags = normalize_hashtags(values["hashtags"])
    texts = PlatformTextDraft.model_construct(
        title_es=values.get("title_es", ""),
        title_en=values.get("title_en", ""),
        body_es=values["body_es"],
        body_en=values["body_en"],
        hashtags=tags,
    )
    fixed = fixed_lengths(svc, draft, platform)
    checks: list[tuple[str, object, tuple[str, ...]]] = [("hashtags", tags, ("hashtags",))]
    if platform is Platform.youtube:
        joined = " ".join(tags)
        checks += [
            ("title", texts.title_es, ("title_es",)),
            ("title", texts.title_en, ("title_en",)),
            (
                "description",
                "x" * (len(texts.body_es) + len(joined) + fixed["desc_es"]),
                ("body_es",),
            ),
            (
                "description",
                "x" * (len(texts.body_en) + len(joined) + fixed["desc_en"]),
                ("body_en",),
            ),
        ]
    else:
        total = len(texts.body_es) + len(texts.body_en) + len(" ".join(tags)) + fixed["caption"]
        checks.append(("caption", "x" * total, ("body_es", "body_en")))
    errors: list[str] = []
    invalid: set[str] = set()
    for field_name, value, fields in checks:
        try:
            validate_field(platform, field_name, value)  # type: ignore[arg-type]
        except ValueError as exc:
            errors.append(str(exc))
            invalid.update(fields)
    return errors, invalid


@router.post("/drafts/{draft_id}/texts/{platform}")
def edit_texts(
    request: Request,
    draft_id: str,
    platform: Platform,
    title_es: str = Form(""),
    title_en: str = Form(""),
    body_es: str = Form(""),
    body_en: str = Form(""),
    hashtags: str = Form(""),
):
    svc = svc_of(request)
    values = {"body_es": body_es.strip(), "body_en": body_en.strip(), "hashtags": hashtags}
    if platform is Platform.youtube:
        values |= {"title_es": title_es.strip(), "title_en": title_en.strip()}
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        if draft is None:
            raise HTTPException(404)
        row = session.get(PlatformText, (draft_id, platform))
        pubs = pubs_of(session, draft_id)
        pub = next((p for p in pubs if p.platform == platform), None)
        locked = pub is not None and (
            pub.external_id or PubStatus(pub.status) in (PubStatus.publishing, PubStatus.published)
        )
        errors, invalid_fields = _validate_texts(svc, draft, platform, values)
        if locked:
            errors.append("Ya se subió: edita el texto en la plataforma.")
            invalid_fields.update({"title_es", "title_en", "body_es", "body_en", "hashtags"})
        if errors or row is None:
            view = _platform_view(svc, session, draft, platform, pubs, values=values)
            return render(
                request,
                "partials/platform.html",
                422,
                p=view,
                draft_id=draft_id,
                errors=errors or ["No hay textos para esta plataforma."],
                invalid_fields=invalid_fields or {"body_es", "body_en"},
            )
        row.body_es, row.body_en = values["body_es"], values["body_en"]
        if platform is Platform.youtube:
            row.title_es, row.title_en = values["title_es"], values["title_en"]
        row.hashtags = normalize_hashtags(hashtags)
        row.edited_by_user = True
        record_event(session, draft_id, "texts_edited", {"platform": platform.value})
        session.commit()
        view = _platform_view(svc, session, draft, platform, pubs)
    return render(
        request,
        "partials/platform.html",
        p=view,
        draft_id=draft_id,
        saved=True,
        errors=[],
        invalid_fields=set(),
    )


# --- beats ---------------------------------------------------------------------------------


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
        ctx = _beats_ctx(svc, session, draft)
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


# --- per-platform decisions ----------------------------------------------------------------


def _platform_partial(request: Request, draft_id: str, platform: Platform, **extra):
    svc = svc_of(request)
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        if draft is None:
            raise HTTPException(404)
        view = _platform_view(svc, session, draft, platform, pubs_of(session, draft_id))
    return render(request, "partials/platform.html", p=view, draft_id=draft_id, **extra)


@router.post("/drafts/{draft_id}/platforms/{platform}/approve")
async def approve_platform(request: Request, draft_id: str, platform: Platform):
    form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
    return await run_in_threadpool(_approve_platform, request, draft_id, platform, form)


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


def _approve_platform(request: Request, draft_id: str, platform: Platform, form: dict[str, str]):
    svc = svc_of(request)
    scheduled_at = form.get("scheduled_at", "")
    try:
        when = parse_local(scheduled_at, tz_of(svc))
    except ValueError:
        return flash(request, "Fecha u hora inválida.", 422)
    if (svc.clock() - when).total_seconds() > PAST_GRACE_SECONDS:
        return flash(request, "Esa hora ya pasó: elige una futura.", 422)
    if platform not in svc.publishers:
        return flash(request, f"{PLATFORM_LABELS[platform]} no está habilitada.", 409)
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        if draft is None:
            raise HTTPException(404)
        if DraftState(draft.state) is not DraftState.ready_for_review:
            return flash(request, "El video aún no está listo para aprobar.", 409)
        pub = next((p for p in pubs_of(session, draft_id) if p.platform == platform), None)
        if pub is not None and PubStatus(pub.status) is not PubStatus.rejected:
            # already decided (double tap): show it instead of queueing again
            view = pub_view(svc, session, pub, draft)
            return render(request, "partials/pub_row.html", pv=view, show_title=False)
    if platform is Platform.youtube and youtube_too_close(when, svc.clock()):
        return flash(request, TOO_CLOSE_ES, 422)
    tiktok = None
    if platform is Platform.tiktok:
        tiktok, error = _tiktok_choice(request, form)
        if error:
            return flash(request, error, 422)
    job_id = io_queue_of(request).submit(
        "approve",
        draft_id,
        lambda: approval.approve(svc, draft_id, platform, when, tiktok=tiktok),
    )
    request.app.state.job_meta[job_id] = {
        "url": f"/drafts/{draft_id}/platforms/{platform.value}/approve",
        "vals": {k: v for k, v in form.items() if k == "scheduled_at" or k.startswith("tt_")},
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
        return _platform_partial(
            request, draft_id, platform, errors=[str(exc)], invalid_fields=set()
        )
    return _platform_partial(
        request,
        draft_id,
        platform,
        errors=[],
        invalid_fields=set(),
        announce=f"{PLATFORM_LABELS[platform]} rechazada.",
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
