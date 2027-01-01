"""Batch posting proposals: ask Claude, keep options, apply safely, and approve ready posts."""

from __future__ import annotations

import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from bscode_studio.art.ask import ask_claude
from bscode_studio.art.build import format_of, is_edit, load_pieces, post_label
from bscode_studio.art.calendar import load_rhythm, next_free
from bscode_studio.art.cuts import Source
from bscode_studio.art.intake import ArtError
from bscode_studio.art.intake import batch_assets as batch_assets
from bscode_studio.art.look import Look
from bscode_studio.art.look import batch_look as batch_look
from bscode_studio.art.posts import (
    DEFAULT_NETWORKS,
    add_post,
    approve_post,
    remove_post,
    taken_days,
)
from bscode_studio.art.propose import (
    Draft,
    Option,
    Results,
    from_json,
    one_each,
    own_results,
    parse_options,
    proposal_prompt,
    proposal_schema,
    to_json,
)
from bscode_studio.authoring.base import AuthorError
from bscode_studio.db.models import (
    ArtAsset,
    ArtBatch,
    ArtPlan,
    ArtPost,
    ArtPostItem,
    ArtPublication,
    SocialPost,
    new_id,
)
from bscode_studio.domain.enums import ArtState, PlanState, Platform
from bscode_studio.pipeline.services import Services

_MAX_HINT = 200
_RECENT_CAPTIONS = 20


class NeedsConfirm(ArtError):
    """Applying an option would discard manual changes on existing proposal posts."""

    def __init__(self, lost: list[str]) -> None:
        super().__init__("Se perderían cambios tuyos")
        self.lost = list(lost)


@dataclass(frozen=True)
class _PlanContext:
    note: str
    hint: str
    numbered: list[tuple[int, ArtAsset]]
    sources: list[Source]
    similar: dict[int, int]
    samples: list[str]
    results: Results | None


def open_pieces(session: Session, batch_id: str) -> list[ArtAsset]:
    """Pieces of ``batch_id`` available for a proposal, in upload order."""
    assets = batch_assets(session, batch_id)
    if not assets:
        return []
    batch_posts = list(session.scalars(select(ArtPost).where(ArtPost.batch_id == batch_id)))
    has_approved = any(p.state is ArtState.approved for p in batch_posts)
    locked_posts = [p.id for p in batch_posts if has_approved or not p.plan_id]
    if not locked_posts:
        return assets
    locked_assets = set(
        session.scalars(select(ArtPostItem.asset_id).where(ArtPostItem.post_id.in_(locked_posts)))
    )
    return [a for a in assets if a.id not in locked_assets]


def _thinking_plan(session: Session, batch_id: str) -> ArtPlan | None:
    return session.scalar(
        select(ArtPlan).where(ArtPlan.batch_id == batch_id, ArtPlan.state == PlanState.thinking)
    )


def start_plan(svc: Services, batch_id: str, hint: str = "") -> tuple[str, bool]:
    """Start a thinking proposal for ``batch_id``, or return the one already thinking."""
    clean_hint = (hint or "").strip()
    if len(clean_hint) > _MAX_HINT:
        raise ArtError(f"La indicación admite hasta {_MAX_HINT} caracteres")

    now = svc.clock()
    with svc.session_factory() as session:
        batch = session.get(ArtBatch, batch_id)
        if batch is None:
            raise ArtError("Ese lote ya no existe")
        if not open_pieces(session, batch.id):
            raise ArtError("No quedan piezas para repartir")
        existing = _thinking_plan(session, batch.id)
        if existing is not None:
            return existing.id, False

        plan = ArtPlan(
            id=new_id(),
            batch_id=batch.id,
            state=PlanState.thinking,
            source="",
            hint=clean_hint,
            options=[],
            chosen=None,
            created_at=now,
            updated_at=now,
        )
        session.add(plan)
        try:
            session.commit()
            return plan.id, True
        except IntegrityError:
            session.rollback()
            winner = _thinking_plan(session, batch.id)
            if winner is not None:
                return winner.id, False
            raise


def _recent_captions(session: Session, account_key: str) -> list[str]:
    rows = session.scalars(
        select(SocialPost.caption_short)
        .where(
            SocialPost.account_key == account_key,
            SocialPost.caption_short.is_not(None),
            SocialPost.caption_short != "",
        )
        .order_by(SocialPost.published_at.desc(), SocialPost.fetched_at.desc())
    )
    seen: set[str] = set()
    out: list[str] = []
    for raw in rows:
        text = raw.strip()
        if not text or text in seen:
            continue
        seen.add(text)
        out.append(text)
        if len(out) >= _RECENT_CAPTIONS:
            break
    return out


def _account_results(session: Session, account_key: str, now: datetime) -> Results | None:
    rows = session.execute(
        select(ArtPost, SocialPost)
        .join(ArtPublication, ArtPublication.post_id == ArtPost.id)
        .join(
            SocialPost,
            (SocialPost.external_id == ArtPublication.external_id)
            & (SocialPost.network == Platform.instagram.value)
            & (SocialPost.account_key == ArtPost.account_key),
        )
        .where(
            ArtPost.account_key == account_key,
            ArtPublication.network == Platform.instagram,
            ArtPublication.external_id.is_not(None),
        )
    ).all()
    labelled: list[tuple[str, SocialPost]] = []
    for art_post, social_post in rows:
        pieces = load_pieces(session, art_post.id)
        if not is_edit(art_post) and not pieces:
            continue
        labelled.append((post_label(art_post, pieces), social_post))
    return own_results(labelled, now)


def _load_context(svc: Services, plan_id: str) -> _PlanContext | None:
    with svc.session_factory() as session:
        plan = session.get(ArtPlan, plan_id)
        if plan is None or plan.state is not PlanState.thinking:
            return None
        batch = session.get(ArtBatch, plan.batch_id)
        if batch is None:
            return None
        all_assets = batch_assets(session, batch.id)
        num_by_id = {asset.id: idx + 1 for idx, asset in enumerate(all_assets)}
        open_list = open_pieces(session, batch.id)
        numbered = [(num_by_id[a.id], a) for a in open_list]
        open_num = {a.id: n for n, a in numbered}
        similar = {
            n: open_num[a.similar_to]
            for n, a in numbered
            if a.similar_to and a.similar_to in open_num and open_num[a.similar_to] != n
        }
        sources = [
            Source(piece=n, asset_id=a.id, kind=a.kind, duration=a.duration)  # type: ignore[arg-type]
            for n, a in numbered
        ]
        samples = _recent_captions(session, batch.account_key)
        results = _account_results(session, batch.account_key, svc.clock())
        return _PlanContext(
            note=batch.note or "",
            hint=plan.hint or "",
            numbered=numbered,
            sources=sources,
            similar=similar,
            samples=samples,
            results=results,
        )


def _ask_options(svc: Services, ctx: _PlanContext, look: Look) -> list[Option]:
    attempt = 0

    def ask(error: str | None) -> str:
        nonlocal attempt
        attempt += 1
        return proposal_prompt(
            look, ctx.sources, ctx.note, ctx.samples, ctx.results, ctx.hint, ctx.similar, error
        )

    def parse(raw: Any) -> list[Option]:
        return parse_options(raw, ctx.sources, ctx.note, ctx.results, last=(attempt >= 2))

    return ask_claude(svc, "art proposal", ask, proposal_schema(ctx.sources), look.sheets, parse)


def _save_plan(
    svc: Services, ctx: _PlanContext, plan_id: str, options: Sequence[Option], source: str
) -> None:
    """Keep the options and how many posts of his the numbers came from."""
    results = ctx.results.posts if ctx.results else 0
    with svc.session_factory() as session:
        session.execute(
            update(ArtPlan)
            .where(ArtPlan.id == plan_id, ArtPlan.state == PlanState.thinking)
            .values(
                state=PlanState.ready,
                source=source,
                options=[raw | {"results": results} for raw in to_json(options)],
                updated_at=svc.clock(),
            )
        )
        session.commit()


def think(svc: Services, plan_id: str) -> None:
    """Look at the open pieces, ask Claude for posting options, and save the ready plan."""
    ctx = _load_context(svc, plan_id)
    if ctx is None:
        return

    fallback = [one_each(ctx.sources)]
    options: list[Option] = fallback
    source = "rules"
    try:
        look = batch_look(svc, ctx.numbered)
        if look.sheets:
            try:
                options = _ask_options(svc, ctx, look)
                source = "claude"
            except AuthorError:
                pass
    except Exception:
        _save_plan(svc, ctx, plan_id, fallback, "rules")
        raise
    _save_plan(svc, ctx, plan_id, options, source)


def option_state(session: Session, plan: ArtPlan, index: int) -> Literal["free", "used", "taken"]:
    """Whether option ``index`` of ``plan`` is currently used, blocked by taken pieces, or free."""
    raw_opt = (plan.options or [])[index]
    made_ids = [str(pid) for pid in raw_opt.get("made") or ()]
    if plan.chosen == index and made_ids:
        existing = session.scalar(select(ArtPost.id).where(ArtPost.id.in_(made_ids)).limit(1))
        if existing is not None:
            return "used"

    all_assets = batch_assets(session, plan.batch_id)
    open_ids = {a.id for a in open_pieces(session, plan.batch_id)}
    open_nums = {idx + 1 for idx, a in enumerate(all_assets) if a.id in open_ids}
    needed = {
        int(piece)
        for raw_post in raw_opt.get("posts") or ()
        for piece in raw_post.get("pieces", ())
    }
    return "free" if needed.issubset(open_nums) else "taken"


def suggested_dates(svc: Services, account_key: str, count: int) -> list[datetime]:
    """Next ``count`` rhythm slots for ``account_key`` on distinct free local days."""
    if count <= 0:
        return []
    tz = ZoneInfo(svc.settings.timezone)
    rhythm = load_rhythm(svc.settings.data_dir, account_key)
    taken = set(taken_days(svc, account_key))
    now = svc.clock()
    dates: list[datetime] = []
    for _ in range(count):
        slot = next_free(now, taken, rhythm, tz)
        dates.append(slot)
        taken.add(slot.astimezone(tz).date())
    return dates


def _join_es(items: Sequence[str]) -> str:
    if len(items) == 1:
        return items[0]
    return f"{', '.join(items[:-1])} y {items[-1]}"


def _find_draft(
    session: Session, plan_cache: dict[str, ArtPlan | None], post: ArtPost
) -> Draft | None:
    if not post.plan_id:
        return None
    if post.plan_id not in plan_cache:
        plan_cache[post.plan_id] = session.get(ArtPlan, post.plan_id)
    origin = plan_cache[post.plan_id]
    if origin is None:
        return None
    for raw_opt in origin.options or ():
        made = list(raw_opt.get("made") or ())
        if post.id in made:
            pos = made.index(post.id)
            drafts = from_json([raw_opt])[0].posts
            return drafts[pos] if pos < len(drafts) else None
    return None


def _post_changes(
    post: ArtPost,
    pieces: list[tuple[ArtPostItem, ArtAsset]],
    draft: Draft | None,
    num_by_id: dict[str, int],
) -> list[str]:
    changes: list[str] = []
    if draft is not None:
        if (post.caption or "") != draft.caption or list(post.hashtags or ()) != list(
            draft.hashtags
        ):
            changes.append("el texto")
        if any(
            (item.alt_text or "") != draft.alt.get(num_by_id.get(asset.id, -1), "")
            for item, asset in pieces
        ):
            changes.append("las descripciones")
        if [num_by_id.get(asset.id) for _, asset in pieces] != draft.pieces:
            changes.append("las piezas")
    else:
        if (post.caption or "") or (post.hashtags or ()):
            changes.append("el texto")
        if any(item.alt_text for item, _ in pieces):
            changes.append("las descripciones")

    default_sound = None if is_edit(post) else "video"
    if (post.sound or {}).get("kind") != default_sound:
        changes.append("la música")
    if any(v.get("by") == "hand" for v in (post.edit or {}).get("versions") or ()):
        changes.append("los tramos")
    if (
        any(item.crop or item.facebook_reel for item, _ in pieces)
        or post.trim_start is not None
        or post.trim_end is not None
    ):
        changes.append("el recorte")
    if post.cover_second is not None:
        changes.append("la portada")
    if post.scheduled_at is not None:
        changes.append("la fecha")
    if set(post.networks or ()) != set(DEFAULT_NETWORKS):
        changes.append("las redes")
    return changes


def _lost_changes(
    session: Session,
    posts_to_remove: Sequence[ArtPost],
    num_by_id: dict[str, int],
) -> list[str]:
    plan_cache: dict[str, ArtPlan | None] = {}
    lost: list[str] = []
    for post in posts_to_remove:
        pieces = load_pieces(session, post.id)
        draft = _find_draft(session, plan_cache, post)
        changes = _post_changes(post, pieces, draft, num_by_id)
        if changes:
            lost.append(f"{post_label(post, pieces)}: {_join_es(changes)}")
    return lost


def _create_option_posts(
    svc: Services,
    session: Session,
    batch: ArtBatch,
    plan_id: str,
    option: Option,
    asset_by_num: dict[int, ArtAsset],
    start_at: datetime,
    cleanup: list[Path],
) -> list[str]:
    created_ids: list[str] = []
    for pos, draft in enumerate(option.posts):
        try:
            asset_ids = [asset_by_num[num].id for num in draft.pieces]
        except KeyError as exc:
            raise ArtError("Alguna pieza no existe o pertenece a otro lote") from exc
        alt_by_asset = {
            asset_by_num[num].id: text for num, text in draft.alt.items() if num in asset_by_num
        }
        new_post, stolen_dirs = add_post(
            svc,
            session,
            batch,
            asset_ids,
            edit=(draft.kind == "edit"),
            caption=draft.caption,
            hashtags=draft.hashtags,
            alt=alt_by_asset,
            plan_id=plan_id,
            now=start_at + timedelta(microseconds=pos),
        )
        cleanup.extend(stolen_dirs)
        created_ids.append(new_post.id)
    return created_ids


def apply_option(svc: Services, plan_id: str, index: int, *, confirm: bool = False) -> list[str]:
    """Create the posts of option ``index`` in one transaction, returning their ids in order."""
    now = svc.clock()
    cleanup: list[Path] = []
    with svc.session_factory() as session:
        locked = session.execute(
            update(ArtPlan)
            .where(ArtPlan.id == plan_id, ArtPlan.state == PlanState.ready)
            .values(updated_at=now)
        ).rowcount
        if locked != 1:
            raise ArtError("Esa propuesta ya no existe")

        plan = session.get(ArtPlan, plan_id)
        raw_options = list((plan.options or ()) if plan is not None else ())
        if plan is None or isinstance(index, bool) or not 0 <= index < len(raw_options):
            raise ArtError("Esa propuesta ya no existe")

        status = option_state(session, plan, index)
        if status == "used":
            made_ids = [str(pid) for pid in raw_options[index].get("made") or ()]
            existing = set(session.scalars(select(ArtPost.id).where(ArtPost.id.in_(made_ids))))
            session.rollback()
            return [pid for pid in made_ids if pid in existing]
        if status == "taken":
            raise ArtError("Ya usaste alguna de estas piezas")

        batch = session.get(ArtBatch, plan.batch_id)
        if batch is None:
            raise ArtError("Ese lote ya no existe")

        all_assets = batch_assets(session, batch.id)
        num_by_id = {asset.id: pos + 1 for pos, asset in enumerate(all_assets)}
        asset_by_num = {pos + 1: asset for pos, asset in enumerate(all_assets)}

        batch_posts = list(
            session.scalars(
                select(ArtPost).where(ArtPost.batch_id == batch.id).order_by(ArtPost.created_at)
            )
        )
        has_approved = any(p.state is ArtState.approved for p in batch_posts)
        to_remove = [] if has_approved else [p for p in batch_posts if p.plan_id]
        if to_remove and not confirm:
            lost = _lost_changes(session, to_remove, num_by_id)
            if lost:
                raise NeedsConfirm(lost)

        kept_latest = max((p.created_at for p in batch_posts if p not in to_remove), default=None)
        start_at = max(now, kept_latest + timedelta(microseconds=1)) if kept_latest else now

        for old_post in to_remove:
            cleanup.extend(remove_post(svc, session, old_post))

        option = from_json([raw_options[index]])[0]
        created_ids = _create_option_posts(
            svc, session, batch, plan.id, option, asset_by_num, start_at, cleanup
        )

        updated_options = [dict(o) for o in raw_options]
        updated_options[index] = {**updated_options[index], "made": list(created_ids)}
        plan.options = updated_options
        plan.chosen = index
        plan.updated_at = now
        session.commit()

    for folder in cleanup:
        shutil.rmtree(folder, ignore_errors=True)
    return created_ids


def approve_ready(svc: Services, batch_id: str) -> tuple[int, list[str]]:
    """Approve every ready photo or carousel post of ``batch_id`` in creation order."""
    candidates: list[tuple[str, str]] = []
    with svc.session_factory() as session:
        ready_posts = list(
            session.scalars(
                select(ArtPost)
                .where(ArtPost.batch_id == batch_id, ArtPost.state == ArtState.ready)
                .order_by(ArtPost.created_at)
            )
        )
        for post in ready_posts:
            if is_edit(post):
                continue
            pieces = load_pieces(session, post.id)
            if not pieces or format_of(post, pieces) not in ("photo", "carousel"):
                continue
            candidates.append((post.id, post_label(post, pieces)))

    approved = 0
    refused: list[str] = []
    for post_id, label in candidates:
        try:
            approve_post(svc, post_id)
            approved += 1
        except ArtError as exc:
            refused.append(f"{label}: {exc}")
    return approved, refused
