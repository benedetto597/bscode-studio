"""Lyrics line: song fragment -> code (author) -> silent typing video -> draft for review.

The video is silent on purpose: Edgar adds the song from each app's licensed library
(TikTok inbox editor, Instagram/Facebook by hand). YouTube starts rejected (optional)."""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, select

from bscode_studio.db.models import Draft, PlatformText, Publication
from bscode_studio.db.session import record_event
from bscode_studio.domain.enums import DraftState, Platform, PubStatus
from bscode_studio.ideas.local import add_local_idea, set_local_status
from bscode_studio.lyrics.code import STYLE_LANGUAGES, LyricsCode, Style, next_style
from bscode_studio.lyrics.fragment import Fragment, clock, parse_clock, pick_fragment
from bscode_studio.lyrics.source import LyricsError, Track, fetch_synced, load_lrc_file
from bscode_studio.metadata.build import build_caption, build_youtube, validate_field
from bscode_studio.pipeline.batch import ERR_LIMIT, fail_draft, short_error
from bscode_studio.pipeline.services import (
    FINAL,
    STORYBOARD,
    THUMB,
    Services,
    claim_draft,
    write_json,
)
from bscode_studio.render.lyrics import render_lyrics_video
from bscode_studio.storyboard.schema import (
    MAX_ON_SCREEN_WORDS,
    Beat,
    PlatformTextDraft,
    SoundCue,
    Storyboard,
)

LINE = "lyrics"
REQUEST = "lyrics_request.json"
CODE_FILE = "lyrics_code.json"
ON_SCREEN_HANDLE = "@bscode.dev"  # IG/TikTok handle; lyrics are not meant for YouTube
LANG_LABEL = {"sql": "SQL", "python": "Python", "javascript": "JavaScript"}


@dataclass
class LyricsRequest:
    artist: str
    title: str
    start: str | None = None  # "0:47" (song time); None = chorus
    end: str | None = None
    style: str = "auto"  # auto | sql | editor
    language: str = "es"
    lrc_path: str | None = None


def _slug_tag(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return "#" + re.sub(r"[^a-z0-9]+", "", ascii_text.lower())[:30]


def _on_screen(code: str) -> str:
    words = code.split()
    return " ".join(words[:MAX_ON_SCREEN_WORDS])


def create_lyrics_draft(svc: Services, req: LyricsRequest) -> str:
    """Insert the draft (``authoring``) and store the request; ``build_lyrics_draft`` fills it."""
    artist, title = req.artist.strip(), req.title.strip()
    if not artist or not title:
        raise LyricsError("artist and title are required")
    if req.style not in ("auto", "sql", "editor"):
        raise LyricsError(f"unknown style {req.style!r}")
    parse_clock(req.start), parse_clock(req.end)  # fail fast on a bad clock
    with svc.session_factory() as session:
        idea = add_local_idea(
            session,
            f"{title} - {artist}",
            [artist, title, LINE],
            content_line=LINE,
            language=req.language,
        )
        set_local_status(session, idea.id, "selected")
        draft = Draft(
            idea_id=idea.id,
            idea_source="manual",
            content_line=LINE,
            state=DraftState.authoring,
            author_used=LINE,
            audio_rights="library_only",
        )
        session.add(draft)
        session.flush()
        record_event(session, draft.id, "idea", {"title_hint": f"{title} - {artist}"})
        session.commit()
        draft_id = draft.id
    mdir = svc.media_dir(draft_id)
    mdir.mkdir(parents=True, exist_ok=True)
    write_json(mdir / REQUEST, asdict(req))
    return draft_id


def _resolve_style(svc: Services, draft_id: str, style: str) -> Style:
    if style in ("sql", "editor"):
        return style  # type: ignore[return-value]
    with svc.session_factory() as session:
        done = session.scalar(
            select(func.count())
            .select_from(Draft)
            .where(
                Draft.content_line == LINE,
                Draft.id != draft_id,
                Draft.state.notin_([DraftState.failed, DraftState.authoring]),
            )
        )
    return next_style(int(done or 0))


def _texts(track: Track, code: LyricsCode, language: str) -> dict[Platform, PlatformTextDraft]:
    lang = LANG_LABEL[code.language]
    title, artist = track.title, track.artist
    body_es = (
        f"«{title}» de {artist}, pero la letra está escrita en {lang}. "
        "¿Qué canción convierto en código después?"
    )
    body_en = f"“{title}” by {artist}, but the lyrics are written in {lang}. Which song next?"
    song = _slug_tag(title)
    es_tags = ["#lyrics", "#programacion", "#codigo", song]
    en_tags = ["#lyrics", "#coding", "#programming", song]
    tags = [t for t in (en_tags if language.startswith("en") else es_tags) if len(t) > 1]
    out: dict[Platform, PlatformTextDraft] = {}
    for platform in Platform:
        out[platform] = PlatformTextDraft(
            title_es=f"{title} pero la letra es {lang}"[:90],
            title_en=f"{title} but the lyrics are {lang}"[:90],
            body_es=body_es,
            body_en=body_en,
            hashtags=(["#shorts"] + tags[:3]) if platform is Platform.youtube else tags,
        )
    return out


def _validate_texts(svc: Services, texts: dict[Platform, PlatformTextDraft]) -> None:
    repo, handle = svc.settings.default_repo_url, svc.settings.handle
    for platform, t in texts.items():
        validate_field(platform, "hashtags", t.hashtags)
        if platform is Platform.youtube:
            yt = build_youtube(t, repo, handle, False)
            validate_field(platform, "title", yt.title_es)
            validate_field(platform, "description", yt.description_es)
        else:
            validate_field(platform, "caption", build_caption(platform, t, repo, handle, False))


def _storyboard(
    track: Track,
    frag: Fragment,
    code: LyricsCode,
    style: Style,
    language: str,
    texts: dict[Platform, PlatformTextDraft],
) -> Storyboard:
    lang = LANG_LABEL[code.language]
    first_code: dict[int, str] = {}
    for line in code.lines:
        first_code.setdefault(line.lyric, line.code)
    beats = []
    for i, ln in enumerate(frag.lines):
        nxt = frag.lines[i + 1].t if i + 1 < len(frag.lines) else frag.duration
        beats.append(
            Beat(
                id=f"l{i + 1}",
                kind="footage",
                params={"path": FINAL},
                narration_es=ln.text,
                narration_en=ln.text,
                on_screen_text=_on_screen(first_code.get(i, "")),
                est_seconds=round(max(nxt - ln.t, 0.5), 2),
            )
        )
    return Storyboard(
        title_es=f"«{track.title}» pero la letra es {lang}",
        title_en=f"“{track.title}” but the lyrics are {lang}",
        hook_es=f"«{track.title}» de {track.artist}, pero en {lang}",
        summary_en=f"{track.title} by {track.artist}, lyrics rewritten as {lang}",
        keywords=[LINE, track.artist, track.title, code.language],
        audio_rights="library_only",
        footage_path=FINAL,
        sound=SoundCue(
            title=track.title,
            artist=track.artist,
            start_seconds=frag.start,
            end_seconds=frag.end,
            style=style,
        ),
        beats=beats,
        platform_texts=texts,
    )


def _write_code(
    svc: Services,
    track: Track,
    lyrics: list[str],
    languages: tuple[str, ...],
    style: Style,
    attempts: int = 2,
) -> LyricsCode:
    """Ask the author, feeding validation errors back (the chain also retries internally)."""
    writer = getattr(svc.author, "write_lyrics_code", None)
    if writer is None:
        raise LyricsError(f"author {svc.author.name!r} cannot write lyrics code")
    error: str | None = None
    for _ in range(attempts):
        try:
            code = writer(track.artist, track.title, lyrics, languages, error=error)
            code.check_against(len(lyrics), style)
            return code
        except (ValueError, ValidationError) as exc:
            error = short_error(exc)
    raise LyricsError(f"author kept returning invalid code: {error}")


def _saved_code(mdir: Path) -> tuple[LyricsCode, Style] | None:
    """The code and style of the last build, if both were saved."""
    code_path, sb_path = mdir / CODE_FILE, mdir / STORYBOARD
    if not (code_path.is_file() and sb_path.is_file()):
        return None
    sound = json.loads(sb_path.read_text(encoding="utf-8")).get("sound") or {}
    style = sound.get("style")
    if style not in STYLE_LANGUAGES:
        return None
    return LyricsCode.model_validate_json(code_path.read_text(encoding="utf-8")), style


def _back_to_review(svc: Services, draft_id: str, message: str) -> None:
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        if draft is None:
            return
        draft.state = DraftState.ready_for_review
        draft.error = message[:ERR_LIMIT]
        record_event(session, draft_id, "rerender_failed", {"error": message[:500]})
        session.commit()


def build_lyrics_draft(
    svc: Services,
    draft_id: str,
    fetch: Callable[[str, str], Track] = fetch_synced,
    render: Callable[..., Path] = render_lyrics_video,
    *,
    rerender: bool = False,
) -> None:
    """Fill an ``authoring`` lyrics draft and move it to ``ready_for_review``.

    ``rerender`` gives an existing draft the current look: it must rebuild from the saved
    ``lyrics_code.json`` and style (never an author call), keeps the platform texts (Edgar
    may have edited them) and, if anything goes wrong or is interrupted, puts the draft
    back in review instead of failing it."""
    mdir = svc.media_dir(draft_id)
    try:
        req = LyricsRequest(**json.loads((mdir / REQUEST).read_text(encoding="utf-8")))
        if req.lrc_path:
            track = load_lrc_file(Path(req.lrc_path), req.artist, req.title)
        else:
            track = fetch(req.artist, req.title)
        frag = pick_fragment(
            track.lines, parse_clock(req.start), parse_clock(req.end), track.duration
        )
        saved = _saved_code(mdir) if rerender else None
        if rerender and saved is None:
            raise LyricsError("no saved lyrics code and style to re-render from")
        style = saved[1] if saved else _resolve_style(svc, draft_id, req.style)
        languages = STYLE_LANGUAGES[style]
        lyric_texts = [ln.text for ln in frag.lines]

        if saved:  # the song source may have changed since the code was written
            saved[0].check_against(len(frag.lines), style)
        code = saved[0] if saved else _write_code(svc, track, lyric_texts, languages, style)
        texts = _texts(track, code, req.language)
        _validate_texts(svc, texts)
        sb = _storyboard(track, frag, code, style, req.language, texts)
        common = dict(
            artist=track.artist,
            title=track.title,
            language=req.language,
            handle=ON_SCREEN_HANDLE,
            brand_dir=svc.brand_dir,
        )
        render(
            code,
            frag,
            style,
            mdir / FINAL,
            poster=mdir / THUMB,
            browsers_path=svc.settings.playwright_browsers_path,
            **common,
        )
        write_json(mdir / STORYBOARD, sb.model_dump(mode="json"))
        write_json(mdir / CODE_FILE, code.model_dump(mode="json"))
    except BaseException as exc:
        if rerender:  # the old video is untouched or already replaced whole: reviewable
            _back_to_review(svc, draft_id, f"re-render failed: {short_error(exc)}")
        elif isinstance(exc, Exception):
            fail_draft(svc, draft_id, f"lyrics failed: {short_error(exc)}")
        raise

    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        assert draft is not None
        draft.storyboard_json = sb.model_dump_json()
        if not rerender:
            session.query(PlatformText).filter(PlatformText.draft_id == draft_id).delete()
            for platform, t in texts.items():
                session.add(
                    PlatformText(
                        draft_id=draft_id,
                        platform=platform,
                        title_es=t.title_es,
                        title_en=t.title_en,
                        body_es=t.body_es,
                        body_en=t.body_en,
                        hashtags=list(t.hashtags),
                    )
                )
        if (
            Platform.youtube in svc.publishers
            and session.scalar(
                select(Publication).where(
                    Publication.draft_id == draft_id, Publication.platform == Platform.youtube
                )
            )
            is None
        ):  # YouTube is optional for lyrics: starts rejected, reopen from the panel
            session.add(
                Publication(
                    draft_id=draft_id,
                    platform=Platform.youtube,
                    status=PubStatus.rejected,
                    adapter="manual",
                )
            )
        session.commit()
        if claim_draft(session, draft_id, [DraftState.authoring], DraftState.ready_for_review):
            record_event(
                session,
                draft_id,
                "lyrics_built",
                {
                    "style": style,
                    "language": code.language,
                    "sound_from": clock(frag.start),
                    "sound_to": clock(frag.end),
                    "lines": len(code.lines),
                },
            )
            session.commit()


def rebuild_lyrics_draft(svc: Services, draft_id: str, **build_kw: Any) -> None:
    """Failed (or unpublished) lyrics draft -> authoring -> built again."""
    with svc.session_factory() as session:
        if not claim_draft(
            session,
            draft_id,
            [DraftState.failed, DraftState.ready_for_review],
            DraftState.authoring,
        ):
            raise LyricsError("draft cannot be rebuilt in its current state")
    build_lyrics_draft(svc, draft_id, **build_kw)


def import_lyrics(svc: Services, req: LyricsRequest) -> str:
    draft_id = create_lyrics_draft(svc, req)
    build_lyrics_draft(svc, draft_id)
    return draft_id
