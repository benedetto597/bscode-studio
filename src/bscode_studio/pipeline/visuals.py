"""AI backdrops of a draft: which engines it uses, making its pictures, and what went wrong.

A draft with an ``ai_visuals`` event gets them whenever its script is written; any other draft
is left alone. Nothing here may stop a draft: a scene without a picture is the usual scene."""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from bscode_studio.db.models import Event
from bscode_studio.db.session import record_event
from bscode_studio.pipeline.services import Services
from bscode_studio.pipeline.worlds import make_world
from bscode_studio.storyboard.schema import Beat, Storyboard
from bscode_studio.visuals.brief import PictureReview, briefs_for, pick_beats
from bscode_studio.visuals.make import Critic
from bscode_studio.visuals.plan import GooglePlan, limits, load_plan
from bscode_studio.visuals.spec import Engine, QuotaExhausted, VisualBrief, VisualError
from bscode_studio.visuals.store import Visual, save_visuals
from bscode_studio.world.make import world_beats

log = logging.getLogger(__name__)

AI_EVENT = "ai_visuals"
FAILED_EVENT = "visual_failed"
CHANGED_EVENT = "visual_changed"
MAX_FAILURES = 2  # an engine that is down must not hold the queue for every scene
UNEXPECTED = "No se pudo crear la imagen."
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


def engines_in(session: Session, draft_id: str) -> frozenset[Engine]:
    event = session.scalars(
        select(Event)
        .where(Event.draft_id == draft_id, Event.type == AI_EVENT)
        .order_by(Event.id.desc())
    ).first()
    names = event.payload.get("engines", []) if event else []
    return frozenset(e for e in Engine if e.value in names)


def engines_of(svc: Services, draft_id: str) -> frozenset[Engine]:
    """Engines chosen for this draft; empty for an ordinary one."""
    with svc.session_factory() as session:
        return engines_in(session, draft_id)


def author_note(svc: Services, draft_id: str, note: str | None) -> str | None:
    """Edgar's note, plus what the script author must know when the draft uses pictures."""
    engines = engines_of(svc, draft_id)
    if not engines:
        return note
    extra = WORLD_NOTE if Engine.claude in engines else AI_NOTE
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


def add_visuals(svc: Services, draft_id: str, sb: Storyboard) -> None:
    """Make the pictures of a draft that asked for them. Never raises."""
    try:
        engines = engines_of(svc, draft_id)
        if Engine.claude in engines and _add_world(svc, draft_id, sb):
            return
        if pictures := engines - {Engine.claude}:
            _make_all(svc, draft_id, sb, pictures)
    except Exception as exc:
        log.warning("visuals of draft %s failed: %s", draft_id, type(exc).__name__)


def _add_world(svc: Services, draft_id: str, sb: Storyboard) -> bool:
    """The whole video as one 3D world. False: the other engines, if any, take over."""
    try:
        make_world(svc, draft_id, sb)
    except Exception as exc:
        note = str(exc) if isinstance(exc, VisualError) else UNEXPECTED
        log.warning("no world for %s: %s", draft_id, type(exc).__name__)
        for beat in world_beats(sb):
            record_visual(svc, draft_id, beat.id, note)
        return False
    return True


def critic_of(svc: Services, beat: Beat) -> Critic | None:
    """Claude's eye for the pictures of one scene, when the author can see."""
    review = getattr(svc.author, "review_picture", None)
    if not callable(review):
        return None

    def critic(sheet: bytes, brief: VisualBrief, clip: bool) -> PictureReview:
        return review(sheet, brief.subject, brief.motion, beat.narration_es, clip)

    return critic


def may_redraw(svc: Services, engines: frozenset[Engine]) -> bool:
    """A second try spends quota again: with AI Plus there is only one Gemini picture a day."""
    plus = load_plan(svc.settings.data_dir) is GooglePlan.plus
    return not (plus and Engine.gemini in engines)


def _make_all(svc: Services, draft_id: str, sb: Storyboard, engines: frozenset[Engine]) -> None:
    mdir = svc.media_dir(draft_id)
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
    for brief in briefs_for(svc.author, sb, beats):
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
