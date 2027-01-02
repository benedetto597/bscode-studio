"""What the art screens show: cards, pieces, final files and the state of each network."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from PIL import Image
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from bscode_studio.art import batches as art_batches
from bscode_studio.art import framing, plans, posts, write
from bscode_studio.art.accounts import art_registry, art_token_usable, load_art_token
from bscode_studio.art.build import (
    cover_at,
    expected_copies,
    format_of,
    is_edit,
    kind_label,
    load_pieces,
    needs_song,
    only_photos,
    post_dir,
    post_label,
)
from bscode_studio.art.calendar import load_rhythm, next_free
from bscode_studio.art.cuts import Cut, Source, cut_limits
from bscode_studio.art.intake import MAX_PIECES, batch_assets
from bscode_studio.art.life import STRENGTHS
from bscode_studio.db.models import ArtAsset, ArtBatch, ArtPost, ArtPostItem, ArtPublication
from bscode_studio.domain.enums import ArtState, Platform, PubStatus
from bscode_studio.lyrics.fragment import clock
from bscode_studio.pipeline.services import Services
from bscode_studio.web.common import PLATFORM_LABELS, fmt_local, input_local, join_es, tz_of

Pieces = list[tuple[ArtPostItem, ArtAsset]]
MOVED = "Se movió de fecha porque el PC estaba apagado"
RECENT = 12  # published posts that the account page lists
DAYS = ("Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom")
NETWORKS = (Platform.instagram, Platform.facebook)
SOUND_OPTIONS = (
    ("video", "El del video"),
    ("link", "Pegar el link de una canción"),
    ("file", "Subir un audio"),
    ("none", "Sin sonido"),
)
EDIT_SOUND_OPTIONS = SOUND_OPTIONS[1:]
LIFE_STRENGTHS = (
    ("soft", "Suave"),
    ("normal", "Normal"),
    ("strong", "Fuerte"),
)


@dataclass(frozen=True)
class Chip:
    label: str
    tone: str
    glyph: str


_NEEDS_SONG = Chip("Falta la canción", "accent", "♪")
_PREPARING = Chip("Preparando…", "accent", "◌")
_FAILED = Chip("Con error", "warn", "⚠")
_CARD_READY = Chip("Lista para aprobar", "ok", "✓")
_CARD_NO_TEXT = Chip("Falta el texto", "warn", "⚠")
_CARD_PREPARING = Chip("Preparando", "accent", "◌")
_CARD_EDITING = Chip("Armando el edit", "accent", "◌")
_CARD_REELING = Chip("Armando el reel", "accent", "◌")
_VIEW_LABELS = {
    "whole": "Obra completa",
    "detail": "Detalle",
    "travel": "Recorrido",
}
FRAME_SIZE = (180, 320)
POST_CHIPS = {
    ArtState.draft: _PREPARING,
    ArtState.preparing: _PREPARING,
    ArtState.ready: Chip("Lista para revisar", "ok", "◆"),
    ArtState.failed: _FAILED,
}
PUB_CHIPS = {
    PubStatus.failed: _FAILED,
    PubStatus.publishing: Chip("Publicando", "accent", "◌"),
    PubStatus.pending: Chip("Programada", "ok", "◷"),
    PubStatus.published: Chip("Publicada", "ok", "✓"),
}


@dataclass(frozen=True)
class Card:
    """A batch or a post in a list."""

    href: str
    thumb: str
    title: str
    detail: str
    chip: Chip | None = None
    note: str = ""
    delete_url: str = ""
    delete_confirm: str = ""


@dataclass(frozen=True)
class BatchCard:
    """One post card in the batch page, with its compact row and one state or action."""

    id: str
    href: str
    thumb: str
    count: int
    kind_short: str
    kind_sr: str
    when: str
    caption: str
    hashtags: str
    state: str
    writing: bool
    needs_song: bool
    chip: Chip | None = None
    error: str = ""
    poll: bool = False


def kind_parts(kind: str, count: int, *, photos_only: bool = False) -> tuple[str, str]:
    """Visible kind name and screen-reader count suffix (e.g. ``('Carrusel', ' de 3')``)."""
    if kind == "carousel":
        return "Carrusel", f" de {count}"
    return kind_label(kind, count, photos_only=photos_only), ""


@dataclass(frozen=True)
class Piece:
    id: str
    number: int
    label: str
    hint: str = ""
    is_video: bool = False
    alt: str = ""
    crop: bool = False
    facebook_reel: bool = False


@dataclass(frozen=True)
class FinalFile:
    url: str
    is_video: bool
    label: str
    poster: str = ""
    note: str = ""


@dataclass(frozen=True)
class NetworkState:
    id: str
    name: str
    chip: Chip
    when: str
    url: str | None
    notice: str | None
    error: str | None


@dataclass(frozen=True)
class CutRow:
    index: int
    number: int
    asset_id: str
    kind: str
    title: str
    detail: str
    seconds: str
    seconds_label: str
    min_seconds: str
    max_seconds: str
    can_shorter: bool
    can_longer: bool
    frames: tuple[str, ...] = ()


@dataclass(frozen=True)
class EditCuts:
    version: int
    versions: list[int]
    version_line: str
    why: str
    total: str
    step: str
    rows: list[CutRow]


@dataclass(frozen=True)
class LifeRow:
    value: str
    name: str
    on: bool


@dataclass(frozen=True)
class LifeView:
    on: bool
    thinking: bool
    moving: str
    strength: str
    rows: list[LifeRow]


def _post_chip(post: ArtPost, pubs: Sequence[ArtPublication]) -> Chip:
    """The state of the post; once approved, that of the network that most needs attention."""
    if post.state is not ArtState.approved:
        return _NEEDS_SONG if needs_song(post) else POST_CHIPS[post.state]
    found = {p.status for p in pubs}
    return next(chip for status, chip in PUB_CHIPS.items() if status in found)


def _piece_label(number: int, asset: ArtAsset) -> str:
    what = f"video de {clock(asset.duration or 0)}" if asset.kind == "video" else "foto"
    return f"Pieza {number}, {what}"


def _pubs(session: Session, post_id: str) -> list[ArtPublication]:
    query = select(ArtPublication).where(ArtPublication.post_id == post_id)
    return list(
        session.scalars(query.order_by(ArtPublication.network.desc(), ArtPublication.part.desc()))
    )


def _post_card(svc: Services, session: Session, post: ArtPost) -> Card:
    pieces, pubs = load_pieces(session, post.id), _pubs(session, post.id)
    when = min((p.scheduled_at for p in pubs), default=None)
    first_line = (post.caption or "").partition("\n")[0]
    return Card(
        href=f"/art/posts/{post.id}",
        thumb=pieces[0][1].id,
        title=post_label(post, pieces),
        detail=fmt_local(when, tz_of(svc)) or first_line,
        chip=_post_chip(post, pubs),
        note=MOVED if post.moved_from and when and post.state is ArtState.approved else "",
    )


def batch_title(svc: Services, batch: ArtBatch) -> str:
    return f"Lote del {fmt_local(batch.created_at, tz_of(svc)).partition(',')[0]}"


@dataclass(frozen=True)
class Entry:
    """An approved post in the calendar, with each network when there is something to say."""

    card: Card
    networks: list[NetworkState]


def _calendar(svc: Services, session: Session, key: str) -> dict[str, list[Entry]]:
    groups: dict[str, list[tuple[datetime, Entry]]] = {
        "failed": [],
        "scheduled": [],
        "published": [],
    }
    for post in session.scalars(
        select(ArtPost).where(ArtPost.account_key == key, ArtPost.state == ArtState.approved)
    ):
        pieces, pubs = load_pieces(session, post.id), _pubs(session, post.id)
        chip = _post_chip(post, pubs)
        name = {"Con error": "failed", "Publicada": "published"}.get(chip.label, "scheduled")
        entry = Entry(
            _post_card(svc, session, post), [_network_state(svc, p, pieces) for p in pubs]
        )
        groups[name].append((min(p.published_at or p.scheduled_at for p in pubs), entry))
    for name, found in groups.items():
        found.sort(key=lambda pair: pair[0], reverse=name == "published")
    return {name: [entry for _, entry in found] for name, found in groups.items()}


def today_line(svc: Services) -> str:
    """One sentence for Hoy: what waits for him in the art accounts; "" without accounts."""
    accounts = art_registry(svc.settings)
    if not accounts:
        return ""
    keys, tz = [a.key for a in accounts], tz_of(svc)
    with svc.session_factory() as session:
        review = session.scalar(
            select(func.count())
            .select_from(ArtPost)
            .where(ArtPost.account_key.in_(keys), ArtPost.state != ArtState.approved)
        )
        mine = ArtPublication.post_id.in_(select(ArtPost.id).where(ArtPost.account_key.in_(keys)))
        failed = session.scalar(
            select(func.count(func.distinct(ArtPublication.post_id))).where(
                mine, ArtPublication.status == PubStatus.failed
            )
        )
        following = session.scalar(
            select(ArtPublication.scheduled_at)
            .where(mine, ArtPublication.status == PubStatus.pending)
            .order_by(ArtPublication.scheduled_at)
            .limit(1)
        )
    parts = [f"{review} por revisar"] if review else []
    if failed:
        parts.append(f"{failed} con error")
    if following:
        today = svc.clock().astimezone(tz).date()
        day = following.astimezone(tz).date()
        near = {today: "hoy", today + timedelta(days=1): "mañana"}.get(day)
        text = f"{near} {following.astimezone(tz):%H:%M}" if near else fmt_local(following, tz)
        parts.append(f"próxima {text}")
    secrets = svc.settings.secrets_dir
    missing = [a.key for a in accounts if not art_token_usable(a, load_art_token(secrets, a.key))]
    if missing:
        parts.append(f"falta autorizar {join_es(missing)}")
    return f"Arte: {', '.join(parts) or 'nada pendiente'}"


def account_ctx(svc: Services, key: str) -> dict[str, Any]:
    accounts = art_registry(svc.settings)
    account = next(a for a in accounts if a.key == key)
    with svc.session_factory() as session:
        review = session.scalars(
            select(ArtPost)
            .where(ArtPost.account_key == key, ArtPost.state != ArtState.approved)
            .order_by(ArtPost.created_at.desc())
        )
        batches = []
        for batch in session.scalars(
            select(ArtBatch).where(ArtBatch.account_key == key).order_by(ArtBatch.created_at.desc())
        ):
            assets = batch_assets(session, batch.id)
            if not assets:
                continue
            count = f"{len(assets)} pieza{'s' if len(assets) != 1 else ''}"
            title = batch_title(svc, batch)
            batches.append(
                Card(
                    href=f"/art/batches/{batch.id}",
                    thumb=assets[0].id,
                    title=batch.note or title,
                    detail=f"{title}, {count}" if batch.note else count,
                    delete_url=f"/art/batches/{batch.id}/delete",
                    delete_confirm=art_batches.delete_question(session, batch, title),
                )
            )
        calendar = _calendar(svc, session, key)
        rhythm = load_rhythm(svc.settings.data_dir, key)
        rhythm_days = join_es([DAYS[n].lower() for n in sorted(set(rhythm.days))])
        rhythm_summary = f"{rhythm_days}, {rhythm.time}" if rhythm_days else rhythm.time
        return {
            "key": key,
            "failed": calendar["failed"],
            "scheduled": calendar["scheduled"],
            "published": calendar["published"][:RECENT],
            "days": [(n, day, n in rhythm.days) for n, day in enumerate(DAYS)],
            "time": rhythm.time,
            "rhythm_summary": rhythm_summary,
            "accounts": [a.key for a in accounts],
            "can_publish": art_token_usable(account, load_art_token(svc.settings.secrets_dir, key)),
            "review": [_post_card(svc, session, p) for p in review],
            "batches": batches,
        }


@dataclass(frozen=True)
class ApproveReady:
    label: str
    confirm: str


@dataclass(frozen=True)
class ApproveResult:
    headline: str
    reasons: list[str]


def _approve_ready_info(
    svc: Services, session: Session, batch: ArtBatch, made: Sequence[ArtPost]
) -> ApproveReady | None:
    now = svc.clock()
    ready: list[tuple[ArtPost, str]] = []
    for post in made:
        if (
            post.state is not ArtState.ready
            or is_edit(post)
            or write.is_writing(post, now)
            or not (post.caption or "").strip()
        ):
            continue
        pieces = load_pieces(session, post.id)
        if not pieces or format_of(post, pieces) not in ("photo", "carousel"):
            continue
        ready.append((post, post_label(post, pieces)))
    if not ready:
        return None
    tz = tz_of(svc)
    need_auto = sum(1 for post, _ in ready if post.scheduled_at is None)
    auto = iter(plans.suggested_dates(svc, batch.account_key, need_auto))
    entries = [
        f"{label}, {fmt_local(post.scheduled_at or next(auto), tz)}" for post, label in ready
    ]
    count = len(ready)
    if count == 1:
        return ApproveReady(
            label="Aprobar la lista",
            confirm=f"¿Aprobar 1 publicación? Saldrá: {entries[0]}",
        )
    return ApproveReady(
        label=f"Aprobar las listas ({count})",
        confirm=f"¿Aprobar {count} publicaciones? Saldrán: {'; '.join(entries)}",
    )


def _build_batch_card(
    post: ArtPost,
    pieces: Pieces,
    pubs: Sequence[ArtPublication],
    when: str,
    now: datetime,
) -> BatchCard:
    edit_post = is_edit(post)
    photos_edit = edit_post and only_photos(pieces)
    fmt = format_of(post, pieces)
    kind = "edit" if edit_post else fmt
    kind_short, kind_sr = kind_parts(kind, len(pieces), photos_only=photos_edit)
    caption = (post.caption or "").strip()
    hashtags = " ".join(post.hashtags or ())
    writing = write.is_writing(post, now)
    wait_song = needs_song(post)

    chip: Chip | None = None
    error = ""
    poll = False
    if post.state is ArtState.approved:
        state = "approved"
        chip = _post_chip(post, pubs)
    elif post.state is ArtState.failed:
        state = "failed"
        chip = _FAILED
        error = post.error or ""
    elif wait_song:
        state = "song"
    elif writing:
        state = "writing"
        poll = True
    elif post.state in (ArtState.draft, ArtState.preparing):
        state = "preparing"
        if edit_post:
            chip = _CARD_REELING if photos_edit else _CARD_EDITING
        else:
            chip = _CARD_PREPARING
        poll = True
    elif not caption:
        state = "no_text"
        chip = _CARD_NO_TEXT
    elif fmt == "reel":
        state = "review_video"
    else:
        state = "ready"
        chip = _CARD_READY

    return BatchCard(
        id=post.id,
        href=f"/art/posts/{post.id}",
        thumb=pieces[0][1].id if pieces else "",
        count=len(pieces),
        kind_short=kind_short,
        kind_sr=kind_sr,
        when=when,
        caption=caption,
        hashtags=hashtags,
        state=state,
        writing=writing,
        needs_song=wait_song,
        chip=chip,
        error=error,
        poll=poll,
    )


def _batch_cards(
    svc: Services, session: Session, batch: ArtBatch, made: Sequence[ArtPost]
) -> list[BatchCard]:
    tz = tz_of(svc)
    now = svc.clock()
    need_auto = sum(
        1 for post in made if post.state is not ArtState.approved and post.scheduled_at is None
    )
    auto = iter(plans.suggested_dates(svc, batch.account_key, need_auto))
    cards: list[BatchCard] = []
    for post in made:
        pieces, pubs = load_pieces(session, post.id), _pubs(session, post.id)
        if post.state is ArtState.approved:
            dt = min((p.published_at or p.scheduled_at for p in pubs), default=None)
        elif post.scheduled_at is not None:
            dt = post.scheduled_at
        else:
            dt = next(auto)
        cards.append(_build_batch_card(post, pieces, pubs, fmt_local(dt, tz), now))
    return cards


def card_ctx(svc: Services, post: ArtPost) -> dict[str, Any]:
    """One post card of a batch plus the approve bar state for OOB replacement."""
    with svc.session_factory() as session:
        batch = session.get(ArtBatch, post.batch_id)
        if batch is None:
            raise LookupError(post.batch_id)
        made = list(
            session.scalars(
                select(ArtPost).where(ArtPost.batch_id == batch.id).order_by(ArtPost.created_at)
            )
        )
        cards = _batch_cards(svc, session, batch, made)
        card = next(c for c in cards if c.id == post.id)
        approve_ready = _approve_ready_info(svc, session, batch, made)
    return {
        "batch_id": batch.id,
        "card": card,
        "approve_ready": approve_ready,
    }


def batch_posts_ctx(
    svc: Services,
    batch: ArtBatch,
    *,
    approved: int | None = None,
    reasons: Sequence[str] = (),
) -> dict[str, Any]:
    """The posts of a batch and, after «Aprobar las listas», what came of it."""
    with svc.session_factory() as session:
        made = list(
            session.scalars(
                select(ArtPost).where(ArtPost.batch_id == batch.id).order_by(ArtPost.created_at)
            )
        )
        cards = _batch_cards(svc, session, batch, made)
        approve_ready = _approve_ready_info(svc, session, batch, made)
    result = None
    if approved is not None:
        if approved == 0:
            headline = "No aprobé ninguna"
        elif approved == 1:
            headline = "Aprobé 1 publicación"
        else:
            headline = f"Aprobé {approved} publicaciones"
        result = ApproveResult(headline=headline, reasons=list(reasons))
    return {
        "batch_id": batch.id,
        "posts": cards,
        "approve_ready": approve_ready,
        "approve_result": result,
    }


def batch_ctx(svc: Services, batch: ArtBatch) -> dict[str, Any]:
    title = batch_title(svc, batch)
    heading = batch.note or title
    with svc.session_factory() as session:
        assets = batch_assets(session, batch.id)
        number = {a.id: n for n, a in enumerate(assets, 1)}
        made = list(
            session.scalars(
                select(ArtPost).where(ArtPost.batch_id == batch.id).order_by(ArtPost.created_at)
            )
        )
        used = {a.id for p in made for _, a in load_pieces(session, p.id)}
        free = [
            Piece(
                a.id,
                number[a.id],
                _piece_label(number[a.id], a),
                hint=f"Muy parecida a la pieza {number[a.similar_to]}"
                if a.similar_to in number
                else "",
                is_video=a.kind == "video",
            )
            for a in assets
            if a.id not in used
        ]
        delete_confirm = art_batches.delete_question(session, batch, title)
    count_text = f"{len(assets)} pieza{'s' if len(assets) != 1 else ''}"
    if batch.note:
        date_text = fmt_local(batch.created_at, tz_of(svc)).partition(",")[0].capitalize()
        meta = f"{date_text} · {count_text}"
    else:
        meta = count_text
    return {
        "batch": batch,
        "title": title,
        "heading": heading,
        "meta": meta,
        "free": free,
        "has_free_video": any(p.is_video for p in free),
        "has_free_photo": any(not p.is_video for p in free),
        "room": MAX_PIECES - len(assets),
        "delete_confirm": delete_confirm,
        **batch_posts_ctx(svc, batch),
    }


def _final_files(svc: Services, post: ArtPost, pieces: Pieces) -> list[FinalFile]:
    """The copies that will be sent, with an address that changes only when they do."""
    folder = post_dir(svc, post)

    def url(name: str) -> str:
        version = (folder / name).stat().st_mtime_ns
        return f"/art/posts/{post.id}/files/{name}?v={version}"

    names = [n for n in expected_copies(post, pieces) if (folder / n).is_file()]
    if "final.mp4" in names:
        poster = url("cover.jpg") if "cover.jpg" in names else ""
        return [FinalFile(url("final.mp4"), True, "Reel", poster)]
    files = []
    for name in names:
        number = int(name[:2])
        if name.endswith(".jpg"):
            alt = pieces[number - 1][0].alt_text or f"Foto {number}"
            files.append(FinalFile(url(name), False, alt))
        else:
            note = "Este sale aparte como reel en Facebook" if "-reel" in name else ""
            files.append(FinalFile(url(name), True, f"Video {number}", note=note))
    return files


def _network_state(svc: Services, pub: ArtPublication, pieces: Pieces) -> NetworkState:
    name = PLATFORM_LABELS[pub.network]
    number = next((n for n, (_, a) in enumerate(pieces, 1) if a.id == pub.part), None)
    return NetworkState(
        id=pub.id,
        name=f"{name}, reel de la pieza {number}" if number else name,
        chip=PUB_CHIPS[pub.status],
        when=fmt_local(pub.published_at or pub.scheduled_at, tz_of(svc)),
        url=pub.url,
        notice=pub.notice,
        error=pub.last_error if pub.status is not PubStatus.published else None,
    )


def _clean_number(value: float, places: int = 3) -> str:
    """Format a number without float noise or trailing zeros."""
    rounded = round(float(value), places) + 0.0
    return f"{rounded:.{places}f}".rstrip("0").rstrip(".")


def _frame_url(
    asset_id: str,
    spot: framing.Spot | None = None,
    scene: framing.Scene | None = None,
) -> str:
    """Address of a 9:16 preview of ``asset_id``: whole work or one camera spot."""
    params: list[str] = []
    if spot is not None:
        params.append(f"x={_clean_number(spot.x, 4)}")
        params.append(f"y={_clean_number(spot.y, 4)}")
        params.append(f"w={_clean_number(spot.width, 4)}")
    if scene is not None:
        numbers = (*scene.work.as_list(), *scene.clean.as_list())
        params.append("scene=" + ",".join(_clean_number(v, 4) for v in numbers))
    query = f"?{'&'.join(params)}" if params else ""
    return f"/art/assets/{asset_id}/frame{query}"


def draw_frame(
    image: Image.Image, view: framing.Framing, photo_size: tuple[int, int]
) -> Image.Image:
    """Render what the reel shows of a photo of ``photo_size``, from a smaller copy of it."""
    sx, sy = image.width / photo_size[0], image.height / photo_size[1]
    left, top, right, bottom = framing.windows(view, photo_size, 1)[0]
    box = (left * sx, top * sy, right * sx, bottom * sy)
    clean = view.scene.clean if view.scene is not None else None
    canvas, (inside,) = framing.cover(image.convert("RGB"), [box], clean)
    return canvas.resize(FRAME_SIZE, Image.Resampling.LANCZOS, box=inside)


def _fmt_sec(seconds: float) -> str:
    """Seconds for display: ``12 s`` or ``12.5 s`` (dot, at most one decimal)."""
    rounded = round(float(seconds), 1)
    if rounded == int(rounded):
        return f"{int(rounded)} s"
    return f"{rounded:.1f} s"


def _edit_cuts(post: ArtPost, pieces: Pieces) -> EditCuts | None:
    if not is_edit(post):
        return None
    edit = post.edit or {}
    current = edit.get("current")
    versions = edit.get("versions") or ()
    raw_cuts = edit.get("cuts") or ()
    ver = next((v for v in versions if v.get("n") == current), None)
    if current is None or ver is None or not raw_cuts:
        return None

    pulse = edit.get("pulse")
    bpm = pulse.get("bpm") if isinstance(pulse, dict) and pulse.get("clear") else None
    step = 60.0 / float(bpm) if bpm and float(bpm) > 0 else 0.5
    by_id = {asset.id: (num, asset) for num, (_, asset) in enumerate(pieces, 1)}
    many = len(pieces) > 1

    rows: list[CutRow] = []
    total = 0.0
    for idx, cut in enumerate(raw_cuts):
        match = by_id.get(cut.get("asset_id"))
        if match is None:
            continue
        piece_num, asset = match
        sec = float(cut["seconds"])
        total += sec
        size = (asset.width, asset.height) if asset.width and asset.height else None
        settled: framing.Framing | None = None
        if asset.kind == "photo":
            parsed = framing.from_dict(cut.get("framing"))
            settled = framing.settle(parsed, size, sec) if size is not None else parsed

        source = Source(
            piece=piece_num,
            asset_id=asset.id,
            kind=asset.kind,
            duration=asset.duration,
            size=size,
        )
        cut_obj = Cut(
            asset_id=asset.id,
            start=float(cut.get("start", 0.0)),
            seconds=sec,
            framing=settled,
        )
        min_sec, max_sec = cut_limits(cut_obj, source)
        if asset.kind != "photo" and asset.duration:
            max_sec = min(max_sec, float(asset.duration))

        shows = (cut.get("shows") or "").strip()
        if asset.kind == "photo":
            view = settled.view if settled is not None else "whole"
            view_name = _VIEW_LABELS[view]
            title = shows or view_name
            said = "" if title == view_name else view_name  # not twice
            piece = f"pieza {piece_num}" if many else ""
            detail = ", ".join(part for part in (said, piece) if part).capitalize()
            scene = settled.scene if settled is not None else None
            if settled is not None and settled.view == "detail" and settled.a is not None:
                frames: tuple[str, ...] = (_frame_url(asset.id, settled.a, scene),)
            elif (
                settled is not None
                and settled.view == "travel"
                and settled.a is not None
                and settled.b is not None
            ):
                frames = (
                    _frame_url(asset.id, settled.a, scene),
                    _frame_url(asset.id, settled.b, scene),
                )
            else:
                frames = (_frame_url(asset.id, scene=scene),)
        else:
            title = shows or _piece_label(piece_num, asset)
            detail = f"Pieza {piece_num}, desde {_moment(float(cut.get('start', 0.0)))}"
            frames = ()

        rows.append(
            CutRow(
                index=idx,
                number=len(rows) + 1,
                asset_id=asset.id,
                kind=asset.kind,
                title=title,
                detail=detail,
                seconds=_clean_number(sec),
                seconds_label=_fmt_sec(sec),
                min_seconds=_clean_number(min_sec),
                max_seconds=_clean_number(max_sec),
                can_shorter=sec - step >= min_sec - 1e-4,
                can_longer=sec + step <= max_sec + 1e-4,
                frames=frames,
            )
        )
    if not rows:
        return None

    by, hint = ver.get("by", ""), (ver.get("hint") or "").strip()
    if by == "hand":
        version_line = f"Versión {current}, con tus cambios"
    elif by == "rules":
        version_line = f"Versión {current}, con reglas fijas"
    elif hint:
        version_line = f"Versión {current}, la pediste así: {hint}"
    else:
        version_line = f"Versión {current}, de Claude"

    return EditCuts(
        version=int(current),
        versions=[int(v["n"]) for v in versions],
        version_line=version_line,
        why=(ver.get("why") or "").strip(),
        total=_fmt_sec(total),
        step=_clean_number(step, 4),
        rows=rows,
    )


def _lower_first(text: str) -> str:
    return text[0].lower() + text[1:] if text else ""


def _upper_first(text: str) -> str:
    return text[0].upper() + text[1:] if text else ""


def _life_view(post: ArtPost, pieces: Pieces) -> LifeView | None:
    if not is_edit(post):
        return None
    edit = post.edit or {}
    if edit.get("current") is None:
        return None
    photo_pieces = [
        (num, asset) for num, (_, asset) in enumerate(pieces, 1) if asset.kind == "photo"
    ]
    if not photo_pieces:
        return None

    raw_life = edit.get("life")
    life = raw_life if isinstance(raw_life, dict) else {}
    on = bool(life.get("on"))
    raw_photos = life.get("photos")
    photos = raw_photos if isinstance(raw_photos, dict) else {}
    raw_strength = life.get("strength")
    strength = raw_strength if raw_strength in STRENGTHS else "normal"

    photo_ids = {asset.id for _, asset in photo_pieces}
    seconds_by_photo: dict[str, float] = {}
    for cut in edit.get("cuts") or ():
        aid = cut.get("asset_id")
        if aid in photo_ids:
            seconds_by_photo[aid] = seconds_by_photo.get(aid, 0.0) + float(cut.get("seconds", 0.0))
    top_photos = sorted(seconds_by_photo, key=seconds_by_photo.__getitem__, reverse=True)[:3]
    thinking = on and (any(aid not in photos for aid in top_photos) if top_photos else not photos)

    with_strokes: list[tuple[int, str, list[dict[str, Any]]]] = []
    for num, asset in photo_pieces:
        entry = photos.get(asset.id)
        strokes = entry.get("strokes") if isinstance(entry, dict) else None
        if isinstance(strokes, list) and strokes:
            with_strokes.append((num, asset.id, strokes))

    many = len(with_strokes) > 1
    rows: list[LifeRow] = []
    moving_names: list[str] = []
    for num, asset_id, strokes in with_strokes:
        for idx, stroke in enumerate(strokes):
            if not isinstance(stroke, dict):
                continue
            raw_name = str(stroke.get("name") or "").strip()
            stroke_on = bool(stroke.get("on", True))
            label = _upper_first(raw_name)
            if many:
                label = f"{label}, pieza {num}"
            rows.append(LifeRow(value=f"{asset_id}:{idx}", name=label, on=stroke_on))
            if stroke_on and raw_name:
                moving_names.append(_lower_first(raw_name))

    return LifeView(
        on=on,
        thinking=thinking,
        moving=join_es(moving_names),
        strength=strength,
        rows=rows,
    )


def state_ctx(svc: Services, post: ArtPost) -> dict[str, Any]:
    """What ``#art-state`` needs (plus the current cuts of an edit)."""
    with svc.session_factory() as session:
        pieces, pubs = load_pieces(session, post.id), _pubs(session, post.id)
    done = post.state in (ArtState.ready, ArtState.approved)
    edit_post = is_edit(post)
    wait_song = needs_song(post)
    return {
        "post": post,
        "url": f"/art/posts/{post.id}",
        "state_chip": _post_chip(post, pubs),
        "waiting": post.state in (ArtState.draft, ArtState.preparing) and not wait_song,
        "needs_song": wait_song,
        "editable": post.state is not ArtState.approved,
        "is_reel": format_of(post, pieces) == "reel",
        "is_edit": edit_post,
        "photos_only": edit_post and only_photos(pieces),
        "cuts": _edit_cuts(post, pieces) if edit_post else None,
        "life": _life_view(post, pieces) if edit_post else None,
        "life_strengths": LIFE_STRENGTHS,
        "files": _final_files(svc, post, pieces) if done else [],
        "notices": posts.notices(svc, post.id),
        "cleaned": done and not post_dir(svc, post).is_dir(),
    }


def _moment(seconds: float | None) -> str:
    """Seconds as he writes them: ``0:02``, or ``0:02.5`` when they are not whole."""
    if seconds is None:
        return ""
    rounded = round(float(seconds), 2)
    if rounded == int(rounded):
        return clock(rounded)
    minutes, rest = divmod(rounded, 60)
    return f"{int(minutes)}:{rest:05.2f}".rstrip("0").rstrip(".")


def _automatic(svc: Services, post: ArtPost) -> datetime:
    """The date that it would get if he approved it now."""
    taken = posts.taken_days(svc, post.account_key, without=post.id)
    rhythm = load_rhythm(svc.settings.data_dir, post.account_key)
    return next_free(svc.clock(), taken, rhythm, tz_of(svc))


def _piece_views(pieces: Pieces) -> list[Piece]:
    return [
        Piece(
            a.id,
            n,
            _piece_label(n, a),
            is_video=a.kind == "video",
            alt=i.alt_text,
            crop=i.crop,
            facebook_reel=i.facebook_reel,
        )
        for n, (i, a) in enumerate(pieces, 1)
    ]


def text_ctx(svc: Services, post: ArtPost, *, pieces: Pieces | None = None) -> dict[str, Any]:
    """What ``#art-text`` needs: either the writing spinner or the text form."""
    if pieces is None:
        with svc.session_factory() as session:
            pieces = load_pieces(session, post.id)
    writing = write.is_writing(post, svc.clock())
    hashtags = " ".join(post.hashtags or ())
    return {
        "post": post,
        "url": f"/art/posts/{post.id}",
        "writing": writing,
        "can_suggest": not writing and not (post.caption or "").strip() and not hashtags,
        "pieces": _piece_views(pieces),
        "text_length": len(posts.full_text(post)),
        "hashtags": hashtags,
    }


def post_ctx(svc: Services, post: ArtPost) -> dict[str, Any]:
    tz = tz_of(svc)
    with svc.session_factory() as session:
        pieces, pubs = load_pieces(session, post.id), _pubs(session, post.id)
        assets = batch_assets(session, post.batch_id)
        mine = {a.id for _, a in pieces}
        busy = set(
            session.scalars(
                select(ArtPostItem.asset_id).where(
                    ArtPostItem.asset_id.in_([a.id for a in assets]),
                    ArtPostItem.post_id != post.id,
                )
            )
        )
        batch = session.get(ArtBatch, post.batch_id)
    sound = post.sound or {}
    edit_post = is_edit(post)
    state = state_ctx(svc, post)
    return {
        **state,
        **text_ctx(svc, post, pieces=pieces),
        "title": post_label(post, pieces),
        "batch": batch,
        "others": [
            Piece(
                a.id,
                n,
                _piece_label(n, a),
                hint="Está en otra publicación: pasaría a esta" if a.id in busy else "",
            )
            for n, a in enumerate(assets, 1)
            if a.id not in mine
        ],
        "sound_options": EDIT_SOUND_OPTIONS if edit_post else SOUND_OPTIONS,
        "sound_opts": {
            "sound": sound.get("kind", "link" if edit_post else "video"),
            "sound_link": sound.get("link", ""),
            "sound_start": sound.get("start", ""),
        },
        "sound_button": (
            (
                "Cambiar la canción"
                if state["cuts"]
                else ("Armar reel" if state["photos_only"] else "Armar edit")
            )
            if edit_post
            else "Poner este sonido"
        ),
        "length": clock(pieces[0][1].duration or 0),
        "trim_start": _moment(post.trim_start),
        "trim_end": _moment(post.trim_end),
        "cover": "" if post.cover_second is None else _clean_number(post.cover_second, 2),
        "cover_placeholder": _clean_number(cover_at(post), 1) if edit_post else "1",
        "networks": [(n.value, PLATFORM_LABELS[n], n.value in post.networks) for n in NETWORKS],
        "when": input_local(post.scheduled_at, tz) if post.scheduled_at else "",
        "automatic": fmt_local(_automatic(svc, post), tz),
        "scheduled": fmt_local(min((p.scheduled_at for p in pubs), default=None), tz),
        "sent": [_network_state(svc, p, pieces) for p in pubs],
        "started": any(posts.pub_started(p) for p in pubs),
    }
