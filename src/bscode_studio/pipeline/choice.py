"""Which engines and styles a draft uses, and the style its video ended up with.

``ai_visuals`` keeps what Edgar chose plus, once it is known, what "Automático" became;
``visual_style`` keeps what the finished video really shows, for the studio to learn from."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace

from sqlalchemy import select
from sqlalchemy.orm import Session

from bscode_studio.db.models import Draft, Event
from bscode_studio.db.session import record_event
from bscode_studio.domain.enums import DraftState
from bscode_studio.pipeline.services import Services
from bscode_studio.visuals.spec import Engine
from bscode_studio.visuals.store import Visual, load_visuals
from bscode_studio.visuals.styles import AUTO, FIRST, keys, options

AI_EVENT = "ai_visuals"
STYLE_EVENT = "visual_style"
LAST_VIDEOS = 12  # how far back the last styles are looked for


@dataclass(frozen=True)
class Choice:
    engines: frozenset[Engine] = frozenset()
    asked: Mapping[Engine, str] = field(default_factory=dict)
    used: Mapping[Engine, str] = field(default_factory=dict)  # what each AUTO became

    def style(self, engine: Engine) -> str:
        """The style to draw with; AUTO when it is still to be decided."""
        asked = self.asked.get(engine, AUTO)
        return self.used.get(engine, AUTO) if asked == AUTO else asked

    def payload(self) -> dict:
        return {
            "engines": sorted(self.engines),
            "styles": {e.value: s for e, s in sorted(self.asked.items())},
            "used": {e.value: s for e, s in sorted(self.used.items())},
        }


@dataclass(frozen=True)
class Look:
    """What the video shows. Empty: the usual scenes, or no clip that moves."""

    scenes: str = ""
    clips: str = ""


def _styles(raw: object) -> dict[Engine, str]:
    """Saved styles; one that no longer exists is automatic again."""
    pairs = raw.items() if isinstance(raw, dict) else ()
    return {e: s if s in keys(e) else AUTO for e in Engine for name, s in pairs if name == e.value}


def _last(session: Session, draft_id: str, kind: str) -> dict | None:
    event = session.scalars(
        select(Event)
        .where(Event.draft_id == draft_id, Event.type == kind)
        .order_by(Event.id.desc())
    ).first()
    return event.payload if event else None


def choice_in(session: Session, draft_id: str) -> Choice:
    """Empty for an ordinary draft."""
    payload = _last(session, draft_id, AI_EVENT)
    if payload is None:
        return Choice()
    engines = frozenset(e for e in Engine if e.value in payload.get("engines", []))
    if "styles" not in payload:  # made before there were styles
        return Choice(engines, {e: FIRST[e] for e in engines})
    used = {e: s for e, s in _styles(payload.get("used")).items() if s != AUTO}
    return Choice(engines, _styles(payload["styles"]), used)


def choice_of(svc: Services, draft_id: str) -> Choice:
    with svc.session_factory() as session:
        return choice_in(session, draft_id)


def save_choice(session: Session, draft_id: str, choice: Choice) -> None:
    if choice_in(session, draft_id) != choice:
        record_event(session, draft_id, AI_EVENT, choice.payload())


def settle(svc: Services, draft_id: str, engine: Engine, key: str) -> None:
    """``key`` is what "Automático" became: from now on the draft keeps it."""
    with svc.session_factory() as session:
        choice = choice_in(session, draft_id)
        save_choice(session, draft_id, replace(choice, used={**choice.used, engine: key}))
        session.commit()


def look_in(session: Session, draft_id: str) -> Look:
    payload = _last(session, draft_id, STYLE_EVENT)
    if payload is not None:
        return Look(payload.get("scenes", ""), payload.get("clips", ""))
    choice = choice_in(session, draft_id)
    if Engine.claude in choice.engines:  # a video from before the styles
        return Look(choice.style(Engine.claude).replace(AUTO, ""))
    return Look(FIRST[Engine.gemini] if choice.engines else "")


def look_of(choice: Choice, visuals: Mapping[str, Visual]) -> Look:
    """Read from the pictures that exist: an engine that failed leaves no style."""
    made = [v for v in visuals.values() if v.engine != "upload"]
    if any(v.engine == Engine.claude for v in made):
        return Look(choice.style(Engine.claude))
    if not made:
        return Look()
    scenes = next((v.style for v in made if v.style), FIRST[Engine.gemini])
    before = FIRST[Engine.huggingface] if any(v.frames for v in made) else ""
    return Look(scenes, next((v.move for v in made if v.move), before))


def record_look(svc: Services, draft_id: str) -> None:
    """After the pictures of a draft change, in any way."""
    visuals = load_visuals(svc.media_dir(draft_id))
    with svc.session_factory() as session:
        look = look_of(choice_in(session, draft_id), visuals)
        if _last(session, draft_id, STYLE_EVENT) is None or look_in(session, draft_id) != look:
            payload = {"scenes": look.scenes, "clips": look.clips}
            record_event(session, draft_id, STYLE_EVENT, payload)
            session.commit()


def free_styles(svc: Services, draft_id: str, engine: Engine) -> tuple[str, ...]:
    """What "Automático" may choose now, without the styles of the last videos nor the one the
    draft already has: who asks again wants to see another."""

    def of(look: Look) -> str:
        return look.clips if engine is Engine.huggingface else look.scenes

    recent: list[str] = []
    with svc.session_factory() as session:
        drafts = session.scalars(
            select(Draft.id)
            .join(Event, Event.draft_id == Draft.id)
            .where(
                Event.type == AI_EVENT,
                Draft.id != draft_id,
                Draft.state.not_in([DraftState.rejected, DraftState.failed]),
            )
            .group_by(Draft.id)
            .order_by(Draft.created_at.desc())
            .limit(LAST_VIDEOS)
        )
        for other in list(drafts):
            recent.append(of(look_in(session, other)))
        shown = _last(session, draft_id, STYLE_EVENT) is not None
        now = of(look_in(session, draft_id)) if shown else ""
    return tuple(key for key in options(engine, recent) if key != now)
