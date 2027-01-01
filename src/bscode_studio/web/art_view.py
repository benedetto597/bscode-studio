"""What the art screens show: cards, pieces, final files and the state of each network."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from bscode_studio.art import posts
from bscode_studio.art.accounts import art_registry, art_token_usable, load_art_token
from bscode_studio.art.build import expected_copies, format_of, load_pieces, needs_song, post_dir
from bscode_studio.art.calendar import load_rhythm, next_free
from bscode_studio.art.intake import MAX_PIECES, batch_assets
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


@dataclass(frozen=True)
class Chip:
    label: str
    tone: str
    glyph: str


_PREPARING = Chip("Preparando…", "accent", "◌")
_FAILED = Chip("Con error", "warn", "⚠")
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


def _post_chip(post: ArtPost, pubs: Sequence[ArtPublication]) -> Chip:
    """The state of the post; once approved, that of the network that most needs attention."""
    if post.state is not ArtState.approved:
        return POST_CHIPS[post.state]
    found = {p.status for p in pubs}
    return next(chip for status, chip in PUB_CHIPS.items() if status in found)


def _format_label(post: ArtPost, pieces: Pieces) -> str:
    kind = format_of(post, pieces)
    return {"photo": "Foto", "reel": "Reel"}.get(kind, f"Carrusel de {len(pieces)}")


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
        title=_format_label(post, pieces),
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
                )
            )
        calendar = _calendar(svc, session, key)
        rhythm = load_rhythm(svc.settings.data_dir, key)
        return {
            "key": key,
            "failed": calendar["failed"],
            "scheduled": calendar["scheduled"],
            "published": calendar["published"][:RECENT],
            "days": [(n, day, n in rhythm.days) for n, day in enumerate(DAYS)],
            "time": rhythm.time,
            "accounts": [a.key for a in accounts],
            "can_publish": art_token_usable(account, load_art_token(svc.settings.secrets_dir, key)),
            "review": [_post_card(svc, session, p) for p in review],
            "batches": batches,
        }


def batch_ctx(svc: Services, batch: ArtBatch) -> dict[str, Any]:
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
            )
            for a in assets
            if a.id not in used
        ]
        return {
            "batch": batch,
            "title": batch_title(svc, batch),
            "free": free,
            "posts": [_post_card(svc, session, p) for p in made],
            "room": MAX_PIECES - len(assets),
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


def state_ctx(svc: Services, post: ArtPost) -> dict[str, Any]:
    """What ``#art-state`` needs."""
    with svc.session_factory() as session:
        pieces, pubs = load_pieces(session, post.id), _pubs(session, post.id)
    done = post.state in (ArtState.ready, ArtState.approved)
    return {
        "post": post,
        "url": f"/art/posts/{post.id}",
        "state_chip": _post_chip(post, pubs),
        "waiting": post.state in (ArtState.draft, ArtState.preparing) and not needs_song(post),
        "editable": post.state is not ArtState.approved,
        "is_reel": format_of(post, pieces) == "reel",
        "files": _final_files(svc, post, pieces) if done else [],
        "notices": posts.notices(svc, post.id),
        "cleaned": done and not post_dir(svc, post).is_dir(),
    }


def _moment(seconds: float | None) -> str:
    """Seconds as he writes them: ``0:02``, or ``0:02.5`` when they are not whole."""
    if seconds is None:
        return ""
    if seconds == int(seconds):
        return clock(seconds)
    minutes, rest = divmod(seconds, 60)
    return f"{int(minutes)}:{rest:05.2f}".rstrip("0")


def _automatic(svc: Services, post: ArtPost) -> datetime:
    """The date that it would get if he approved it now."""
    taken = posts.taken_days(svc, post.account_key, without=post.id)
    rhythm = load_rhythm(svc.settings.data_dir, post.account_key)
    return next_free(svc.clock(), taken, rhythm, tz_of(svc))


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
    return {
        **state_ctx(svc, post),
        "title": _format_label(post, pieces),
        "batch": batch,
        "pieces": [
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
        ],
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
        "text_length": len(posts.full_text(post)),
        "hashtags": " ".join(post.hashtags or ()),
        "sound_options": SOUND_OPTIONS,
        "sound_opts": {
            "sound": sound.get("kind", "video"),
            "sound_link": sound.get("link", ""),
            "sound_start": sound.get("start", ""),
        },
        "length": clock(pieces[0][1].duration or 0),
        "trim_start": _moment(post.trim_start),
        "trim_end": _moment(post.trim_end),
        "cover": "" if post.cover_second is None else f"{post.cover_second:g}",
        "networks": [(n.value, PLATFORM_LABELS[n], n.value in post.networks) for n in NETWORKS],
        "when": input_local(post.scheduled_at, tz) if post.scheduled_at else "",
        "automatic": fmt_local(_automatic(svc, post), tz),
        "scheduled": fmt_local(min((p.scheduled_at for p in pubs), default=None), tz),
        "sent": [_network_state(svc, p, pieces) for p in pubs],
        "started": any(posts.pub_started(p) for p in pubs),
    }
