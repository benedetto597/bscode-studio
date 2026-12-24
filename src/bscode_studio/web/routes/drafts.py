"""Draft page: player, teleprompter + voice upload, beats, per-platform texts and decisions."""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime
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
from bscode_studio.learning import explain
from bscode_studio.learning.brief import ASKED, EXPLOIT, EXPLORE
from bscode_studio.learning.store import Learned, scripted_storyboard
from bscode_studio.learning.traits import traits_of
from bscode_studio.lyrics.fragment import clock
from bscode_studio.metadata.build import validate_field
from bscode_studio.metadata.limits import LIMITS
from bscode_studio.pipeline import approval, batch, discard, lyrics, terminal, voice_job
from bscode_studio.pipeline.board import place
from bscode_studio.pipeline.custom_scenes import refused_scenes
from bscode_studio.pipeline.platforms import active_platforms, paused_platforms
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
    card_status,
    default_slot,
    draft_error_text,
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
from bscode_studio.web.learned import read_learned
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


@dataclass(frozen=True)
class DraftStep:
    key: str
    label: str
    available: bool
    current: bool
    done: bool


def _resolve_steps(
    state: DraftState,
    pubs: list[Publication],
    *,
    scripted: bool,
    has_final: bool,
    requested: str | None = None,
) -> tuple[str, int, str, list[DraftStep], bool]:
    """Return ``(current_key, step_num, current_label, steps, can_publish)``."""
    first_key = "grabar" if scripted else "crear"
    first_label = "Grabar" if scripted else ("Creado" if has_final else "Crear")
    can_review = has_final
    can_publish = has_final and state in approval.APPROVABLE_STATES
    has_live_pub = any(PubStatus(p.status) is not PubStatus.rejected for p in pubs)
    all_published = (
        state is DraftState.approved
        and has_live_pub
        and all(
            PubStatus(p.status) is PubStatus.published
            for p in pubs
            if PubStatus(p.status) is not PubStatus.rejected
        )
    )

    if can_publish and (
        state is DraftState.approved or (state is DraftState.ready_for_review and has_live_pub)
    ):
        default_key = "publicar"
    elif can_review and state in (DraftState.ready_for_review, DraftState.rejected):
        default_key = "revisar"
    else:
        default_key = first_key

    req = (requested or "").strip().lower()
    if req in ("grabar", "crear"):
        req = first_key
    available = {first_key: True, "revisar": can_review, "publicar": can_publish}
    current_key = req if available.get(req) else default_key

    steps = [
        DraftStep(
            key=first_key,
            label=first_label,
            available=True,
            current=current_key == first_key,
            done=has_final,
        ),
        DraftStep(
            key="revisar",
            label="Revisar",
            available=can_review,
            current=current_key == "revisar",
            done=can_review
            and (current_key == "publicar" or has_live_pub or state is DraftState.approved),
        ),
        DraftStep(
            key="publicar",
            label="Publicar",
            available=can_publish,
            current=current_key == "publicar",
            done=all_published,
        ),
    ]
    idx = next(i for i, s in enumerate(steps) if s.current)
    return current_key, idx + 1, steps[idx].label, steps, can_publish


# --- view model ----------------------------------------------------------------------------


@dataclass
class PlatformView:
    platform: Platform
    label: str
    enabled: bool
    paused: bool
    adapter: str
    how: str
    values: dict[str, str]
    edited: bool
    limits: dict[str, int]
    fixed: dict[str, int]
    final: FinalText
    pub: PubView | None
    slot: str
    can_approve: bool
    can_reject: bool
    ticked: bool
    ruled_out: bool
    text_locked: bool = False
    tiktok: tiktok_view.TikTokForm | None = None


def _text_locked(pub: Publication | None) -> bool:
    return pub is not None and bool(
        pub.external_id or PubStatus(pub.status) in (PubStatus.publishing, PubStatus.published)
    )


def _how_sentence(platform: Platform, publisher) -> str:
    if getattr(publisher, "mode", "") != "api":
        return "Te queda un paquete listo para publicarlo a mano."
    if getattr(publisher, "native_schedule", False):
        return "Se sube ahora y se hace público a esa hora."
    if platform is Platform.tiktok:
        if getattr(publisher, "direct", False):
            return "El panel lo publica en tu perfil a esa hora."
        return "Llega a tu bandeja de TikTok a esa hora; terminas de publicarlo en la app."
    return "El panel lo publica a esa hora."


def _load(request: Request, draft_id: str) -> Draft:
    with svc_of(request).session_factory() as session:
        draft = session.get(Draft, draft_id)
        if draft is None:
            raise HTTPException(404, "draft not found")
        session.expunge(draft)
        return draft


def _platform_view(
    svc,
    session,
    draft: Draft,
    platform: Platform,
    pubs,
    paused: frozenset[Platform] = frozenset(),
    values=None,
    edited=None,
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
    approvable = DraftState(draft.state) in approval.APPROVABLE_STATES
    status = PubStatus(pub.status) if pub else None
    enabled = platform in svc.publishers
    is_paused = enabled and platform in paused
    publisher = approval.publisher_for(svc, draft, platform) if enabled else None
    ruled_out = status is PubStatus.rejected
    can_approve = (
        enabled
        and not is_paused
        and approvable
        and (status is None or (ruled_out and not pub.external_id))
    )
    ticked = can_approve and status is None
    tiktok = None
    if (
        platform is Platform.tiktok
        and can_approve
        and tiktok_view.direct_publisher(svc) is not None
        and publisher is not None
        and publisher.mode == "api"
    ):
        tiktok = tiktok_view.form_for(svc, duration_of(draft, storyboard_of(draft)))
    return PlatformView(
        platform=platform,
        label=PLATFORM_LABELS[platform],
        enabled=enabled,
        paused=is_paused,
        adapter=publisher.mode if publisher is not None else "",
        how=_how_sentence(platform, publisher) if publisher is not None else "",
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
        can_reject=approvable
        and (status is None or (status is PubStatus.pending and not pub.external_id)),
        ticked=ticked,
        ruled_out=ruled_out,
        text_locked=_text_locked(pub),
        tiktok=tiktok,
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


def _publish_button_state(
    platforms: list[PlatformView], *, publishing_active: bool = False
) -> tuple[bool, str, bool, bool]:
    """Return ``(has_form, label, disabled, show_done_link)``."""
    approvable = [p for p in platforms if p.can_approve]
    if not approvable:
        return False, "", True, True
    if publishing_active:
        return True, "Programando…", True, False
    ticked = [p for p in approvable if p.ticked]
    has_undecided = any(not p.ruled_out for p in approvable)
    if not ticked:
        return True, "Elige una red", True, not has_undecided
    label = (
        f"Programar en {ticked[0].label}"
        if len(ticked) == 1
        else f"Programar en {len(ticked)} redes"
    )
    locked = any(p.tiktok and p.tiktok.error for p in ticked)
    return True, label, locked, False


def _terminal_opts(svc, draft_id: str) -> terminal.TerminalRequest:
    try:
        return terminal.load_request(svc, draft_id)
    except FileNotFoundError:  # cleaned up when only the video was kept
        return terminal.TerminalRequest()


@dataclass(frozen=True)
class Why:
    """Why the draft was written like this, and how it looks next to the published Shorts."""

    role: str
    glyph: str
    tone: str
    reasons: list[str]
    compared: list[str]


ROLE_CHIPS = {
    EXPLOIT: ("Sigue lo aprendido", "✓", "ok"),
    EXPLORE: ("Prueba algo nuevo", "◆", "accent"),
    ASKED: ("Lo pediste tú", "●", "muted"),
}


def _why(session, draft: Draft, learned: Learned | None) -> Why | None:
    sb = scripted_storyboard(draft)
    if sb is None or learned is None:
        return None
    event = session.scalars(
        select(Event)
        .where(Event.draft_id == draft.id, Event.type == "learning")
        .order_by(Event.id.desc())
    ).first()
    compared = explain.compare(learned, traits_of(sb))
    if event is None and not compared:
        return None
    if event is None:
        return Why("", "", "", [], compared)
    label, glyph, tone = ROLE_CHIPS.get(event.payload.get("role", ""), ("", "", ""))
    if not event.payload.get("shorts") and event.payload.get("role") != ASKED:
        label = ""  # nothing was learned yet, so it followed nothing
    reasons = list(event.payload.get("reasons", []))
    said = {r.partition(": ")[2] for r in reasons}  # «Se pidió: X» already says «A favor: X»
    compared = [line for line in compared if line.partition(": ")[2] not in said]
    return Why(label, glyph, tone, reasons, compared)


def _draft_ctx(request: Request, draft_id: str, paso: str | None = None) -> dict:
    svc = svc_of(request)
    paused = paused_platforms(svc)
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
        step, step_num, step_label, steps, can_publish = _resolve_steps(
            state, pubs, scripted=scripted, has_final=media[FINAL], requested=paso
        )
        poll = draft_is_processing(session, draft)
        active = active_platforms(svc)
        placement = place(
            state,
            {Platform(p.platform): PubStatus(p.status) for p in pubs},
            active,
            paused,
        )
        if placement is not None:
            state_label, state_glyph, state_tone = card_status(draft, pubs, placement)
            state_chip_class = f"chip-{state_tone}"
        else:
            state_label = DRAFT_STATE_LABELS[state]
            state_glyph = DRAFT_STATE_GLYPHS[state]
            state_chip_class = f"state-{state.value}"
        platforms = [_platform_view(svc, session, draft, p, pubs, paused) for p in Platform]
        publishing_active = any(
            j.kind == "publish" and JobStatus(j.status) in (JobStatus.queued, JobStatus.running)
            for j in jobs
        )
        has_publish_form, publish_btn_label, publish_btn_disabled, publish_show_done_link = (
            _publish_button_state(platforms, publishing_active=publishing_active)
        )
        learned = read_learned(svc, session) if scripted_storyboard(draft) is not None else None
        default_tab = next(
            (p.platform.value for p in platforms if not p.text_locked),
            platforms[0].platform.value,
        )
        has_undecided = any(p.can_approve and not p.ruled_out for p in platforms)
        all_published_texts = steps[2].done and not has_undecided
        return {
            "is_lyrics": is_lyrics,
            "is_terminal": is_terminal,
            "tiktok_paused": Platform.tiktok in paused,
            "terminal_opts": _terminal_opts(svc, draft_id) if is_terminal else None,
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
            "state_label": state_label,
            "state_glyph": state_glyph,
            "state_chip_class": state_chip_class,
            "draft_error_friendly": draft_error_text(draft.error) if draft.error else "",
            "step": step,
            "step_num": step_num,
            "step_label": step_label,
            "steps": steps,
            "can_review": media[FINAL],
            "can_publish": can_publish,
            "poll": poll,
            "sb": sb,
            "teleprompter": " ".join(b.narration_es for b in sb.beats) if sb else "",
            "video": FINAL if media[FINAL] else (PREVIEW if media[PREVIEW] else None),
            "is_final": media[FINAL],
            "preview_only": not media[FINAL] and media[PREVIEW],
            "vtt_url": vtt_url,
            "thumb": media[THUMB],
            "can_record": scripted
            and state in (DraftState.awaiting_voice, DraftState.ready_for_review)
            and not video_frozen(pubs),
            "jobs": [j.id for j in jobs],
            "create_jobs": [j.id for j in jobs if j.kind != "publish"],
            "review_jobs": [j.id for j in jobs if j.kind in ("rerender", "terminal", "lyrics")],
            "publish_jobs": [j.id for j in jobs if j.kind == "publish"],
            "publishing_active": publishing_active,
            "platforms": platforms,
            "default_tab": default_tab,
            "all_published_texts": all_published_texts,
            "has_publish_form": has_publish_form,
            "publish_btn_label": publish_btn_label,
            "publish_btn_disabled": publish_btn_disabled,
            "publish_show_done_link": publish_show_done_link,
            "example": example,
            "example_skippable": example is not None
            and not example.commit_sha
            and ExampleValidation(example.validation) is not ExampleValidation.skipped,
            "can_regenerate": scripted
            and state in (DraftState.awaiting_voice, DraftState.ready_for_review, DraftState.failed)
            and not regenerate_blocked(pubs),
            "why": _why(session, draft, learned),
            "hour_hint": explain.hour_hint(learned.model) if learned else "",
            "can_reject_draft": discard.discard_blocker(state, pubs) is None,
            "can_delete_draft": discard.delete_blocker(state, pubs, example) is None,
            **_beats_ctx(svc, session, draft),
        }


@router.get("/drafts/{draft_id}")
def draft_page(request: Request, draft_id: str, paso: str | None = None):
    return render(request, "draft.html", **_draft_ctx(request, draft_id, paso))


@router.get("/drafts/{draft_id}/header")
def draft_header(request: Request, draft_id: str, paso: str | None = None):
    ctx = _draft_ctx(request, draft_id, paso)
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
        locked = _text_locked(pub)
        errors, invalid_fields = _validate_texts(svc, draft, platform, values)
        if locked:
            errors.append("Ya se subió: edita el texto en la plataforma.")
            invalid_fields.update({"title_es", "title_en", "body_es", "body_en", "hashtags"})
        if errors or row is None:
            view = _platform_view(
                svc, session, draft, platform, pubs, paused_platforms(svc), values=values
            )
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
        view = _platform_view(svc, session, draft, platform, pubs, paused_platforms(svc))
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
        view = _platform_view(svc, session, draft, platform, pubs_of(session, draft_id), paused)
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
