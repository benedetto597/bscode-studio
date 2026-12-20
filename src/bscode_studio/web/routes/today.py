"""Today: drafts by state, idea queue health, add a manual idea."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select

from bscode_studio.db.models import Draft, Example, LocalIdea
from bscode_studio.domain.enums import DraftState, PubStatus
from bscode_studio.ideas.local import add_local_idea, fetch_local_new
from bscode_studio.ideas.select import count_usable
from bscode_studio.lyrics import suggest
from bscode_studio.lyrics.source import LyricsError
from bscode_studio.pipeline import discard, lyrics
from bscode_studio.pipeline.batch import _recent_keywords
from bscode_studio.pipeline.services import Services
from bscode_studio.web.common import (
    DRAFT_STATE_GLYPHS,
    DRAFT_STATE_LABELS,
    draft_title,
    duration_of,
    flash,
    has_processing,
    in_tiktok_inbox,
    media_names,
    pubs_of,
    queue_of,
    render,
    storyboard_of,
    svc_of,
)

log = logging.getLogger(__name__)
router = APIRouter()

IDEA_LOW = 4
_OPEN_PUBS = {
    PubStatus.pending,
    PubStatus.scheduled,
    PubStatus.publishing,
    PubStatus.manual,
    PubStatus.failed,
}
GROUPS = (
    ("ready_for_review", "Por revisar", "Revisar y aprobar"),
    ("awaiting_voice", "Por grabar", "Grabar voz"),
    ("processing", "En proceso", "Ver avance"),
    ("scheduled", "Por publicar", "Ver publicaciones"),
    ("failed", "Con error", "Ver error"),
)


@dataclass
class Card:
    id: str
    title: str
    state: str
    state_label: str
    state_glyph: str
    duration: str
    thumb: bool
    action: str
    note: str = ""
    can_discard: bool = False
    can_delete: bool = False


def _group_key(state: DraftState, open_pubs: bool) -> str | None:
    if state in (DraftState.authoring, DraftState.processing_voice):
        return "processing"
    if state is DraftState.approved:
        return "scheduled" if open_pubs else None
    if state is DraftState.rejected:
        return None
    return state.value


def usable_ideas(svc: Services) -> int | None:
    """Ideas the next batch could still pick; None if the queue cannot be read."""
    lines = svc.settings.enabled_lines
    try:
        with svc.session_factory() as session:
            known = {(d.idea_id, d.idea_source) for d in session.scalars(select(Draft))}
            candidates = svc.radar.fetch_new(lines) + fetch_local_new(session, lines)
            candidates = [c for c in candidates if (c.id, c.source) not in known]
            return count_usable(candidates, _recent_keywords(session, svc.clock()))
    except Exception:
        log.exception("could not count usable ideas")
        return None


def _today_list_ctx(svc: Services) -> dict:
    groups: dict[str, list[Card]] = {key: [] for key, _, _ in GROUPS}
    actions = {key: action for key, _, action in GROUPS}
    with svc.session_factory() as session:
        drafts = session.scalars(select(Draft).order_by(Draft.created_at.desc()).limit(60))
        for d in drafts:
            pubs = pubs_of(session, d.id)
            state = DraftState(d.state)
            key = _group_key(state, any(PubStatus(p.status) in _OPEN_PUBS for p in pubs))
            if key is None:
                continue
            sb = storyboard_of(d)
            secs = duration_of(d, sb)
            note = ""
            if key == "scheduled":
                inbox = sum(in_tiktok_inbox(p) for p in pubs)
                manual = sum(PubStatus(p.status) is PubStatus.manual for p in pubs) - inbox
                failed = sum(PubStatus(p.status) is PubStatus.failed for p in pubs)
                note = ", ".join(
                    x
                    for x in (
                        f"{manual} a mano" if manual else "",
                        "en tu bandeja de TikTok" if inbox else "",
                        f"{failed} con error" if failed else "",
                    )
                    if x
                )
            groups[key].append(
                Card(
                    id=d.id,
                    title=draft_title(session, d, sb),
                    state=state.value,
                    state_label=DRAFT_STATE_LABELS[state],
                    state_glyph=DRAFT_STATE_GLYPHS[state],
                    duration=f"{secs:.0f} s" if secs else "",
                    thumb=media_names(svc, d.id)["thumb.png"],
                    action=actions[key],
                    note=note or (d.error or "")[:140],
                    can_discard=key == "failed" and discard.discard_blocker(state, pubs) is None,
                    can_delete=key == "failed"
                    and discard.delete_blocker(state, pubs, session.get(Example, d.id)) is None,
                )
            )
        poll = has_processing(session)
    return {
        "groups": [(k, label, groups[k]) for k, label, _ in GROUPS],
        "total": sum(len(v) for v in groups.values()),
        "poll": poll,
    }


@router.get("/")
def today(request: Request):
    svc = svc_of(request)
    ctx = _today_list_ctx(svc)
    usable = usable_ideas(svc)
    return render(
        request,
        "today.html",
        nav="today",
        usable=usable,
        idea_low=usable is not None and usable < IDEA_LOW,
        **ctx,
    )


@router.get("/today/list")
def today_list(request: Request):
    svc = svc_of(request)
    return render(request, "partials/today_list.html", **_today_list_ctx(svc))


@router.post("/ideas")
def add_idea(request: Request, title: str = Form(""), keywords: str = Form("")):
    svc = svc_of(request)
    title = title.strip()[:200]
    if not title:
        return flash(request, "Escribe el tema de la idea.", 422)
    kws = [k.strip() for k in keywords.split(",") if k.strip()][:12]
    line = (svc.settings.enabled_lines or ["educacion"])[0]
    with svc.session_factory() as session:
        add_local_idea(session, title, kws, content_line=line)
    return RedirectResponse("/?idea=ok", status_code=303)


@router.post("/lyrics")
def add_lyrics(
    request: Request,
    artist: str = Form(""),
    title: str = Form(""),
    start: str = Form(""),
    end: str = Form(""),
    style: str = Form("auto"),
    language: str = Form("es"),
    radar_id: str = Form(""),
):
    """New lyrics draft: the draft row exists at once, the job fetches, writes and renders."""
    svc = svc_of(request)
    req = lyrics.LyricsRequest(
        artist=artist.strip()[:120],
        title=title.strip()[:160],
        start=start.strip() or None,
        end=end.strip() or None,
        style=style if style in ("auto", "sql", "editor") else "auto",
        language="en" if language == "en" else "es",
    )
    try:
        draft_id = lyrics.create_lyrics_draft(svc, req)
    except (LyricsError, ValueError) as exc:
        return flash(request, f"No se pudo crear: {exc}", 422)
    if radar_id:  # one-tap suggestion: the radar idea is taken, it leaves the list
        svc.radar.set_status(radar_id.strip()[:64], "selected")
    queue_of(request).submit("lyrics", draft_id, lambda: lyrics.build_lyrics_draft(svc, draft_id))
    return RedirectResponse(f"/drafts/{draft_id}", status_code=303)


def _taken_songs(svc: Services) -> set[tuple[str, str]]:
    """Songs that already have a lyrics draft (local idea title is "{title} - {artist}")."""
    with svc.session_factory() as session:
        titles = session.scalars(
            select(LocalIdea.title_hint).where(LocalIdea.content_line == suggest.LINE)
        ).all()
    taken: set[tuple[str, str]] = set()
    for t in titles:
        title, sep, artist = (t or "").rpartition(" - ")
        if sep:
            taken.add((artist.strip().lower(), title.strip().lower()))
    return taken


@router.get("/lyrics/suggestions")
def lyrics_suggestions(request: Request):
    """Radar lyrics ideas resolved on LRCLIB; only songs WITH synced lyrics are listed."""
    svc = svc_of(request)
    ideas = svc.radar.fetch_new([suggest.LINE])
    items: list[suggest.Suggestion] = []
    if ideas:
        cache = suggest.SuggestionCache(svc.settings.data_dir / "lyrics_suggestions.json")
        search = getattr(request.app.state, "lyrics_search", None)
        now = datetime.now(UTC)
        if search is not None:
            items = suggest.suggest(ideas, cache, search, now, _taken_songs(svc))
        else:
            with suggest.default_client() as client:
                items = suggest.suggest(
                    ideas, cache, suggest.lrclib_search(client), now, _taken_songs(svc)
                )
    return render(request, "partials/lyrics_suggestions.html", items=items, pending=len(ideas))
