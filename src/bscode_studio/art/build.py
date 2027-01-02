"""Prepare publish-ready copies for art posts in a temporary folder."""

from __future__ import annotations

import contextlib
import math
import shutil
import tempfile
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from bscode_studio.art import edit, life_ask, prepare
from bscode_studio.art.framing import WHOLE
from bscode_studio.art.intake import ArtError, batch_dir, original_path
from bscode_studio.art.life import STRENGTHS
from bscode_studio.art.life import from_dict as life_from_dict
from bscode_studio.art.motion import Life
from bscode_studio.art.prepare import (
    CAROUSEL_VIDEO_MAX,
    REEL_MAX,
    REEL_SIZE,
    frame_ratio,
    frame_size,
)
from bscode_studio.db.models import ArtAsset, ArtBatch, ArtPost, ArtPostItem, ArtPublication
from bscode_studio.domain.enums import ArtState, PubStatus
from bscode_studio.files import put_in_place
from bscode_studio.lyrics.fragment import parse_clock
from bscode_studio.pipeline.services import Services
from bscode_studio.terminal_art.audio import AudioCut, check_audio, mux
from bscode_studio.terminal_art.fetch import fetch_link
from bscode_studio.terminal_art.spec import TerminalArtError
from bscode_studio.voice.clean import FFmpegError

_REEL_FADE_OUT = 1.0
KEEP_COPIES = timedelta(days=30)


def post_format(kinds: Sequence[str]) -> Literal["photo", "carousel", "reel"]:
    """Derive the publishing format from the ordered asset kinds."""
    if not kinds:
        raise ArtError("Elige al menos una pieza")
    if len(kinds) > 1:
        return "carousel"
    return "reel" if kinds[0] == "video" else "photo"


def is_edit(post: ArtPost) -> bool:
    """Whether ``post`` is an edited multi-clip reel."""
    return post.format == "edit"


def needs_song(post: ArtPost) -> bool:
    """Whether an edited reel is still waiting for a song or explicit silence."""
    return is_edit(post) and (post.sound or {}).get("kind") not in ("link", "file", "none")


def format_of(
    post: ArtPost, pieces: Sequence[tuple[ArtPostItem, ArtAsset]]
) -> Literal["photo", "carousel", "reel"]:
    """Publishing format of a post: edited reels always publish as a reel."""
    if is_edit(post):
        return "reel"
    return post_format([a.kind for _, a in pieces])


def only_photos(pieces: Sequence[tuple[ArtPostItem, ArtAsset]]) -> bool:
    """Whether an edit of ``pieces`` is made by a camera over photos."""
    return bool(pieces) and all(a.kind == "photo" for _, a in pieces)


def kind_label(kind: str, count: int, *, photos_only: bool = False) -> str:
    """Spanish name of a kind of post with ``count`` pieces."""
    if kind == "edit" and photos_only:
        return "Foto con movimiento"
    names = {"photo": "Foto", "reel": "Reel", "edit": "Reel editado"}
    return names.get(kind, f"Carrusel de {count}")


def post_label(post: ArtPost, pieces: Sequence[tuple[ArtPostItem, ArtAsset]]) -> str:
    """What the screens call ``post``."""
    kind = "edit" if is_edit(post) else format_of(post, pieces)
    return kind_label(kind, len(pieces), photos_only=only_photos(pieces))


def cover_at(post: ArtPost) -> float:
    """Second of the reel used as its cover image."""
    if post.cover_second is not None:
        return float(post.cover_second)
    edit_cover = (post.edit or {}).get("cover")
    return float(edit_cover) if edit_cover is not None else 1.0


def post_dir(svc: Services, post: ArtPost) -> Path:
    """Prepared copies folder for a database-backed post."""
    return batch_dir(svc, post.batch_id) / "posts" / post.id


def song_dir(svc: Services, post: ArtPost) -> Path:
    """Stored song folder for a database-backed reel post."""
    return batch_dir(svc, post.batch_id) / "songs" / post.id


def copy_name(position: int, kind: str, *, reel: bool = False) -> str:
    """Filename of a prepared photo or carousel copy (0-indexed position)."""
    prefix = f"{position + 1:02d}"
    if kind == "photo":
        return f"{prefix}.jpg"
    return f"{prefix}-reel.mp4" if reel else f"{prefix}.mp4"


def expected_copies(post: ArtPost, pieces: list[tuple[ArtPostItem, ArtAsset]]) -> list[str]:
    """Filenames that must exist in ``post_dir`` once preparation finishes."""
    if format_of(post, pieces) == "reel":
        return ["final.mp4", "cover.jpg"]
    names: list[str] = []
    for pos, (item, asset) in enumerate(pieces):
        names.append(copy_name(pos, asset.kind))
        if asset.kind == "video" and item.facebook_reel:
            names.append(copy_name(pos, "video", reel=True))
    return names


def only_file(folder: Path) -> Path | None:
    """Return the sole file in ``folder``, or None when absent or ambiguous."""
    files = [p for p in folder.iterdir() if p.is_file()] if folder.is_dir() else []
    return files[0] if len(files) == 1 else None


def parse_start(value: str) -> float:
    """Parse a non-negative clock string like ``"0:07"`` into finite seconds."""
    text = (value or "").strip()
    if not text:
        return 0.0
    if text.startswith("-") or (":" in text and "-" in text):
        raise ArtError("Inicio del sonido: escribe el momento como 0:07")
    try:
        seconds = parse_clock(text)
    except ValueError as exc:
        raise ArtError("Inicio del sonido: escribe el momento como 0:07") from exc
    if seconds is None or not math.isfinite(seconds) or not 0.0 <= seconds < 24 * 3600:
        raise ArtError("Inicio del sonido: escribe el momento como 0:07")
    return seconds


def load_pieces(session: Session, post_id: str) -> list[tuple[ArtPostItem, ArtAsset]]:
    """Load a post's ordered ``(ArtPostItem, ArtAsset)`` pairs."""
    rows = session.execute(
        select(ArtPostItem, ArtAsset)
        .join(ArtAsset, ArtPostItem.asset_id == ArtAsset.id)
        .where(ArtPostItem.post_id == post_id)
        .order_by(ArtPostItem.position)
    ).all()
    return [(item, asset) for item, asset in rows]


def _deliver(src: Path, dst: Path) -> None:
    """Make ``dst`` hold exactly the files of ``src``, even while somebody watches the old ones."""
    dst.mkdir(parents=True, exist_ok=True)
    names = {path.name for path in src.iterdir()}
    for name in names:
        put_in_place(src / name, dst / name)
    for old in dst.iterdir():
        if old.name not in names:
            with contextlib.suppress(PermissionError):
                old.unlink()


def _mark_failed(svc: Services, post_id: str, message: str) -> None:
    with svc.session_factory() as session:
        session.execute(
            update(ArtPost)
            .where(ArtPost.id == post_id, ArtPost.state == ArtState.preparing)
            .values(state=ArtState.failed, error=message, updated_at=svc.clock())
        )
        session.commit()


def _resolve_reel_audio(sound: dict, songs: Path, fetch: Callable[..., Path]) -> AudioCut | None:
    kind = sound.get("kind", "video")
    if kind == "none":
        return None
    path = only_file(songs)
    if path is None:
        if kind == "file":
            raise ArtError("Falta el archivo de audio")
        path = fetch(sound.get("link", ""), songs, audio_only=True)
    cut = AudioCut(path, parse_start(sound.get("start", "")))
    check_audio(cut)
    return cut


def _build_reel(
    src: Path,
    crop: bool,
    sound: dict,
    songs: Path,
    trim_start: float | None,
    trim_end: float | None,
    cover: float,
    tmp_dir: Path,
    work_dir: Path,
    *,
    fetch: Callable[..., Path],
    fit_video: Callable[..., float],
    video_frame: Callable[..., Path],
) -> None:
    sound_kind = sound.get("kind", "video")
    audio_cut = (
        None if sound_kind in ("video", "none") else _resolve_reel_audio(sound, songs, fetch)
    )
    begin = 0.0 if trim_start is None else float(trim_start)
    if sound_kind == "video":
        span = fit_video(
            src, tmp_dir / "final.mp4", REEL_SIZE, crop=crop, start=begin, end=trim_end
        )
    else:
        raw_video = work_dir / "video.mp4"
        span = fit_video(src, raw_video, REEL_SIZE, crop=crop, start=begin, end=trim_end)
        fade = _REEL_FADE_OUT if audio_cut is not None else 0.0
        mux(raw_video, tmp_dir / "final.mp4", span, audio_cut, fade_out=fade)
    cover_sec = max(0.0, min(cover, span))
    video_frame(tmp_dir / "final.mp4", tmp_dir / "cover.jpg", cover_sec)


def _build_edit(
    svc: Services,
    post_id: str,
    pieces: list[tuple[ArtPostItem, ArtAsset]],
    sound: dict,
    songs: Path,
    tmp_dir: Path,
    work_dir: Path,
    *,
    fetch: Callable[..., Path],
    video_frame: Callable[..., Path],
) -> bool:
    audio_cut = _resolve_reel_audio(sound, songs, fetch)
    placed = edit.ensure_cuts(svc, post_id, pieces, audio_cut)
    if placed is None:
        return False
    if not life_ask.ensure_life(svc, post_id, pieces, placed.cuts):
        return False

    with svc.session_factory() as session:
        current = session.get(ArtPost, post_id)
        if current is None or current.state is not ArtState.preparing:
            return False
        saved_edit = dict(current.edit or {})

    raw_life = saved_edit.get("life")
    life_on = isinstance(raw_life, dict) and bool(raw_life.get("on"))
    photos_map = raw_life.get("photos") if life_on else None
    raw_photos = photos_map if isinstance(photos_map, dict) else {}
    life_by_asset: dict[str, Life] = {}
    for asset_id, raw_data in raw_photos.items():
        parsed = life_from_dict(raw_data)
        if parsed is not None and any(stroke.on for stroke in parsed.strokes):
            life_by_asset[asset_id] = parsed

    raw_strength = raw_life.get("strength") if isinstance(raw_life, dict) else None
    strength = STRENGTHS.get(raw_strength, STRENGTHS["normal"])
    pulse = saved_edit.get("pulse")
    beats = (
        tuple(float(t) for t in pulse.get("times") or ())
        if isinstance(pulse, dict) and pulse.get("clear")
        else ()
    )

    by_asset = {
        asset.id: (original_path(svc, asset), asset.kind, item.crop) for item, asset in pieces
    }
    total = sum(placed.frames)
    offset = 0
    takes: list[prepare.Take] = []
    for cut, frames in zip(placed.cuts, placed.frames, strict=True):
        src, kind, crop = by_asset[cut.asset_id]
        if kind == "photo":
            takes.append(
                prepare.Take(
                    src=src,
                    kind="photo",
                    start=cut.start,
                    frames=frames,
                    crop=crop,
                    framing=cut.framing or WHOLE,
                    life=life_by_asset.get(cut.asset_id),
                    strength=strength,
                    at=offset,
                    total=total,
                    beats=beats,
                )
            )
        else:
            takes.append(
                prepare.Take(
                    src=src,
                    kind="video",
                    start=cut.start,
                    frames=frames,
                    crop=crop,
                    framing=None,
                )
            )
        offset += frames
    raw_video = work_dir / "video.mp4"
    span = prepare.join_takes(takes, raw_video, REEL_SIZE, work_dir / "takes")
    fade = _REEL_FADE_OUT if audio_cut is not None else 0.0
    mux(raw_video, tmp_dir / "final.mp4", span, audio_cut, fade_out=fade)

    with svc.session_factory() as session:
        current = session.get(ArtPost, post_id)
        if current is None or current.state is not ArtState.preparing:
            return False
        cover = cover_at(current)
    cover_sec = max(0.0, min(cover, span))
    video_frame(tmp_dir / "final.mp4", tmp_dir / "cover.jpg", cover_sec)
    return True


def build_post(
    svc: Services,
    post_id: str,
    *,
    fetch: Callable[..., Path] = fetch_link,
    fit_photo: Callable[..., Path] = prepare.fit_photo,
    fit_video: Callable[..., float] = prepare.fit_video,
    video_frame: Callable[..., Path] = prepare.video_frame,
) -> None:
    """Build publish-ready copies in a temp folder and swap them in if no edit raced."""
    with svc.session_factory() as session:
        post = session.get(ArtPost, post_id)
        if post is None or post.state in (ArtState.ready, ArtState.approved) or needs_song(post):
            return
        pieces = load_pieces(session, post.id)
        if not pieces:
            return
        post.state = ArtState.preparing
        post.error = None
        post.updated_at = svc.clock()
        target, songs, sound = post_dir(svc, post), song_dir(svc, post), dict(post.sound or {})
        trim_start, trim_end, cover = post.trim_start, post.trim_end, cover_at(post)
        edit_post, fmt = is_edit(post), format_of(post, pieces)
        specs = [
            (pos, original_path(svc, a), a.kind, a.width, a.height, i.crop, i.facebook_reel)
            for pos, (i, a) in enumerate(pieces)
        ]
        db_post_id = post.id
        batch_id = post.batch_id
        session.commit()

    tmp_dir: Path | None = None
    work_dir: Path | None = None
    try:
        tmp_root = svc.settings.data_dir / "tmp"
        tmp_root.mkdir(parents=True, exist_ok=True)
        tmp_dir = Path(tempfile.mkdtemp(prefix=f".tmp-{db_post_id}-", dir=tmp_root))
        work_dir = Path(tempfile.mkdtemp(prefix=f".work-{db_post_id}-", dir=tmp_root))
        if edit_post:
            if not _build_edit(
                svc,
                db_post_id,
                pieces,
                sound,
                songs,
                tmp_dir,
                work_dir,
                fetch=fetch,
                video_frame=video_frame,
            ):
                return
        elif fmt == "reel":
            _, src, _, _, _, crop, _ = specs[0]
            _build_reel(
                src,
                crop,
                sound,
                songs,
                trim_start,
                trim_end,
                cover,
                tmp_dir,
                work_dir,
                fetch=fetch,
                fit_video=fit_video,
                video_frame=video_frame,
            )
        else:
            ratio = frame_ratio(specs[0][3], specs[0][4])
            vid_size = frame_size(ratio, 1080)
            for pos, src, kind, _, _, crop, fb_reel in specs:
                if kind == "photo":
                    fit_photo(src, tmp_dir / copy_name(pos, "photo"), ratio, crop=crop)
                else:
                    fit_video(
                        src,
                        tmp_dir / copy_name(pos, "video"),
                        vid_size,
                        crop=crop,
                        limit=CAROUSEL_VIDEO_MAX,
                    )
                    if fb_reel:
                        fit_video(
                            src,
                            tmp_dir / copy_name(pos, "video", reel=True),
                            REEL_SIZE,
                            crop=crop,
                            limit=REEL_MAX,
                        )

        with svc.session_factory() as session:
            res = session.execute(
                update(ArtPost)
                .where(ArtPost.id == db_post_id, ArtPost.state == ArtState.preparing)
                .values(state=ArtState.ready, error=None, updated_at=svc.clock())
            )
            if res.rowcount != 1:
                session.rollback()
                return
            _deliver(tmp_dir, target)
            session.commit()
    except (ArtError, TerminalArtError, FFmpegError) as exc:
        _mark_failed(svc, db_post_id, str(exc) or "No se pudo preparar la publicación")
    except Exception:
        with svc.session_factory() as session:
            post_exists = session.get(ArtPost, db_post_id) is not None
        if not post_exists:
            return
        _mark_failed(svc, db_post_id, "No se pudo preparar la publicación")
        raise
    finally:
        if tmp_dir is not None:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        if work_dir is not None:
            shutil.rmtree(work_dir, ignore_errors=True)
        with svc.session_factory() as session:
            batch_exists = session.get(ArtBatch, batch_id) is not None
            post_exists = batch_exists and session.get(ArtPost, db_post_id) is not None
        if not batch_exists:
            shutil.rmtree(batch_dir(svc, batch_id), ignore_errors=True)
        elif not post_exists:
            shutil.rmtree(target, ignore_errors=True)
            shutil.rmtree(songs, ignore_errors=True)


def clean_copies(svc: Services, now: datetime) -> int:
    """Remove the copies of what went out everywhere 30 days ago; the originals always stay."""
    cleaned = 0
    with svc.session_factory() as session:
        for post in session.scalars(select(ArtPost).where(ArtPost.state == ArtState.approved)):
            pubs = session.scalars(
                select(ArtPublication).where(ArtPublication.post_id == post.id)
            ).all()
            if not all(
                p.status is PubStatus.published and p.published_at <= now - KEEP_COPIES
                for p in pubs
            ):
                continue
            folder = post_dir(svc, post)
            cleaned += folder.is_dir()
            shutil.rmtree(folder, ignore_errors=True)
            shutil.rmtree(song_dir(svc, post), ignore_errors=True)
    return cleaned
