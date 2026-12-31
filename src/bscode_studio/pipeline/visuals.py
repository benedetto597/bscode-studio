"""AI backdrops of a draft: which engines it uses, making its pictures, and what went wrong.

A draft with an ``ai_visuals`` event gets them whenever its script is written; any other draft
is left alone. Nothing here may stop a draft: a scene without a picture is the usual scene."""

from __future__ import annotations

import logging
from pathlib import Path

from sqlalchemy import select

from bscode_studio.db.models import Event
from bscode_studio.db.session import record_event
from bscode_studio.pipeline.choice import choice_of, free_styles, record_look, settle
from bscode_studio.pipeline.services import Services
from bscode_studio.pipeline.style_hints import hints_for
from bscode_studio.pipeline.worlds import draw
from bscode_studio.storyboard.schema import Beat, Storyboard
from bscode_studio.visuals.brief import PictureReview, briefs_for, pick_beats
from bscode_studio.visuals.make import Critic
from bscode_studio.visuals.plan import GooglePlan, limits, load_plan
from bscode_studio.visuals.spec import Engine, QuotaExhausted, VisualBrief, VisualError
from bscode_studio.visuals.store import Visual, save_visuals
from bscode_studio.visuals.styles import AUTO, FIRST
from bscode_studio.world.make import world_beats

log = logging.getLogger(__name__)

FAILED_EVENT = "visual_failed"
CHANGED_EVENT = "visual_changed"
MAX_FAILURES = 2  # an engine that is down must not hold the queue for every scene
UNEXPECTED = "No se pudo crear la imagen."
DRAWN_NOTE = (
    "Claude draws this video and code animates it, moved by the words: things fall in, open, fill "
    "up, multiply, break and connect. Write the narration for it: one concrete everyday "
    "comparison (a warehouse, a gate, a conveyor, a tank...) that starts in the first sentence "
    "and grows until the last. Name physical things and what happens to them, with exact verbs "
    "and real numbers. Use `title_card` first and then `scene`, `keyword`, `stat`, `compare`, "
    "`concept_flow`, `list`, `timeline`, `versus` or `cycle`, each where it explains best, with "
    "an `on_screen_text` of 2 to 5 words; code, terminal or a chart only once, and only if the "
    "idea needs it."
)
WORLD_NOTE = (
    "The whole video happens in one miniature 3D world on a table, animated by code: the camera "
    "flies through it while things fall in, open, fill up, multiply, break and connect. Write "
    "the narration for it: one concrete everyday comparison (a warehouse, a gate, a conveyor, a "
    "tank...) that starts in the first sentence and grows until the last, where each new thing "
    "arrives because the previous one was not enough. Name physical things and what happens to "
    "them, with exact verbs and real numbers. Use `title_card` first and then mostly `scene`, "
    "`keyword`, `stat`, `compare` and `concept_flow`, with an `on_screen_text` of 2 to 5 words; "
    "code, terminal or a chart only once, and only if the idea needs it."
)
AI_NOTE = (
    "This video also shows AI illustrations. One fills the opening `title_card`; the others are "
    "one more piece of a later beat: framed in `keyword` or `stat`, or in place of the drawing "
    "of the `hero` in a `scene`. Include at least two of those later beats, and name as `hero` "
    "a concrete object that is worth a picture."
)


def engines_of(svc: Services, draft_id: str) -> frozenset[Engine]:
    """Engines chosen for this draft; empty for an ordinary one."""
    return choice_of(svc, draft_id).engines


def author_note(svc: Services, draft_id: str, note: str | None) -> str | None:
    """Edgar's note, plus what the script author must know when the draft uses pictures."""
    choice = choice_of(svc, draft_id)
    if not choice.engines:
        return note
    extra = AI_NOTE
    if Engine.claude in choice.engines:
        extra = WORLD_NOTE if choice.style(Engine.claude) == "maqueta_3d" else DRAWN_NOTE
    return f"{note}\n\n{extra}" if note else extra


def record_visual(svc: Services, draft_id: str, beat_id: str, note: str | None) -> None:
    """``note``: why the scene has no picture. None: the scene changed as asked."""
    with svc.session_factory() as session:
        if note is None:
            record_event(session, draft_id, CHANGED_EVENT, {"beat_id": beat_id})
        else:
            record_event(session, draft_id, FAILED_EVENT, {"beat_id": beat_id, "note": note})
        session.commit()


def visual_notes(svc: Services, draft_id: str) -> dict[str, str]:
    """Why each scene was left without its picture, by beat id; the last event counts."""
    notes: dict[str, str] = {}
    with svc.session_factory() as session:
        for event in session.scalars(
            select(Event)
            .where(
                Event.draft_id == draft_id,
                Event.type.in_([FAILED_EVENT, CHANGED_EVENT, "regenerate"]),
            )
            .order_by(Event.id)
        ):
            if event.type == "regenerate":
                notes.clear()  # a new script: the old scenes are gone
            elif event.type == FAILED_EVENT:
                notes[event.payload["beat_id"]] = event.payload["note"]
            else:
                notes.pop(event.payload["beat_id"], None)
    return notes


def add_visuals(
    svc: Services, draft_id: str, sb: Storyboard, *, into: Path | None = None, fallback: bool = True
) -> None:
    """Make the pictures of a draft that asked for them. Never raises. ``into``: another folder,
    to look at them before they replace those of the draft. ``fallback``: when Claude cannot, the
    other engines take over."""
    mdir = into or svc.media_dir(draft_id)
    try:
        engines = engines_of(svc, draft_id)
        done = Engine.claude in engines and _add_drawn(svc, draft_id, sb, mdir)
        pictures = engines - {Engine.claude}
        if pictures and not done and (fallback or Engine.claude not in engines):
            _make_all(svc, draft_id, sb, pictures, mdir)
        if into is None and engines:
            record_look(svc, draft_id)
    except Exception as exc:
        log.warning("visuals of draft %s failed: %s", draft_id, type(exc).__name__)


def _add_drawn(svc: Services, draft_id: str, sb: Storyboard, mdir: Path) -> bool:
    """The video drawn by Claude. False: the other engines, if any, take over."""
    try:
        notes = draw(svc, draft_id, sb, mdir)
    except Exception as exc:
        note = str(exc) if isinstance(exc, VisualError) else UNEXPECTED
        log.warning("claude drew nothing for %s: %s", draft_id, type(exc).__name__)
        for beat in world_beats(sb):
            record_visual(svc, draft_id, beat.id, note)
        return False
    for beat_id, note in notes.items():
        record_visual(svc, draft_id, beat_id, note)
    return True


def critic_of(svc: Services, beat: Beat) -> Critic | None:
    """Claude's eye for the pictures of one scene, when the author can see."""
    review = getattr(svc.author, "review_picture", None)
    if not callable(review):
        return None

    def critic(sheet: bytes, brief: VisualBrief, clip: bool) -> PictureReview:
        return review(
            sheet, brief.subject, brief.motion, beat.narration_es, clip, brief.style, brief.move
        )

    return critic


def scene_briefs(
    svc: Services,
    draft_id: str,
    sb: Storyboard,
    beats: list[Beat],
    engines: frozenset[Engine],
    error: str | None = None,
) -> list[VisualBrief]:
    """Ask the author for ``beats`` in the styles of the draft, settling any AUTO choice."""
    choice = choice_of(svc, draft_id)
    asked = {e: choice.style(e) for e in (Engine.gemini, Engine.huggingface) if e in engines}

    def offer(engine: Engine) -> tuple[str, ...]:
        if engine not in asked:
            return (FIRST[engine],)
        return free_styles(svc, draft_id, engine) if asked[engine] == AUTO else (asked[engine],)

    styles, moves = offer(Engine.gemini), offer(Engine.huggingface)
    hints = "\n".join(filter(None, (hints_for(svc, styles), hints_for(svc, moves))))
    briefs = briefs_for(svc.author, sb, beats, error, styles=styles, moves=moves, hints=hints)
    if briefs:
        picked = {Engine.gemini: briefs[0].style, Engine.huggingface: briefs[0].move}
        for engine, wanted in asked.items():
            if wanted == AUTO:
                settle(svc, draft_id, engine, picked[engine])
    return briefs


def may_redraw(svc: Services, engines: frozenset[Engine]) -> bool:
    """A second try spends quota again: with AI Plus there is only one Gemini picture a day."""
    plus = load_plan(svc.settings.data_dir) is GooglePlan.plus
    return not (plus and Engine.gemini in engines)


def _make_all(
    svc: Services, draft_id: str, sb: Storyboard, engines: frozenset[Engine], mdir: Path
) -> None:
    pieces, from_gemini = limits(load_plan(svc.settings.data_dir), engines)
    beats = pick_beats(sb, pieces)
    if svc.visual_maker is None:
        for beat in beats:
            record_visual(svc, draft_id, beat.id, "Los motores de IA no están configurados.")
        return
    made: dict[str, Visual] = {}
    failures, give_up = 0, None
    allowed_hf = Engine.huggingface in engines
    world_failed = bool(visual_notes(svc, draft_id))
    redraw = may_redraw(svc, engines)
    by_id = {b.id: b for b in beats}
    for brief in scene_briefs(svc, draft_id, sb, beats, engines):
        if give_up is not None:
            record_visual(svc, draft_id, brief.beat_id, give_up)
            continue
        allowed = from_gemini > 0
        from_gemini -= allowed  # a try that fails also spends quota
        try:
            made[brief.beat_id] = svc.visual_maker.make(
                brief,
                engines,
                mdir,
                allow_gemini=allowed,
                redraw=redraw,
                critic=critic_of(svc, by_id[brief.beat_id]),
            )
            if world_failed:
                record_visual(svc, draft_id, brief.beat_id, None)  # its note is out of date
        except Exception as exc:
            note = str(exc) if isinstance(exc, VisualError) else UNEXPECTED
            log.warning("no picture for %s/%s: %s", draft_id, brief.beat_id, type(exc).__name__)
            record_visual(svc, draft_id, brief.beat_id, note)
            failures += 1
            # With both engines the quota that ran out is Hugging Face's: Gemini may still draw.
            out_of_quota = isinstance(exc, QuotaExhausted) and not (from_gemini and allowed_hf)
            if out_of_quota or failures >= MAX_FAILURES:
                give_up = note
            continue
        save_visuals(mdir, made)
