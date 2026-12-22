"""Re-render open drafts with the current engine from their saved inputs.

No LLM call and no new recording: previews use the stored storyboard, finals reuse the
voice take and its word alignment, lyrics reuse the saved ``lyrics_code.json``, terminal
art reuses its saved reference and texts.
Approved, rejected and failed drafts (and drafts mid-processing) are never touched, and
neither is a video a platform already took (see :func:`video_taken`).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from sqlalchemy import select

from bscode_studio.db.models import Draft, Publication
from bscode_studio.db.session import record_event
from bscode_studio.domain.enums import DraftState, PubStatus
from bscode_studio.lyrics.source import Track, fetch_synced
from bscode_studio.pipeline.batch import stored_scenes
from bscode_studio.pipeline.lyrics import LINE as LYRICS_LINE
from bscode_studio.pipeline.lyrics import rebuild_lyrics_draft
from bscode_studio.pipeline.services import ALIGNMENT, PREVIEW, Services, load_storyboard
from bscode_studio.pipeline.terminal import LINE as TERMINAL_LINE
from bscode_studio.pipeline.terminal import rebuild_terminal_draft
from bscode_studio.pipeline.voice_job import rerender_with_timings
from bscode_studio.render.lyrics import render_lyrics_video
from bscode_studio.voice.align import BeatTiming
from bscode_studio.voice.transcribe import Word

OPEN_STATES = (DraftState.awaiting_voice, DraftState.ready_for_review)


def open_draft_ids(svc: Services) -> list[str]:
    """Drafts a re-render may touch, oldest first."""
    with svc.session_factory() as session:
        return list(
            session.scalars(
                select(Draft.id)
                .where(Draft.state.in_(OPEN_STATES))
                .order_by(Draft.created_at, Draft.id)
            )
        )


def video_taken(svc: Services, draft_id: str) -> bool:
    """A platform took this video: approved (scheduled, manual hand-off, pending, live...)
    or uploaded. A bulk re-render must leave it as published; only ``rejected`` and never
    uploaded publications (YouTube starts that way for lyrics) leave it free."""
    with svc.session_factory() as session:
        pubs = session.scalars(select(Publication).where(Publication.draft_id == draft_id))
        return any(PubStatus(p.status) is not PubStatus.rejected or p.external_id for p in pubs)


def _timings(path: Path) -> list[BeatTiming]:
    saved = json.loads(path.read_text(encoding="utf-8"))
    return [
        BeatTiming(
            start=b["start"],
            end=b["end"],
            confidence=b["confidence"],
            words=[Word(**w) for w in b.get("words", [])],
        )
        for b in saved["beats"]
    ]


def rerender_draft(
    svc: Services,
    draft_id: str,
    *,
    lyrics_fetch: Callable[[str, str], Track] = fetch_synced,
    lyrics_render: Callable[..., Path] = render_lyrics_video,
) -> str:
    """Re-render one draft; returns what was done (``preview``, ``final``, ``lyrics``,
    ``terminal``) or ``skipped:<reason>``. Raises ``LookupError`` for an unknown id."""
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        if draft is None:
            raise LookupError(f"draft {draft_id} not found")
        state, line, raw = draft.state, draft.content_line, draft.storyboard_json
    if state not in OPEN_STATES:
        return f"skipped:{state.value}"
    if video_taken(svc, draft_id):
        return "skipped:frozen"

    if line == LYRICS_LINE:
        if state != DraftState.ready_for_review:
            return f"skipped:{state.value}"
        rebuild_lyrics_draft(svc, draft_id, fetch=lyrics_fetch, render=lyrics_render, rerender=True)
        return "lyrics"
    if line == TERMINAL_LINE:
        if state != DraftState.ready_for_review:
            return f"skipped:{state.value}"
        rebuild_terminal_draft(svc, draft_id)
        return "terminal"

    mdir = svc.media_dir(draft_id)
    if state == DraftState.awaiting_voice:
        if not raw:
            return "skipped:no_storyboard"
        sb = load_storyboard(raw)
        if sb.uses_footage:
            return "skipped:footage"
        sb, codes = stored_scenes(svc, draft_id, sb)
        svc.render(
            sb,
            [b.est_seconds for b in sb.beats],
            mdir / PREVIEW,
            svc.preview_preset,
            codes,
            svc.brand_dir,
        )
        with svc.session_factory() as session:
            record_event(session, draft_id, "rerendered", {"what": "preview"})
            session.commit()
        return "preview"

    alignment = mdir / ALIGNMENT
    if not alignment.is_file():
        return "skipped:no_alignment"
    rerender_with_timings(svc, draft_id, _timings(alignment))
    return "final"
