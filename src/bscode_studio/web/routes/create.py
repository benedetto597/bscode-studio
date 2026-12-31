"""Create: hub for terminal art, lyrics, Short ideas, and recent created drafts."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import select

from bscode_studio.db.models import Draft, LocalIdea, Publication
from bscode_studio.domain.enums import DraftState, Platform, PubStatus
from bscode_studio.ideas.local import add_local_idea
from bscode_studio.lyrics import suggest
from bscode_studio.lyrics.source import LyricsError
from bscode_studio.pipeline import lyrics
from bscode_studio.pipeline.board import Bucket, Placement, place
from bscode_studio.pipeline.platforms import active_platforms, paused_platforms
from bscode_studio.pipeline.services import Services
from bscode_studio.storyboard.patterns import PATTERNS, pattern_key
from bscode_studio.web.common import (
    DraftCard,
    build_draft_card,
    flash,
    idea_titles_map,
    queue_of,
    render,
    svc_of,
)

router = APIRouter()

RECENT_LIMIT = 6
RECENT_LINES = ("lyrics", "terminal")


def _recent_cards(svc: Services) -> list[DraftCard]:
    active = active_platforms(svc)
    paused = paused_platforms(svc)
    with svc.session_factory() as session:
        drafts = list(
            session.scalars(
                select(Draft)
                .where(Draft.content_line.in_(RECENT_LINES), Draft.state != DraftState.rejected)
                .order_by(Draft.created_at.desc())
                .limit(RECENT_LIMIT)
            )
        )
        if not drafts:
            return []
        ids = [d.id for d in drafts]
        pubs_by_draft: dict[str, list[Publication]] = {did: [] for did in ids}
        for pub in session.scalars(select(Publication).where(Publication.draft_id.in_(ids))):
            pubs_by_draft[pub.draft_id].append(pub)
        no_sb = [d.id for d in drafts if not d.storyboard_json or d.storyboard_json == "{}"]
        titles = idea_titles_map(session, no_sb)

    cards: list[DraftCard] = []
    for d in drafts:
        pubs = pubs_by_draft[d.id]
        pub_map = {Platform(p.platform): PubStatus(p.status) for p in pubs}
        placement = place(d.state, pub_map, active, paused)
        if placement is None:
            placement = Placement(Bucket.done, (), ())
        cards.append(build_draft_card(svc, d, pubs, placement, paused, idea_titles=titles))
    return cards


def _redirect(request: Request, url: str) -> Response:
    if request.headers.get("hx-request"):
        return Response(status_code=200, headers={"HX-Redirect": url})
    return RedirectResponse(url, status_code=303)


@router.get("/create")
def create_index(request: Request):
    svc = svc_of(request)
    return render(request, "create.html", nav="create", recent=_recent_cards(svc))


@router.get("/create/art")
def create_art(request: Request):
    return render(request, "create_art.html", nav="create")


@router.get("/create/lyrics")
def create_lyrics(request: Request):
    return render(request, "create_lyrics.html", nav="create")


@router.get("/create/idea")
def create_idea(request: Request):
    return render(
        request,
        "create_idea.html",
        nav="create",
        saved=request.query_params.get("ok") == "1",
        patterns=PATTERNS,
    )


@router.post("/ideas")
def add_idea(
    request: Request,
    title: str = Form(""),
    keywords: str = Form(""),
    pattern: str = Form(""),
):
    svc = svc_of(request)
    title = title.strip()[:200]
    if not title:
        return flash(request, "Escribe el tema de la idea.", 422)
    kws = [k.strip() for k in keywords.split(",") if k.strip()][:12]
    line = (svc.settings.enabled_lines or ["educacion"])[0]
    with svc.session_factory() as session:
        add_local_idea(session, title, kws, content_line=line, pattern=pattern_key(pattern))
    return _redirect(request, "/create/idea?ok=1")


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
    return _redirect(request, f"/drafts/{draft_id}")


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
