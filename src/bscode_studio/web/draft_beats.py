"""Beat timeline, custom scene fallbacks and learning explanation for the draft view."""

from __future__ import annotations

import json
from dataclasses import dataclass

from sqlalchemy import select

from bscode_studio.db.models import Draft, Event, Publication
from bscode_studio.domain.enums import DraftState
from bscode_studio.learning import explain
from bscode_studio.learning.brief import ASKED, EXPLOIT, EXPLORE
from bscode_studio.learning.store import Learned, scripted_storyboard
from bscode_studio.learning.traits import traits_of
from bscode_studio.pipeline.custom_scenes import refused_scenes
from bscode_studio.pipeline.services import CUSTOM_CODE
from bscode_studio.storyboard.schema import Storyboard
from bscode_studio.voice.align import LOW_CONFIDENCE
from bscode_studio.web.common import alignment_of, pubs_of, storyboard_of, video_frozen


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


def beats_ctx(svc, session, draft: Draft) -> dict:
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


def why(session, draft: Draft, learned: Learned | None) -> Why | None:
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
