"""Voice pipeline: upload -> clean -> transcribe -> align -> final render -> captions -> cover."""

from __future__ import annotations

import json
import logging
import shutil
from dataclasses import asdict
from pathlib import Path

from sqlalchemy import select

from bscode_studio.brand_tokens import accent_hex
from bscode_studio.captions.ass import build_ass, emphasis_terms
from bscode_studio.captions.srt import beats_to_srt, srt_to_vtt, words_to_srt
from bscode_studio.db.models import Draft, Publication
from bscode_studio.db.session import record_event
from bscode_studio.domain.enums import DraftState, PubStatus
from bscode_studio.domain.states import InvalidTransition, can_regenerate
from bscode_studio.jobs.queue import JobQueue
from bscode_studio.pipeline.batch import ERR_LIMIT, fail_draft, resolve_scenes, short_error
from bscode_studio.pipeline.services import (
    ALIGNMENT,
    BURN_ASS,
    CAPTIONS,
    FINAL,
    FRAME,
    SILENT,
    THUMB,
    VOICE_CLEAN,
    Services,
    claim_draft,
    load_storyboard,
    write_json,
)
from bscode_studio.render.compose import compose_final, grab_frame
from bscode_studio.render.footage import resolve_footage_path
from bscode_studio.storyboard.schema import KeywordParams, Storyboard, TitleCardParams
from bscode_studio.thumbnail.render import split_emphasis
from bscode_studio.voice.align import LOW_CONFIDENCE, BeatTiming, align
from bscode_studio.voice.clean import VoiceInputError, clean_voice, probe
from bscode_studio.voice.transcribe import Word

log = logging.getLogger(__name__)

_FROM_VOICE = [DraftState.awaiting_voice, DraftState.ready_for_review]
_FROM_RERENDER = [DraftState.ready_for_review]


# --- state hand-off ----------------------------------------------------------


def _claim(svc: Services, draft_id: str, from_states: list[DraftState]) -> None:
    """Move to processing_voice, unless a publication already used (or is using) the video.

    Claim first, then check: an approval racing in after the check cannot slip through
    because approve requires ``ready_for_review``. A blocked claim restores the old state.
    """
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        if draft is None:
            raise KeyError(draft_id)
        previous = DraftState(draft.state)
        if not claim_draft(session, draft_id, from_states, DraftState.processing_voice):
            raise InvalidTransition(f"draft is {previous.value}, cannot process voice")
        pubs = list(session.scalars(select(Publication).where(Publication.draft_id == draft_id)))
        blocked = not can_regenerate(PubStatus(p.status) for p in pubs) or any(
            PubStatus(p.status) in (PubStatus.pending, PubStatus.publishing) or p.external_id
            for p in pubs
        )
        if blocked:
            claim_draft(session, draft_id, [DraftState.processing_voice], previous)
            raise InvalidTransition("a publication is pending, live or uploaded; video is frozen")


def _back_to_voice(svc: Services, draft_id: str, message: str) -> None:
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        if draft is None:
            return
        draft.state = DraftState.awaiting_voice
        draft.error = message[:ERR_LIMIT]
        record_event(session, draft_id, "voice_failed", {"error": message[:500]})
        session.commit()


# --- public API --------------------------------------------------------------


def process_voice(svc: Services, draft_id: str, upload: Path, *, consume: bool = False) -> None:
    """Claim the draft and run the whole voice pipeline synchronously.

    ``consume=True`` deletes ``upload`` once it is copied to ``voice_raw.<ext>`` (the panel
    hands each job its own uniquely named upload)."""
    _claim(svc, draft_id, _FROM_VOICE)
    _process_claimed(svc, draft_id, upload, consume=consume)


def rerender_with_timings(svc: Services, draft_id: str, timings: list[BeatTiming]) -> None:
    """Re-run the final render after Edgar nudged beat boundaries (voice untouched)."""
    _claim(svc, draft_id, _FROM_RERENDER)
    _rerender_claimed(svc, draft_id, timings)


def enqueue_voice(
    svc: Services, queue: JobQueue, draft_id: str, upload: Path, *, consume: bool = False
) -> str:
    """Claim now (a double tap fails fast), run in the serial queue."""
    _claim(svc, draft_id, _FROM_VOICE)
    return queue.submit(
        "voice", draft_id, lambda: _process_claimed(svc, draft_id, upload, consume=consume)
    )


def enqueue_rerender(
    svc: Services, queue: JobQueue, draft_id: str, timings: list[BeatTiming]
) -> str:
    _claim(svc, draft_id, _FROM_RERENDER)
    return queue.submit("rerender", draft_id, lambda: _rerender_claimed(svc, draft_id, timings))


# --- bodies ------------------------------------------------------------------


def _load_sb(svc: Services, draft_id: str) -> Storyboard:
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        assert draft is not None
        return load_storyboard(draft.storyboard_json)


def _process_claimed(svc: Services, draft_id: str, upload: Path, *, consume: bool = False) -> None:
    mdir = svc.media_dir(draft_id)
    mdir.mkdir(parents=True, exist_ok=True)
    try:
        sb = _load_sb(svc, draft_id)
        raw = mdir / f"voice_raw{Path(upload).suffix.lower()}"
        if Path(upload).resolve() != raw.resolve():
            shutil.copy2(upload, raw)
            if consume:
                Path(upload).unlink(missing_ok=True)
        voice = mdir / VOICE_CLEAN
        clean_voice(raw, voice)
        words = list(svc.transcribe(voice))
        total = probe(voice).duration
        timings = align([b.narration_es for b in sb.beats], words, total)
        _finalize(svc, draft_id, sb, timings, words)
    except VoiceInputError as exc:
        _back_to_voice(svc, draft_id, str(exc))
    except Exception as exc:
        log.exception("voice pipeline failed for %s", draft_id)
        _back_to_voice(svc, draft_id, f"voice processing failed: {short_error(exc)}")
        raise


def _rerender_claimed(svc: Services, draft_id: str, timings: list[BeatTiming]) -> None:
    try:
        sb = _load_sb(svc, draft_id)
        saved = json.loads((svc.media_dir(draft_id) / ALIGNMENT).read_text(encoding="utf-8"))
        words = [Word(**w) for w in saved["words"]]
        _finalize(svc, draft_id, sb, timings, words)
    except BaseException as exc:  # Ctrl+C too: never strand the draft in processing_voice
        log.exception("re-render failed for %s", draft_id)
        # The voice take is still good: a failed re-render leaves the draft reviewable.
        with svc.session_factory() as session:
            draft = session.get(Draft, draft_id)
            if draft is not None:
                draft.state = DraftState.ready_for_review
                draft.error = f"re-render failed: {short_error(exc)}"[:ERR_LIMIT]
                session.commit()
        raise


def _cover_hints(sb: Storyboard) -> tuple[str | None, str | None]:
    """The first emphasis/keyword word found in the Spanish title, and the first section."""
    candidates: list[str] = []
    for beat in sb.beats:
        params = beat.typed_params
        if isinstance(params, TitleCardParams):
            candidates.extend(params.emphasis)
        elif isinstance(params, KeywordParams):
            candidates.append(params.word)
    emphasis = next((c for c in candidates if split_emphasis(sb.title_es, c)), None)
    section = next((b.section for b in sb.beats if b.section), None)
    return emphasis, section


def _finalize(
    svc: Services, draft_id: str, sb: Storyboard, timings: list[BeatTiming], words: list[Word]
) -> None:
    mdir = svc.media_dir(draft_id)
    codes: dict[str, str] = {}
    if not sb.uses_footage:
        sb, codes = resolve_scenes(svc, draft_id, sb)
    alignment = {
        "words": [asdict(w) for w in words],
        "beats": [
            {
                "start": t.start,
                "end": t.end,
                "confidence": t.confidence,
                "words": [asdict(w) for w in t.words],
            }
            for t in timings
        ],
    }
    write_json(mdir / ALIGNMENT, alignment)

    if sb.uses_footage:
        silent = resolve_footage_path(mdir, sb)
    else:
        durations = [max(t.end - t.start, 0.1) for t in timings]
        silent = svc.render(
            sb, durations, mdir / SILENT, svc.final_preset, codes, svc.brand_dir, words=words
        )

    ass = mdir / BURN_ASS
    ass.write_text(
        build_ass(
            words,
            svc.brand,
            emphasis=emphasis_terms(sb),
            accent=accent_hex(svc.brand, sb.accent),
        ),
        encoding="utf-8",
    )
    final = compose_final(
        silent, mdir / VOICE_CLEAN, ass, mdir / FINAL, fonts_dir=svc.brand_dir / "fonts"
    )

    es_srt = words_to_srt(words)
    en_srt = beats_to_srt([b.narration_en for b in sb.beats], timings)
    for lang, srt in (("es", es_srt), ("en", en_srt)):
        srt_name, vtt_name = CAPTIONS[lang]
        (mdir / srt_name).write_text(srt, encoding="utf-8")
        (mdir / vtt_name).write_text(srt_to_vtt(srt), encoding="utf-8")

    thumb_warning: str | None = None
    try:
        frame = grab_frame(
            final, min(2.0, max(probe(mdir / VOICE_CLEAN).duration / 2, 0.0)), mdir / FRAME
        )
        emphasis, section = _cover_hints(sb)
        svc.thumbnail(
            sb.title_es,
            frame,
            mdir / THUMB,
            svc.brand,
            svc.brand_dir,
            emphasis=emphasis,
            section=section,
        )
    except Exception as exc:  # cover is nice-to-have: never block the review
        log.warning("thumbnail failed for %s: %s", draft_id, short_error(exc))
        thumb_warning = short_error(exc)

    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        assert draft is not None
        draft.alignment_json = json.dumps(alignment, ensure_ascii=False)
        draft.error = None
        if not claim_draft(
            session, draft_id, [DraftState.processing_voice], DraftState.ready_for_review
        ):
            raise InvalidTransition("draft left processing_voice during the render")
        record_event(
            session,
            draft_id,
            "voice_processed",
            {
                "thumbnail": thumb_warning or "ok",
                "low_confidence": [
                    i for i, t in enumerate(timings) if t.confidence < LOW_CONFIDENCE
                ],
            },
        )
        session.commit()


__all__ = [
    "enqueue_rerender",
    "enqueue_voice",
    "fail_draft",
    "process_voice",
    "rerender_with_timings",
]
