"""Art posts: assemble batch assets, prepare publish copies, and schedule approval."""

from __future__ import annotations

import math
import re
import shutil
from collections.abc import Callable, Collection, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from bscode_studio.art import edit as art_edit
from bscode_studio.art.build import (
    build_post,
    expected_copies,
    load_pieces,
    only_file,
    parse_start,
    song_dir,
)
from bscode_studio.art.build import copy_name as copy_name
from bscode_studio.art.build import cover_at as cover_at
from bscode_studio.art.build import format_of as format_of
from bscode_studio.art.build import is_edit as is_edit
from bscode_studio.art.build import needs_song as needs_song
from bscode_studio.art.build import post_dir as post_dir
from bscode_studio.art.build import post_format as post_format
from bscode_studio.art.calendar import load_rhythm, next_free
from bscode_studio.art.cuts import MAX_EDIT, MIN_EDIT
from bscode_studio.art.intake import MAX_PIECES, ArtError
from bscode_studio.art.life import STRENGTHS
from bscode_studio.art.prepare import CAROUSEL_VIDEO_MAX, REEL_MAX, REEL_MIN
from bscode_studio.art.prepare import fit_photo as fit_photo
from bscode_studio.art.prepare import fit_video as fit_video
from bscode_studio.art.prepare import video_frame as video_frame
from bscode_studio.art.texts import clean_hashtags
from bscode_studio.art.write import is_writing
from bscode_studio.db.models import (
    ArtAsset,
    ArtBatch,
    ArtPost,
    ArtPostItem,
    ArtPublication,
    new_id,
)
from bscode_studio.domain.enums import ArtState, Platform, PubStatus
from bscode_studio.lyrics.fragment import clock
from bscode_studio.pipeline.services import Services
from bscode_studio.terminal_art.audio import AudioCut, check_audio
from bscode_studio.terminal_art.fetch import check_link, fetch_link
from bscode_studio.terminal_art.spec import TerminalArtError

EDIT_MAX_PIECES = 10
_ART_NETWORKS = (Platform.instagram, Platform.facebook)
DEFAULT_NETWORKS = (Platform.instagram.value, Platform.facebook.value)
_SOUND_KINDS = frozenset({"video", "link", "file", "none"})
_OPEN_STATUSES = (PubStatus.pending, PubStatus.failed)
_EXT_RE = re.compile(r"^\.[a-z0-9]{1,8}$")
_MAX_TEXT_UTF16 = 2200
_MAX_HASHTAGS = 5
_MAX_EDIT_HINT = 200
_STARTED_MSG = "Esta publicación ya empezó a publicarse: ya no se puede cambiar"


@dataclass(frozen=True)
class SoundSpec:
    """Audio selection for a reel post."""

    kind: Literal["video", "link", "file", "none"] = "video"
    link: str = ""
    start: str = ""  # start like "0:07"


def full_text(post: ArtPost) -> str:
    """Caption, blank line, and hashtags as sent to the networks."""
    caption = post.caption or ""
    tags = " ".join(post.hashtags or ())
    return f"{caption}\n\n{tags}" if caption and tags else (caption or tags)


def pub_started(pub: ArtPublication) -> bool:
    """Whether something of it may already be public, so the post can no longer change."""
    if pub.status not in _OPEN_STATUSES:
        return True
    cp = pub.checkpoint or {}
    reel = cp.get("reel")
    return bool(cp.get("sent_at")) or (isinstance(reel, str) and reel.startswith("fbf:"))


def _revoke_approval(session: Session, post: ArtPost) -> None:
    """Refuse if any publication started; otherwise delete all open publications atomically."""
    pubs = list(session.scalars(select(ArtPublication).where(ArtPublication.post_id == post.id)))
    if any(pub_started(p) for p in pubs):
        raise ArtError(_STARTED_MSG)
    if pubs:
        # Repeat the status condition in WHERE so a runner claiming a row concurrently wins.
        res = session.execute(
            delete(ArtPublication).where(
                ArtPublication.post_id == post.id,
                ArtPublication.status.in_(_OPEN_STATUSES),
            )
        )
        if res.rowcount != len(pubs):
            raise ArtError(_STARTED_MSG)


def _back_to_draft(post: ArtPost) -> None:
    """Written even if it was a draft when read: a job may have started preparing it since."""
    post.state, post.error = ArtState.draft, None
    flag_modified(post, "state")


@contextmanager
def _edit_post(
    svc: Services, post_id: str, *, keep_copies: bool = False
) -> Iterator[tuple[Session, ArtPost, list[Path]]]:
    """Load and unlock a post for editing in a single transaction, cleaning files after commit."""
    cleanup: list[Path] = []
    with svc.session_factory() as session:
        post = session.get(ArtPost, post_id)
        if post is None:
            raise ArtError("Esa publicación ya no existe")
        _revoke_approval(session, post)
        yield session, post, cleanup
        if keep_copies:
            if post.state is ArtState.approved:
                post.state = ArtState.ready
        else:
            _back_to_draft(post)
            cleanup.append(post_dir(svc, post))
        post.updated_at = svc.clock()
        session.commit()
    for path in cleanup:
        shutil.rmtree(path, ignore_errors=True)


def _validate_assets(
    session: Session, batch_id: str, asset_ids: list[str], *, edit: bool = False
) -> list[ArtAsset]:
    if not asset_ids:
        raise ArtError("Elige al menos una pieza")
    limit = EDIT_MAX_PIECES if edit else MAX_PIECES
    if len(asset_ids) > limit:
        msg = (
            f"Un reel editado admite hasta {EDIT_MAX_PIECES} piezas"
            if edit
            else f"Una publicación admite hasta {MAX_PIECES} piezas"
        )
        raise ArtError(msg)
    if len(set(asset_ids)) != len(asset_ids):
        raise ArtError("No repitas la misma pieza en una publicación")
    found = {
        a.id: a
        for a in session.scalars(
            select(ArtAsset).where(ArtAsset.batch_id == batch_id, ArtAsset.id.in_(asset_ids))
        )
    }
    if len(found) != len(asset_ids):
        raise ArtError("Alguna pieza no existe o pertenece a otro lote")
    return [found[aid] for aid in asset_ids]


def _reconcile_pieces(
    svc: Services,
    post: ArtPost,
    pieces: list[tuple[ArtPostItem, ArtAsset]],
    cleanup: list[Path],
) -> None:
    """Drop the cuts of removed pieces from an edit, and keep sound consistent."""
    if is_edit(post):
        art_edit.drop_pieces(post, {a.id for _, a in pieces})
    prev_sound = post.sound or {}
    if format_of(post, pieces) != "reel":
        if prev_sound.get("kind") in ("link", "file"):
            post.sound = {"kind": "video", "dropped": True}
            cleanup.append(song_dir(svc, post))
        elif prev_sound.get("kind") != "video":
            post.sound = {"kind": "video"}
    elif prev_sound.get("dropped"):
        post.sound = {"kind": "video"}


def _steal_pieces(
    svc: Services,
    session: Session,
    target_post_id: str,
    asset_ids: list[str],
    now: datetime,
    cleanup: list[Path],
) -> None:
    """Remove ``asset_ids`` from any other posts, compacting or deleting those posts."""
    foreign = list(
        session.scalars(
            select(ArtPostItem).where(
                ArtPostItem.asset_id.in_(asset_ids), ArtPostItem.post_id != target_post_id
            )
        )
    )
    if not foreign:
        return
    by_post: dict[str, list[ArtPostItem]] = {}
    for item in foreign:
        by_post.setdefault(item.post_id, []).append(item)

    for other_id, stolen in by_post.items():
        other = session.get(ArtPost, other_id)
        if other is None:
            continue
        _revoke_approval(session, other)
        for item in stolen:
            session.delete(item)
        session.flush()
        remaining = load_pieces(session, other.id)
        if not remaining:
            cleanup.extend((post_dir(svc, other), song_dir(svc, other)))
            session.delete(other)
        else:
            for pos, (rem_item, _) in enumerate(remaining):
                rem_item.position = pos
            _reconcile_pieces(svc, other, remaining, cleanup)
            _back_to_draft(other)
            other.updated_at = now
            cleanup.append(post_dir(svc, other))
    session.flush()


def _taken_days_in(
    session: Session, account_key: str, tz: ZoneInfo, *, without: str = ""
) -> set[date]:
    stmt = (
        select(ArtPublication.scheduled_at)
        .join(ArtPost, ArtPublication.post_id == ArtPost.id)
        .where(ArtPost.account_key == account_key)
    )
    if without:
        stmt = stmt.where(ArtPublication.post_id != without)
    return {dt.astimezone(tz).date() for dt in session.scalars(stmt)}


def taken_days(svc: Services, account_key: str, *, without: str = "") -> set[date]:
    """Local days with art publications for ``account_key``."""
    tz = ZoneInfo(svc.settings.timezone)
    with svc.session_factory() as session:
        return _taken_days_in(session, account_key, tz, without=without)


def add_post(
    svc: Services,
    session: Session,
    batch: ArtBatch,
    asset_ids: list[str],
    *,
    edit: bool = False,
    caption: str = "",
    hashtags: Sequence[str] = (),
    alt: dict[str, str] | None = None,
    plan_id: str | None = None,
    writing_at: datetime | None = None,
    now: datetime | None = None,
) -> tuple[ArtPost, list[Path]]:
    """Add a draft post to an open session and return it with folders to delete after commit."""
    cleanup: list[Path] = []
    when = svc.clock() if now is None else now
    assets = _validate_assets(session, batch.id, asset_ids, edit=edit)
    if edit:
        art_edit.check_material(assets)
    post = ArtPost(
        id=new_id(),
        batch_id=batch.id,
        account_key=batch.account_key,
        state=ArtState.draft,
        caption=caption,
        hashtags=list(hashtags),
        sound={} if edit else {"kind": "video"},
        format="edit" if edit else None,
        edit={},
        networks=list(DEFAULT_NETWORKS),
        scheduled_at=None,
        plan_id=plan_id,
        writing_at=writing_at,
        created_at=when,
        updated_at=when,
    )
    session.add(post)
    session.flush()
    _steal_pieces(svc, session, post.id, asset_ids, when, cleanup)
    alts = alt or {}
    for pos, aid in enumerate(asset_ids):
        session.add(
            ArtPostItem(post_id=post.id, asset_id=aid, position=pos, alt_text=alts.get(aid, ""))
        )
    return post, cleanup


def _create_post(
    svc: Services,
    batch_id: str,
    asset_ids: list[str],
    *,
    edit: bool = False,
    caption: str = "",
    hashtags: Sequence[str] = (),
    alt: dict[str, str] | None = None,
    writing_at: datetime | None = None,
) -> str:
    with svc.session_factory() as session:
        batch = session.get(ArtBatch, batch_id)
        if batch is None:
            raise ArtError("Ese lote ya no existe")
        post, cleanup = add_post(
            svc,
            session,
            batch,
            asset_ids,
            edit=edit,
            caption=caption,
            hashtags=hashtags,
            alt=alt,
            writing_at=writing_at,
        )
        session.commit()
        post_id = post.id
    for path in cleanup:
        shutil.rmtree(path, ignore_errors=True)
    return post_id


def create_post(
    svc: Services,
    batch_id: str,
    asset_ids: list[str],
    *,
    caption: str = "",
    hashtags: Sequence[str] = (),
    alt: dict[str, str] | None = None,
    writing_at: datetime | None = None,
) -> str:
    """Create a draft post with ``asset_ids`` in order, moving them out of other posts."""
    return _create_post(
        svc,
        batch_id,
        asset_ids,
        caption=caption,
        hashtags=hashtags,
        alt=alt,
        writing_at=writing_at,
    )


def create_edit(
    svc: Services,
    batch_id: str,
    asset_ids: list[str],
    *,
    caption: str = "",
    hashtags: Sequence[str] = (),
    alt: dict[str, str] | None = None,
    writing_at: datetime | None = None,
) -> str:
    """Create a draft edited reel with ``asset_ids`` in order, waiting for a song."""
    return _create_post(
        svc,
        batch_id,
        asset_ids,
        edit=True,
        caption=caption,
        hashtags=hashtags,
        alt=alt,
        writing_at=writing_at,
    )


def set_items(svc: Services, post_id: str, asset_ids: list[str]) -> None:
    """Replace the ordered pieces of a post, moving pieces from other posts if needed."""
    with _edit_post(svc, post_id) as (session, post, cleanup):
        assets = _validate_assets(session, post.batch_id, asset_ids)
        if is_edit(post) and any(a.kind == "video" for a in assets):
            if len(assets) > EDIT_MAX_PIECES:
                raise ArtError(f"Un reel editado admite hasta {EDIT_MAX_PIECES} piezas")
            art_edit.check_material(assets)
        old_items = list(session.scalars(select(ArtPostItem).where(ArtPostItem.post_id == post.id)))
        preserved = {i.asset_id: (i.alt_text, i.crop, i.facebook_reel) for i in old_items}
        _steal_pieces(svc, session, post.id, asset_ids, svc.clock(), cleanup)
        for item in old_items:
            session.delete(item)
        session.flush()
        new_pieces: list[tuple[ArtPostItem, ArtAsset]] = []
        for pos, asset in enumerate(assets):
            alt_text, crop, fb_reel = preserved.get(asset.id, ("", False, False))
            item = ArtPostItem(
                post_id=post.id,
                asset_id=asset.id,
                position=pos,
                alt_text=alt_text,
                crop=crop,
                facebook_reel=fb_reel,
            )
            session.add(item)
            new_pieces.append((item, asset))
        _reconcile_pieces(svc, post, new_pieces, cleanup)


def set_text(
    svc: Services, post_id: str, caption: str, hashtags: list[str], alt: dict[str, str]
) -> None:
    """Update cleaned caption, hashtags, and per-piece alt text (keeps prepared copies)."""
    clean_caption = (caption or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    clean_tags = clean_hashtags(hashtags)
    with _edit_post(svc, post_id, keep_copies=True) as (session, post, _cleanup):
        post.caption = clean_caption
        post.hashtags = clean_tags
        post.writing_at = None
        for item in session.scalars(select(ArtPostItem).where(ArtPostItem.post_id == post.id)):
            if item.asset_id in alt:
                item.alt_text = (alt[item.asset_id] or "").strip()


def set_sound(svc: Services, post_id: str, spec: SoundSpec, file: Path | None = None) -> None:
    """Configure reel audio, validating links, clock start, and uploaded files immediately."""
    move_to: Path | None = None
    with _edit_post(svc, post_id) as (session, post, cleanup):
        pieces = load_pieces(session, post.id)
        if format_of(post, pieces) != "reel":
            raise ArtError("La música es solo para los reels")
        if spec.kind not in _SOUND_KINDS:
            raise ArtError("Elige una opción de sonido")
        if is_edit(post) and spec.kind == "video":
            raise ArtError("Elige una canción o «sin música»")
        start_sec = parse_start(spec.start)
        prev_sound = post.sound or {}
        prev_kind, prev_link = prev_sound.get("kind", "video"), prev_sound.get("link", "")
        songs = song_dir(svc, post)
        cleaned_link = ""
        try:
            if spec.kind == "link":
                cleaned_link = check_link(spec.link)
            elif spec.kind == "file":
                source = (
                    Path(file)
                    if file is not None
                    else (only_file(songs) if prev_kind == "file" else None)
                )
                if source is None or not source.is_file():
                    raise ArtError("Falta el archivo de audio")
                duration = check_audio(AudioCut(source, start_sec))
                if is_edit(post):
                    art_edit.song_room(duration, start_sec)
        except TerminalArtError as exc:
            raise ArtError(str(exc)) from exc

        post.sound = {
            "kind": spec.kind,
            "link": cleaned_link,
            "start": spec.start.strip() if spec.kind in ("link", "file") else "",
        }
        if spec.kind == "file" and file is not None:
            move_to = songs
        elif not (
            (spec.kind == "file" and file is None)
            or (spec.kind == "link" and prev_kind == "link" and cleaned_link == prev_link)
        ):
            cleanup.append(songs)

    if move_to is not None and file is not None:
        src = Path(file)
        if src.resolve().parent != move_to.resolve():
            ext = src.suffix.lower() if _EXT_RE.fullmatch(src.suffix.lower()) else ".bin"
            shutil.rmtree(move_to, ignore_errors=True)
            move_to.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(move_to / f"upload{ext}"))


def set_video(
    svc: Services,
    post_id: str,
    *,
    start: float | None,
    end: float | None,
    cover: float | None,
) -> None:
    """Set trim bounds and cover second for a reel post."""
    with _edit_post(svc, post_id) as (session, post, _cleanup):
        pieces = load_pieces(session, post.id)
        if format_of(post, pieces) != "reel":
            raise ArtError("El recorte y la portada son solo para los reels")
        if is_edit(post):
            if start is not None or end is not None:
                raise ArtError("Un reel editado se corta con la lista de tramos")
            if cover is not None and (
                isinstance(cover, bool) or not math.isfinite(cover) or cover < 0
            ):
                raise ArtError("El segundo de portada debe ser mayor o igual a cero")
            post.cover_second = None if cover is None else float(cover)
            return
        for val in (start, end, cover):
            if val is not None and (isinstance(val, bool) or not math.isfinite(val)):
                raise ArtError("El tramo elegido debe durar al menos 3 segundos")
        duration = float(pieces[0][1].duration or 0.0)
        begin = 0.0 if start is None else float(start)
        stop = duration if end is None else min(float(end), duration)
        if begin < 0 or begin >= duration or min(stop - begin, REEL_MAX) < REEL_MIN:
            raise ArtError("El tramo elegido debe durar al menos 3 segundos")
        if cover is not None and cover < 0:
            raise ArtError("El segundo de portada debe ser mayor o igual a cero")
        post.trim_start = None if start is None else float(start)
        post.trim_end = None if end is None else float(end)
        post.cover_second = None if cover is None else float(cover)


def change_cuts(
    svc: Services, post_id: str, version: int, rows: Sequence[tuple[int, float]]
) -> None:
    """Save a manual version with the reordered and resized cuts from the current edit."""
    with _edit_post(svc, post_id) as (session, post, _cleanup):
        current_edit = post.edit or {}
        current_n = current_edit.get("current")
        if (
            not is_edit(post)
            or isinstance(version, bool)
            or current_n is None
            or current_n != version
        ):
            raise ArtError("El edit cambió: recarga la página")

        shown_cuts = list(current_edit.get("cuts") or ())
        seen: set[int] = set()
        new_cuts: list[dict] = []
        for idx, sec in rows:
            if (
                isinstance(idx, bool)
                or not isinstance(idx, int)
                or not 0 <= idx < len(shown_cuts)
                or idx in seen
                or isinstance(sec, bool)
                or not isinstance(sec, (int, float))
                or not math.isfinite(sec)
                or sec <= 0
            ):
                raise ArtError("No pude leer los tramos: recarga la página")
            seen.add(idx)
            new_cuts.append({**shown_cuts[idx], "seconds": float(sec)})

        total = round(sum(c["seconds"] for c in new_cuts), 2)
        if total < MIN_EDIT or total > MAX_EDIT:
            raise ArtError("Un reel editado dura entre 8 y 60 segundos")

        post.edit = art_edit.add_version(current_edit, new_cuts, by="hand")


def ask_again(svc: Services, post_id: str, hint: str) -> None:
    """Request another Claude version of an edited reel with an optional short instruction."""
    with _edit_post(svc, post_id) as (_session, post, _cleanup):
        current_edit = post.edit or {}
        if not is_edit(post) or current_edit.get("current") is None:
            raise ArtError("Este edit todavía no tiene una versión")
        clean_hint = (hint or "").strip()
        if len(clean_hint) > _MAX_EDIT_HINT:
            raise ArtError(f"La indicación admite hasta {_MAX_EDIT_HINT} caracteres")
        post.edit = {**current_edit, "ask": clean_hint}


def use_version(svc: Services, post_id: str, n: int) -> None:
    """Switch an edited reel back to a kept version number."""
    with _edit_post(svc, post_id) as (_session, post, _cleanup):
        current_edit = post.edit or {}
        versions = current_edit.get("versions") or ()
        if not is_edit(post) or isinstance(n, bool) or not any(v.get("n") == n for v in versions):
            raise ArtError("Esa versión ya no existe")
        post.edit = {**current_edit, "current": int(n), "unanswered": False, "ask": None}


def set_life(svc: Services, post_id: str, on: bool) -> None:
    """Turn stroke motion on or off for an edited reel, keeping saved marks and strength."""
    enable = bool(on)
    with _edit_post(svc, post_id) as (session, post, _cleanup):
        current_edit = post.edit or {}
        if not is_edit(post) or current_edit.get("current") is None:
            raise ArtError("Este edit todavía no tiene una versión")
        if enable:
            pieces = load_pieces(session, post.id)
            if not any(asset.kind == "photo" for _, asset in pieces):
                raise ArtError("Solo los reels con fotos pueden mover sus trazos")
        raw_life = current_edit.get("life")
        life = raw_life if isinstance(raw_life, dict) else {}
        strength = life.get("strength")
        photos = life.get("photos")
        post.edit = {
            **current_edit,
            "life": {
                "on": enable,
                "strength": strength if strength in STRENGTHS else "normal",
                "unanswered": False,
                "nothing": False,
                "photos": dict(photos) if isinstance(photos, dict) else {},
            },
        }


def adjust_life(
    svc: Services,
    post_id: str,
    strength: str,
    on: Collection[tuple[str, int]],
) -> None:
    """Set motion strength and per-stroke flags; an empty selection only turns motion off."""
    with _edit_post(svc, post_id) as (_session, post, _cleanup):
        current_edit = post.edit or {}
        raw_life = current_edit.get("life")
        raw_photos = raw_life.get("photos") if isinstance(raw_life, dict) else None
        if (
            not is_edit(post)
            or not isinstance(raw_life, dict)
            or not isinstance(raw_photos, dict)
            or not raw_photos
        ):
            raise ArtError("Este edit todavía no tiene trazos para ajustar")
        if not isinstance(strength, str) or strength not in STRENGTHS:
            raise ArtError("Esa intensidad de movimiento no es válida")

        selected: set[tuple[str, int]] = set()
        for pair in on:
            if not isinstance(pair, tuple) or len(pair) != 2:
                raise ArtError("Ese trazo ya no existe")
            asset_id, idx = pair
            photo_data = raw_photos.get(asset_id) if isinstance(asset_id, str) else None
            strokes = photo_data.get("strokes") if isinstance(photo_data, dict) else None
            if (
                isinstance(idx, bool)
                or not isinstance(idx, int)
                or not isinstance(strokes, list)
                or not 0 <= idx < len(strokes)
            ):
                raise ArtError("Ese trazo ya no existe")
            selected.add((asset_id, idx))

        if not selected:
            post.edit = {**current_edit, "life": {**raw_life, "on": False}}
            return

        new_photos = {
            asset_id: {
                **photo_data,
                "strokes": [
                    {**stroke, "on": (asset_id, idx) in selected}
                    for idx, stroke in enumerate(photo_data.get("strokes") or ())
                ],
            }
            for asset_id, photo_data in raw_photos.items()
        }
        post.edit = {
            **current_edit,
            "life": {
                **raw_life,
                "on": True,
                "strength": strength,
                "photos": new_photos,
            },
        }


def set_piece(
    svc: Services, post_id: str, asset_id: str, *, crop: bool, facebook_reel: bool
) -> None:
    """Toggle crop and Facebook Reel export for a piece of a post."""
    with _edit_post(svc, post_id) as (session, post, _cleanup):
        item = session.get(ArtPostItem, (post.id, asset_id))
        if item is None:
            raise ArtError("Esa pieza no está en la publicación")
        asset = session.get(ArtAsset, item.asset_id)
        item.crop = bool(crop)
        item.facebook_reel = bool(facebook_reel) and bool(asset and asset.kind == "video")


def set_plan(svc: Services, post_id: str, when: datetime | None, networks: list[Platform]) -> None:
    """Set optional manual publish time and target networks (keeps prepared copies)."""
    cleaned: list[str] = []
    for net in networks:
        try:
            platform = Platform(net)
        except ValueError as exc:
            raise ArtError("Solo se puede publicar en Instagram o Facebook") from exc
        if platform not in _ART_NETWORKS:
            raise ArtError("Solo se puede publicar en Instagram o Facebook")
        if platform.value not in cleaned:
            cleaned.append(platform.value)
    if when is not None:
        when = (
            when.replace(tzinfo=ZoneInfo(svc.settings.timezone)).astimezone(UTC)
            if when.tzinfo is None
            else when.astimezone(UTC)
        )
    with _edit_post(svc, post_id, keep_copies=True) as (_session, post, _cleanup):
        post.scheduled_at = when
        post.networks = cleaned


def prepare_post(svc: Services, post_id: str, fetch: Callable[..., Path] = fetch_link) -> None:
    """Build publish-ready copies in a temp folder and swap them in if no edit raced."""
    build_post(
        svc, post_id, fetch=fetch, fit_photo=fit_photo, fit_video=fit_video, video_frame=video_frame
    )


def _publication_parts(
    post: ArtPost, networks: list[Platform], pieces: list[tuple[ArtPostItem, ArtAsset]]
) -> list[tuple[Platform, str]]:
    fmt = format_of(post, pieces)
    parts: list[tuple[Platform, str]] = []
    if Platform.instagram in networks:
        parts.append((Platform.instagram, "main"))
    if Platform.facebook in networks:
        if fmt in ("photo", "reel") or any(a.kind == "photo" for _, a in pieces):
            parts.append((Platform.facebook, "main"))
        if fmt == "carousel":
            parts.extend(
                (Platform.facebook, a.id)
                for i, a in pieces
                if a.kind == "video" and i.facebook_reel
            )
    return parts


def approve_post(svc: Services, post_id: str) -> datetime:
    """Validate a ready post, schedule its publications, and return the UTC date."""
    now = svc.clock()
    with svc.session_factory() as session:
        post = session.get(ArtPost, post_id)
        if post is None:
            raise ArtError("Esa publicación ya no existe")
        if post.state is not ArtState.ready:
            if post.state is ArtState.approved:
                raise ArtError("Esta publicación ya está aprobada")
            if post.state is ArtState.failed and post.error:
                raise ArtError(f"La preparación falló: {post.error}")
            raise ArtError("Todavía se está preparando la publicación")
        pieces = load_pieces(session, post.id)
        if not pieces:
            raise ArtError("La publicación no tiene piezas")
        folder = post_dir(svc, post)
        if not all((folder / name).is_file() for name in expected_copies(post, pieces)):
            raise ArtError("Faltan las copias preparadas: vuelve a preparar la publicación")
        if not (post.caption or "").strip():
            if is_writing(post, now):
                raise ArtError("Todavía estoy escribiendo el texto")
            raise ArtError("Falta el texto de la publicación")
        utf16_len = len(full_text(post).encode("utf-16-le")) // 2
        if utf16_len > _MAX_TEXT_UTF16:
            raise ArtError(
                f"El texto supera el límite de {_MAX_TEXT_UTF16} caracteres "
                f"({utf16_len}/{_MAX_TEXT_UTF16})"
            )
        if len(post.hashtags or ()) > _MAX_HASHTAGS:
            raise ArtError(f"Usa como máximo {_MAX_HASHTAGS} hashtags")
        networks = [Platform(n) for n in (post.networks or ()) if n in DEFAULT_NETWORKS]
        if not networks:
            raise ArtError("Elige al menos una red para publicar")
        parts = _publication_parts(post, networks, pieces)
        if not parts:
            raise ArtError(
                "Facebook no admite carruseles solo de videos: "
                "marca alguno como reel para Facebook o agrega Instagram"
            )
        if post.scheduled_at is not None:
            when = post.scheduled_at.astimezone(UTC)
            if when <= now.astimezone(UTC):
                raise ArtError("La fecha elegida ya pasó: elige una fecha futura")
        else:
            tz = ZoneInfo(svc.settings.timezone)
            rhythm = load_rhythm(svc.settings.data_dir, post.account_key)
            taken = _taken_days_in(session, post.account_key, tz, without=post.id)
            when = next_free(now, taken, rhythm, tz).astimezone(UTC)

        res = session.execute(
            update(ArtPost)
            .where(ArtPost.id == post.id, ArtPost.state == ArtState.ready)
            .values(state=ArtState.approved, moved_from=None, updated_at=now)
        )
        if res.rowcount != 1:
            raise ArtError("Todavía se está preparando la publicación")
        for network, part in parts:
            session.add(
                ArtPublication(
                    id=new_id(),
                    post_id=post.id,
                    network=network,
                    part=part,
                    status=PubStatus.pending,
                    scheduled_at=when,
                    created_at=now,
                    updated_at=now,
                )
            )
        session.commit()
        return when


def unapprove_post(svc: Services, post_id: str) -> None:
    """Remove pending approval and return the post to ``ready``, keeping its copies."""
    with _edit_post(svc, post_id, keep_copies=True):
        pass


def prepare_again(svc: Services, post_id: str) -> None:
    """Back to ``draft``, so that its copies are made from scratch."""
    with _edit_post(svc, post_id):
        pass


def remove_post(svc: Services, session: Session, post: ArtPost) -> list[Path]:
    """Remove a post and its items in an open session and return folders to delete after commit."""
    _revoke_approval(session, post)
    folders = [post_dir(svc, post), song_dir(svc, post)]
    session.execute(delete(ArtPostItem).where(ArtPostItem.post_id == post.id))
    session.delete(post)
    session.flush()
    return folders


def delete_post(svc: Services, post_id: str) -> None:
    """Delete a post, its rows, copies and song, keeping the untouched original assets."""
    with svc.session_factory() as session:
        post = session.get(ArtPost, post_id)
        if post is None:
            raise ArtError("Esa publicación ya no existe")
        folders = remove_post(svc, session, post)
        session.commit()
    for folder in folders:
        shutil.rmtree(folder, ignore_errors=True)


def notices(svc: Services, post_id: str) -> list[str]:
    """Return user-facing Spanish notices about trims, Facebook exclusions, or removed music."""
    with svc.session_factory() as session:
        post = session.get(ArtPost, post_id)
        if post is None:
            raise ArtError("Esa publicación ya no existe")
        pieces = load_pieces(session, post.id)
    if not pieces:
        return []
    out: list[str] = []
    fmt = format_of(post, pieces)
    if is_edit(post):
        out.extend(art_edit.edit_notices(post, pieces))
    elif fmt == "reel":
        duration = float(pieces[0][1].duration or 0.0)
        begin = post.trim_start or 0.0
        chosen = min(post.trim_end or duration, duration) - begin
        if chosen > REEL_MAX and begin:
            out.append(
                f"El tramo elegido dura {clock(chosen)}: "
                f"se usa {clock(REEL_MAX)} desde {clock(begin)}"
            )
        elif chosen > REEL_MAX:
            out.append(f"El video dura {clock(chosen)}: se usan los primeros {clock(REEL_MAX)}")
    elif fmt == "carousel":
        for pos, (_, asset) in enumerate(pieces):
            if asset.kind == "video" and (asset.duration or 0.0) > CAROUSEL_VIDEO_MAX:
                out.append(
                    f"El video {pos + 1} dura {clock(asset.duration)}: "
                    "en un carrusel se usan los primeros 55 segundos"
                )
        if Platform.facebook.value in (post.networks or ()) and any(
            a.kind == "video" and not i.facebook_reel for i, a in pieces
        ):
            has_photos = any(a.kind == "photo" for _, a in pieces)
            has_reels = any(a.kind == "video" and i.facebook_reel for i, a in pieces)
            if not has_photos and not has_reels:
                out.append(
                    "Facebook no admite carruseles solo de videos: esta publicación no saldrá "
                    "en Facebook salvo que marques algún video como reel"
                )
            elif not has_photos:
                out.append(
                    "Facebook no admite álbumes con video: los videos sin marcar como reel "
                    "no saldrán en Facebook"
                )
            else:
                out.append(
                    "En Facebook el álbum saldrá solo con las fotos: los videos sin marcar "
                    "como reel quedan fuera"
                )
    if (post.sound or {}).get("dropped") and fmt != "reel":
        out.append("Se quitó la música porque la publicación ya no es un reel")
    return out
