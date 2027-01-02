"""Reuse proposed texts when pieces match, or ask Claude to write one post's texts."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel
from sqlalchemy import literal_column, select, update
from sqlalchemy.orm import Session

from bscode_studio.art.ask import ask_claude
from bscode_studio.art.build import format_of, is_edit, load_pieces
from bscode_studio.art.cuts import Source
from bscode_studio.art.intake import batch_assets
from bscode_studio.art.look import Look
from bscode_studio.art.look import batch_look as batch_look
from bscode_studio.art.propose import (
    MAX_HASHTAGS,
    ONE_EACH,
    Draft,
    Kind,
    clean_caption,
    format_pieces,
    from_json,
    invented_in_texts,
    prepare_texts,
    prompt_sections,
    recent_captions,
)
from bscode_studio.authoring.base import AuthorError, load_template, render_prompt
from bscode_studio.db.models import ArtAsset, ArtBatch, ArtPlan, ArtPost
from bscode_studio.domain.enums import PlanState
from bscode_studio.pipeline.services import Services

WRITING_TIMEOUT = timedelta(minutes=3)
DEFAULT_CAPTION = "Un poco de lo que estoy creando 🎨"
DEFAULT_HASHTAGS = ("#arte", "#art", "#artista")
_KIND_WORDS: dict[str, str] = {
    "photo": "one photo",
    "carousel": "a carousel, in the order of the pieces below",
    "reel": "a reel with one clip",
    "edit": (
        "a reel that cuts these pieces to the beat of a song"
        " — it is a video, so do not invite to swipe"
    ),
    "photo_edit": (
        "a reel where the camera moves over the photos with a song"
        " — it is a video, so do not invite to swipe"
    ),
}


class _RawAlt(BaseModel):
    piece: int
    alt: str


class _RawTextAnswer(BaseModel):
    caption: str
    hashtags: list[str]
    alts: list[_RawAlt]


@dataclass(frozen=True)
class _WriteContext:
    started_at: datetime
    kind: Kind
    note: str
    numbered: list[tuple[int, ArtAsset]]
    sources: list[Source]
    samples: list[str]
    fallback_caption: str
    fallback_hashtags: list[str]


def _as_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def is_writing(post: ArtPost, now: datetime) -> bool:
    """Whether ``post`` has an active text-writing job younger than ``WRITING_TIMEOUT``."""
    if post.writing_at is None:
        return False
    return _as_utc(now) - _as_utc(post.writing_at) < WRITING_TIMEOUT


def _ready_plans(session: Session, batch_id: str, *, source: str | None = None) -> list[ArtPlan]:
    query = select(ArtPlan).where(ArtPlan.batch_id == batch_id, ArtPlan.state == PlanState.ready)
    if source is not None:
        query = query.where(ArtPlan.source == source)
    return list(
        session.scalars(query.order_by(ArtPlan.created_at.desc(), literal_column("rowid").desc()))
    )


def suggested(
    session: Session,
    batch_id: str,
    asset_ids: Sequence[str],
    kind: Kind,
    *,
    one_each: bool = False,
) -> Draft | None:
    """Return the first matching draft from the newest ready Claude plan of ``batch_id``."""
    assets = batch_assets(session, batch_id)
    num_by_id = {asset.id: idx + 1 for idx, asset in enumerate(assets)}
    if not asset_ids or any(aid not in num_by_id for aid in asset_ids):
        return None
    wanted = {num_by_id[aid] for aid in asset_ids}
    for plan in _ready_plans(session, batch_id, source="claude"):
        if not plan.options:
            continue
        options = from_json(plan.options)
        ordered = (
            [
                *[opt for opt in options if opt.title == ONE_EACH],
                *[opt for opt in options if opt.title != ONE_EACH],
            ]
            if one_each
            else options
        )
        for opt in ordered:
            for draft in opt.posts:
                if draft.kind == kind and set(draft.pieces) == wanted:
                    return draft
    return None


def _fallback_texts(session: Session, batch: ArtBatch, first_piece: int) -> tuple[str, list[str]]:
    for plan in _ready_plans(session, batch.id):
        if not plan.options:
            continue
        for opt in from_json(plan.options):
            if opt.title != ONE_EACH:
                continue
            for draft in opt.posts:
                if draft.pieces == [first_piece] and (draft.caption or draft.hashtags):
                    return draft.caption, list(draft.hashtags)
    note = (batch.note or "").strip()
    return note or DEFAULT_CAPTION, list(DEFAULT_HASHTAGS)


def text_schema(sources: Sequence[Source]) -> dict[str, Any]:
    """Strict JSON Schema for writing one post's caption, hashtags, and photo alts."""
    piece_enum = [int(s.piece) for s in sources]
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["caption", "hashtags", "alts"],
        "properties": {
            "caption": {"type": "string"},
            "hashtags": {
                "type": "array",
                "maxItems": MAX_HASHTAGS,
                "items": {"type": "string"},
            },
            "alts": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["piece", "alt"],
                    "properties": {
                        "piece": {"type": "integer", "enum": piece_enum},
                        "alt": {"type": "string"},
                    },
                },
            },
        },
    }


def text_prompt(
    kind: Kind,
    sources: Sequence[Source],
    note: str,
    samples: Sequence[str],
    error: str | None,
) -> str:
    """Render the single-post text prompt from ``art_text.md``."""
    extras = prompt_sections(note=note, samples=samples, error=error)
    kind_key = (
        "photo_edit"
        if kind == "edit" and sources and all(s.kind == "photo" for s in sources)
        else kind
    )
    return render_prompt(
        load_template("art_text.md"),
        kind=_KIND_WORDS[kind_key],
        pieces=format_pieces(sources),
        extras=extras,
    ).strip()


def parse_text(
    raw: Any,
    sources: Sequence[Source],
    note: str,
    *,
    last: bool,
) -> tuple[str, list[str], dict[str, str]]:
    """Validate and clean Claude's text answer, returning caption, hashtags, and alts by asset."""
    parsed = _RawTextAnswer.model_validate(raw)
    by_piece = {s.piece: s for s in sources}

    raw_alts: dict[int, str] = {}
    for item in parsed.alts:
        src = by_piece.get(item.piece)
        if src is None:
            raise ValueError(f"unknown piece {item.piece}")
        if src.kind == "photo":
            alt_text = clean_caption(item.alt)
            if alt_text:
                raw_alts[item.piece] = alt_text

    if not last:
        found = invented_in_texts(parsed.caption, parsed.hashtags, raw_alts, note)
        if found:
            raise ValueError(f"text invents what the note does not say: {', '.join(found)}")

    cap, tags, clean_alts, _ = prepare_texts(
        parsed.caption, parsed.hashtags, raw_alts, note, strip=last
    )
    alt_by_asset = {by_piece[piece].asset_id: txt for piece, txt in clean_alts.items()}
    return cap, tags, alt_by_asset


def _load_context(svc: Services, post_id: str) -> _WriteContext | None:
    with svc.session_factory() as session:
        post = session.get(ArtPost, post_id)
        if post is None or post.writing_at is None:
            return None
        batch = session.get(ArtBatch, post.batch_id)
        if batch is None:
            return None
        pieces = load_pieces(session, post.id)
        if not pieces:
            return None
        all_assets = batch_assets(session, batch.id)
        num_by_id = {asset.id: idx + 1 for idx, asset in enumerate(all_assets)}
        numbered = [(num_by_id[asset.id], asset) for _, asset in pieces if asset.id in num_by_id]
        if not numbered:
            return None
        sources = [
            Source(
                piece=n,
                asset_id=a.id,
                kind=a.kind,
                duration=a.duration,
                size=(a.width, a.height) if a.width and a.height else None,
            )
            for n, a in numbered
        ]
        kind: Kind = "edit" if is_edit(post) else format_of(post, pieces)
        samples = recent_captions(session, batch.account_key)
        fallback_caption, fallback_hashtags = _fallback_texts(session, batch, numbered[0][0])
        return _WriteContext(
            started_at=post.writing_at,
            kind=kind,
            note=batch.note or "",
            numbered=numbered,
            sources=sources,
            samples=samples,
            fallback_caption=fallback_caption,
            fallback_hashtags=fallback_hashtags,
        )


def _ask_text(
    svc: Services, ctx: _WriteContext, look: Look
) -> tuple[str, list[str], dict[str, str]]:
    attempt = 0

    def ask(error: str | None) -> str:
        nonlocal attempt
        attempt += 1
        return text_prompt(ctx.kind, ctx.sources, ctx.note, ctx.samples, error)

    def parse(raw: Any) -> tuple[str, list[str], dict[str, str]]:
        return parse_text(raw, ctx.sources, ctx.note, last=(attempt >= 2))

    return ask_claude(svc, "art text", ask, text_schema(ctx.sources), look.sheets, parse)


def _save_text(
    svc: Services,
    post_id: str,
    started_at: datetime,
    caption: str,
    hashtags: list[str],
    alts_by_asset: dict[str, str],
) -> None:
    now = svc.clock()
    with svc.session_factory() as session:
        res = session.execute(
            update(ArtPost)
            .where(ArtPost.id == post_id, ArtPost.writing_at == started_at)
            .values(
                caption=caption,
                hashtags=hashtags,
                writing_at=None,
                updated_at=now,
            )
        )
        if res.rowcount != 1:
            session.rollback()
            return
        if alts_by_asset:
            for item, asset in load_pieces(session, post_id):
                if asset.kind == "photo" and not (item.alt_text or "").strip():
                    alt = alts_by_asset.get(asset.id, "")
                    if alt:
                        item.alt_text = alt
        session.commit()


def write_text(svc: Services, post_id: str) -> None:
    """Look at a post's pieces, ask Claude for its texts, and save them if untouched."""
    ctx = _load_context(svc, post_id)
    if ctx is None:
        return

    caption = ctx.fallback_caption
    hashtags = ctx.fallback_hashtags
    alts: dict[str, str] = {}
    try:
        look = batch_look(svc, ctx.numbered)
        if look.sheets:
            try:
                caption, hashtags, alts = _ask_text(svc, ctx, look)
            except AuthorError:
                pass
    except Exception:
        with svc.session_factory() as session:
            post_exists = session.get(ArtPost, post_id) is not None
        if not post_exists:
            return
        _save_text(svc, post_id, ctx.started_at, ctx.fallback_caption, ctx.fallback_hashtags, {})
        raise
    _save_text(svc, post_id, ctx.started_at, caption, hashtags, alts)
