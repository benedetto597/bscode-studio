"""Terminal line: a reference (file or link) -> character art drawn by the Python on screen.

One silent-or-with-sound loop per draft, always left in review. The author only names things and
writes the post texts; the program is a fixed template, saved in ``art/`` and really executed."""

from __future__ import annotations

import json
import logging
import shutil
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from bscode_studio.authoring.base import AuthorError
from bscode_studio.db.models import Draft, PlatformText
from bscode_studio.db.session import record_event
from bscode_studio.domain.enums import DraftState, Platform
from bscode_studio.ideas.local import add_local_idea, set_local_status
from bscode_studio.lyrics.fragment import parse_clock
from bscode_studio.pipeline.batch import fail_draft, short_error
from bscode_studio.pipeline.lyrics import _back_to_review, _validate_texts
from bscode_studio.pipeline.services import (
    FINAL,
    STORYBOARD,
    TERMINAL_REQUEST,
    THUMB,
    Services,
    claim_draft,
    write_json,
)
from bscode_studio.storyboard.schema import Beat, PlatformTextDraft, Storyboard
from bscode_studio.terminal_art.audio import FADE, AudioCut, check_audio
from bscode_studio.terminal_art.brief import ArtBrief, fallback_brief
from bscode_studio.terminal_art.build import Art, Loop, loop_preview, pick_loop, write_art
from bscode_studio.terminal_art.fetch import check_link, fetch_link
from bscode_studio.terminal_art.render import render_terminal_video
from bscode_studio.terminal_art.source import Reference, probe_reference
from bscode_studio.terminal_art.spec import TerminalArtError

log = logging.getLogger(__name__)

LINE = "terminal"
REQUEST = TERMINAL_REQUEST
BRIEF = "terminal_brief.json"
ART_DIR = "art"
VISUAL_DIR, SOUND_DIR = "reference/visual", "reference/sound"
SOUNDS = ("reference", "link", "file", "none")


@dataclass(frozen=True)
class TerminalRequest:
    subject: str = ""  # what the reference shows, in Edgar's words (optional)
    link: str = ""
    start: str = ""  # "0:07" of the reference; empty = the best loop near its beginning
    sound: str = "reference"
    sound_link: str = ""
    sound_start: str = ""


@dataclass(frozen=True)
class SoundChoice:
    """The sound part of the form; what may change later without a new reference."""

    sound: str = "reference"
    link: str = ""
    start: str = ""
    file: Path | None = None


def _seconds(value: str, what: str) -> float | None:
    try:
        seconds = parse_clock(value)
    except ValueError:
        seconds = -1.0
    if seconds is not None and not 0 <= seconds < 24 * 3600:
        raise TerminalArtError(f"{what}: escribe el momento como 0:07")
    return seconds


def _only_file(folder: Path) -> Path | None:
    files = [p for p in folder.iterdir() if p.is_file()] if folder.is_dir() else []
    return files[0] if len(files) == 1 else None


def _check_start(ref: Reference, start: float | None) -> None:
    if start and ref.kind == "clip" and start > ref.duration - 1:
        raise TerminalArtError(f"El video dura {ref.duration:.0f} s: elige un momento anterior")


def _check_sound(choice: SoundChoice, *, saved: Path | None = None) -> None:
    if choice.sound not in SOUNDS:
        raise TerminalArtError("Elige una opción de sonido")
    start = _seconds(choice.start, "Inicio del sonido")
    if choice.sound == "link":
        check_link(choice.link)
    elif choice.sound == "file":
        path = choice.file or saved
        if path is None:
            raise TerminalArtError("Falta el archivo de audio")
        check_audio(AudioCut(path, start or 0.0))


def _store(src: Path, folder: Path) -> None:
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    shutil.move(str(src), folder / f"upload{src.suffix.lower()}")


def load_request(svc: Services, draft_id: str) -> TerminalRequest:
    raw = json.loads((svc.media_dir(draft_id) / REQUEST).read_text(encoding="utf-8"))
    return TerminalRequest(**raw)


def create_terminal_draft(
    svc: Services,
    *,
    subject: str = "",
    link: str = "",
    file: Path | None = None,
    start: str = "",
    sound: SoundChoice | None = None,
) -> str:
    """Check everything that can be checked now, then insert the draft (``authoring``).

    ``file`` and ``sound.file`` are moved into the draft. Raises ``TerminalArtError``."""
    sound = sound or SoundChoice()
    subject = " ".join(subject.split())[:80]
    if (file is None) == (not link.strip()):
        raise TerminalArtError("Sube un archivo o pega un link (solo uno de los dos)")
    begin = _seconds(start, "Momento del video")
    if file is None:
        link = check_link(link)
    else:
        _check_start(probe_reference(file), begin)
    _check_sound(sound)
    title = subject or "Arte en terminal"
    with svc.session_factory() as session:
        idea = add_local_idea(session, title, [LINE, "python"], content_line=LINE, language="es")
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
        record_event(session, draft.id, "idea", {"title_hint": title})
        session.commit()
        draft_id = draft.id
    mdir = svc.media_dir(draft_id)
    mdir.mkdir(parents=True, exist_ok=True)
    if file is not None:
        _store(file, mdir / VISUAL_DIR)
    if sound.file is not None and sound.sound == "file":
        _store(sound.file, mdir / SOUND_DIR)
    req = TerminalRequest(
        subject=subject,
        link=link,
        start=start.strip(),
        sound=sound.sound,
        sound_link=sound.link.strip() if sound.sound == "link" else "",
        sound_start=sound.start.strip(),
    )
    write_json(mdir / REQUEST, asdict(req))
    return draft_id


def change_options(svc: Services, draft_id: str, *, start: str, sound: SoundChoice) -> None:
    """Another moment or another sound for the same reference; rebuild afterwards."""
    mdir = svc.media_dir(draft_id)
    req = load_request(svc, draft_id)
    begin = _seconds(start, "Momento del video")
    visual = _only_file(mdir / VISUAL_DIR)
    if visual is not None:
        _check_start(probe_reference(visual), begin)
    kept = _only_file(mdir / SOUND_DIR) if req.sound == "file" else None
    _check_sound(sound, saved=kept)
    if sound.sound == "file" and sound.file is not None:
        _store(sound.file, mdir / SOUND_DIR)
    elif sound.sound != req.sound or sound.link.strip() != req.sound_link:
        shutil.rmtree(mdir / SOUND_DIR, ignore_errors=True)
    new = replace(
        req,
        start=start.strip(),
        sound=sound.sound,
        sound_link=sound.link.strip() if sound.sound == "link" else "",
        sound_start=sound.start.strip(),
    )
    write_json(mdir / REQUEST, asdict(new))


def _brief(svc: Services, mdir: Path, loop: Loop, req: TerminalRequest) -> ArtBrief:
    """The saved names and texts, or new ones. Without an author the draft is still made."""
    path = mdir / BRIEF
    if path.is_file():
        return ArtBrief.model_validate_json(path.read_text(encoding="utf-8"))
    describe = getattr(svc.author, "describe_reference", None)
    brief = None
    if describe is not None:
        try:
            brief = describe(loop_preview(loop), req.subject)
        except (AuthorError, ValueError) as exc:
            log.warning("no author could describe the reference: %s", exc)
    brief = brief or fallback_brief(req.subject)
    write_json(path, brief.model_dump(mode="json"))
    return brief


def _sound(mdir: Path, req: TerminalRequest, ref: Reference, art: Art, fetch: Any):
    """The sound to mix in, or None when it is added in each app."""
    begin = _seconds(req.sound_start, "Inicio del sonido")
    if req.sound == "none" or (req.sound == "reference" and not ref.has_audio):
        return None
    if req.sound == "reference":
        if begin is None:  # follow the picture, unless too little sound is left after it
            begin = min(art.start, max(0.0, ref.duration - art.seconds - FADE))
        cut = AudioCut(ref.path, begin)
    else:
        path = _only_file(mdir / SOUND_DIR)
        if path is None:
            if req.sound == "file":
                raise TerminalArtError("Falta el archivo de audio")
            path = fetch(req.sound_link, mdir / SOUND_DIR, audio_only=True)
        cut = AudioCut(path, begin or 0.0)
    check_audio(cut)
    return cut


def _texts(brief: ArtBrief) -> dict[Platform, PlatformTextDraft]:
    tags = list(dict.fromkeys(["#python", "#programacion", "#asciiart", f"#{brief.tag}"]))
    return {
        platform: PlatformTextDraft(
            title_es=brief.title_es,
            title_en=brief.title_en,
            body_es=brief.body_es,
            body_en=brief.body_en,
            hashtags=["#shorts", *tags] if platform is Platform.youtube else tags,
        )
        for platform in Platform
    }


def _storyboard(brief: ArtBrief, art: Art, texts: dict, has_sound: bool) -> Storyboard:
    return Storyboard(
        title_es=brief.title_es,
        title_en=brief.title_en,
        hook_es=brief.title_es,
        summary_en=brief.body_en,
        keywords=[LINE, "python", brief.tag],
        audio_rights="original" if has_sound else "library_only",
        footage_path=FINAL,
        beats=[
            Beat(
                id="loop",
                kind="footage",
                params={"path": FINAL},
                narration_es=brief.title_es,
                narration_en=brief.title_en,
                on_screen_text="",
                est_seconds=art.seconds,
            )
        ],
        platform_texts=texts,
    )


def build_terminal_draft(
    svc: Services,
    draft_id: str,
    fetch: Callable[..., Path] = fetch_link,
    render: Callable[..., Path] = render_terminal_video,
) -> None:
    """Fill an ``authoring`` draft and move it to ``ready_for_review``.

    A draft that already had a video keeps its texts, and goes back to review with the old
    video if the new one cannot be made."""
    mdir = svc.media_dir(draft_id)
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        had_video = bool(draft and draft.storyboard_json) and (mdir / FINAL).is_file()
    try:
        req = load_request(svc, draft_id)
        visual = _only_file(mdir / VISUAL_DIR) or fetch(req.link, mdir / VISUAL_DIR)
        ref = probe_reference(visual)
        start = _seconds(req.start, "Momento del video")
        _check_start(ref, start)
        loop = pick_loop(ref, start)
        brief = _brief(svc, mdir, loop, req)
        texts = _texts(brief)
        _validate_texts(svc, texts)
        art = write_art(loop, brief.names, mdir / ART_DIR, brand=svc.brand)
        sound = _sound(mdir, req, ref, art, fetch)
        sb = _storyboard(brief, art, texts, sound is not None)
        render(art.script, mdir / FINAL, brand_dir=svc.brand_dir, poster=mdir / THUMB, audio=sound)
        write_json(mdir / STORYBOARD, sb.model_dump(mode="json"))
    except BaseException as exc:
        message = str(exc) if isinstance(exc, TerminalArtError) else short_error(exc)
        if had_video:
            _back_to_review(svc, draft_id, f"No se pudo rehacer: {message}")
        elif isinstance(exc, Exception):
            fail_draft(svc, draft_id, message)
        raise

    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        assert draft is not None
        draft.storyboard_json = sb.model_dump_json()
        draft.audio_rights = sb.audio_rights
        draft.error = None
        if not had_video:
            session.query(PlatformText).filter(PlatformText.draft_id == draft_id).delete()
            for platform, t in texts.items():
                session.add(PlatformText(draft_id=draft_id, platform=platform, **t.model_dump()))
        session.commit()
        if claim_draft(session, draft_id, [DraftState.authoring], DraftState.ready_for_review):
            record_event(
                session,
                draft_id,
                "terminal_built",
                {"seconds": art.seconds, "from": round(art.start, 2), "sound": req.sound},
            )
            session.commit()


def rebuild_terminal_draft(svc: Services, draft_id: str, **build_kw: Any) -> None:
    """Failed (or unpublished) terminal draft -> authoring -> built again."""
    with svc.session_factory() as session:
        states = [DraftState.failed, DraftState.ready_for_review]
        if not claim_draft(session, draft_id, states, DraftState.authoring):
            raise TerminalArtError("El borrador no se puede rehacer en su estado actual")
    build_terminal_draft(svc, draft_id, **build_kw)
