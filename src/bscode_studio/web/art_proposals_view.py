"""View models and queries for batch posting proposals."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import literal_column, select
from sqlalchemy.orm import Session

from bscode_studio.art import plans, propose, texts
from bscode_studio.art.intake import batch_assets
from bscode_studio.db.models import ArtAsset, ArtBatch, ArtPlan
from bscode_studio.domain.enums import PlanState
from bscode_studio.pipeline.services import Services
from bscode_studio.web.art_view import _NEEDS_SONG, Chip, kind_parts
from bscode_studio.web.common import fmt_local, tz_of

_YEAR_ONLY_RE = re.compile(r"(?:19|20)\d{2}")
_FALLBACK_PREV = "Claude no respondió: te dejo la propuesta anterior. Pide otra para reintentar"
_FALLBACK_ONLY = (
    "Claude no respondió: solo puedo proponerte una por pieza. Pide otra para reintentar"
)


@dataclass(frozen=True)
class ProposedPost:
    kind_short: str
    kind_sr: str
    thumb: str
    count: int
    thumbs: list[str]
    caption: str
    hashtags: str
    why: str
    basis_line: str
    when: str
    needs_song: Chip | None
    removed: str


@dataclass(frozen=True)
class ProposalOption:
    index: int
    title: str
    recommended: bool
    state: str  # "free" | "used" | "taken"
    checked: bool
    summary: str
    posts: list[ProposedPost]
    unused: list[str]


@dataclass(frozen=True)
class ProposalsView:
    batch_id: str
    mode: str  # "ask" | "thinking" | "ready"
    plan_id: str = ""
    in_use: bool = False
    has_open: bool = False
    can_use: bool = False
    fallback_note: str = ""
    missing_note_info: bool = False
    options: list[ProposalOption] = ()  # type: ignore[assignment]


def _draft_photos_only(draft: propose.Draft, by_num: Mapping[int, ArtAsset]) -> bool:
    draft_assets = [by_num[n] for n in draft.pieces if n in by_num]
    return bool(draft_assets) and all(a.kind == "photo" for a in draft_assets)


def _option_summary(drafts: Sequence[propose.Draft], by_num: Mapping[int, ArtAsset]) -> str:
    counts: Counter[tuple[str, int]] = Counter()
    for draft in drafts:
        if draft.kind == "edit" and _draft_photos_only(draft, by_num):
            key = ("camera", 0)
        else:
            key = (draft.kind, len(draft.pieces) if draft.kind == "carousel" else 0)
        counts[key] += 1
    parts: list[str] = []
    for (kind, size), n in counts.items():
        if kind == "photo":
            parts.append(f"{n} {'foto' if n == 1 else 'fotos'}")
        elif kind == "reel":
            parts.append(f"{n} {'reel' if n == 1 else 'reels'}")
        elif kind == "camera":
            parts.append(f"{n} {'foto con movimiento' if n == 1 else 'fotos con movimiento'}")
        elif kind == "edit":
            parts.append(f"{n} {'reel editado' if n == 1 else 'reels editados'}")
        else:
            parts.append(f"{n} {'carrusel' if n == 1 else 'carruseles'} de {size}")
    return ", ".join(parts)


def _note_lacks_details(note: str) -> bool:
    found = texts.invented(note or "", "")
    return not any(not _YEAR_ONLY_RE.fullmatch(item) for item in found)


def _unused_line(number: int, why: str) -> str:
    reason = (why or "").strip().rstrip(".")
    if not reason:
        return f"No uso la pieza {number}"
    reason = reason[0].lower() + reason[1:]
    return f"No uso la pieza {number}: {reason}"


def _pick_plan(session: Session, batch_id: str) -> tuple[ArtPlan | None, str]:
    rows = list(
        session.scalars(
            select(ArtPlan)
            .where(ArtPlan.batch_id == batch_id)
            .order_by(ArtPlan.created_at.desc(), literal_column("rowid").desc())
        )
    )
    if not rows:
        return None, ""
    thinking = next((p for p in rows if p.state is PlanState.thinking), None)
    if thinking is not None:
        return thinking, ""
    newest = rows[0]
    if newest.source == "rules":
        for earlier in rows[1:]:
            if earlier.state is not PlanState.ready or earlier.source != "claude":
                continue
            count = len(earlier.options or ())
            if any(plans.option_state(session, earlier, idx) != "taken" for idx in range(count)):
                return earlier, _FALLBACK_PREV
        return newest, _FALLBACK_ONLY
    return newest, ""


def build_proposals(svc: Services, session: Session, batch: ArtBatch) -> ProposalsView | None:
    """Build the proposals section view for ``batch``, or None when nothing should be shown."""
    has_open = bool(plans.open_pieces(session, batch.id))
    plan, fallback_note = _pick_plan(session, batch.id)
    if plan is None:
        return ProposalsView(batch_id=batch.id, mode="ask", has_open=True) if has_open else None
    if plan.state is PlanState.thinking:
        return ProposalsView(batch_id=batch.id, mode="thinking", plan_id=plan.id, has_open=has_open)

    raw_options = list(plan.options or ())
    if not raw_options:
        return ProposalsView(batch_id=batch.id, mode="ask", has_open=True) if has_open else None

    states = [plans.option_state(session, plan, i) for i in range(len(raw_options))]
    in_use = any(s == "used" for s in states)
    if not has_open and not in_use:
        return None

    parsed = propose.from_json(raw_options)
    assets = batch_assets(session, batch.id)
    by_num = {n: a for n, a in enumerate(assets, 1)}
    tz = tz_of(svc)
    max_posts = max((len(opt.posts) for opt in parsed), default=0)
    dates = [fmt_local(dt, tz) for dt in plans.suggested_dates(svc, batch.account_key, max_posts)]

    checked_idx = next(
        (
            i
            for i, (opt, st) in enumerate(zip(parsed, states, strict=True))
            if opt.recommended and st != "taken"
        ),
        next((i for i, st in enumerate(states) if st != "taken"), None),
    )

    options: list[ProposalOption] = []
    for idx, (opt, raw, st) in enumerate(zip(parsed, raw_options, states, strict=True)):
        results = int(raw.get("results") or 0)
        proposed_posts: list[ProposedPost] = []
        for pos, draft in enumerate(opt.posts):
            if draft.basis == "data" and results > 0:
                unit = "publicación" if results == 1 else "publicaciones"
                basis_line = f"Basado en: tus datos ({results} {unit})"
            else:
                basis_line = "Basado en: criterio general"
            removed = (
                f"Quité una frase que mencionaba: {', '.join(draft.removed)}"
                if draft.removed
                else ""
            )
            thumbs = [by_num[n].id for n in draft.pieces if n in by_num]
            kind_short, kind_sr = kind_parts(
                draft.kind,
                len(draft.pieces),
                photos_only=draft.kind == "edit" and _draft_photos_only(draft, by_num),
            )
            proposed_posts.append(
                ProposedPost(
                    kind_short=kind_short,
                    kind_sr=kind_sr,
                    thumb=thumbs[0] if thumbs else "",
                    count=len(draft.pieces),
                    thumbs=thumbs,
                    caption=draft.caption,
                    hashtags=" ".join(draft.hashtags),
                    why=draft.why,
                    basis_line=basis_line,
                    when=dates[pos] if pos < len(dates) else "",
                    needs_song=_NEEDS_SONG if draft.kind == "edit" else None,
                    removed=removed,
                )
            )
        unused = [_unused_line(n, why) for n, why in sorted(opt.unused.items()) if n in by_num]
        options.append(
            ProposalOption(
                index=idx,
                title=opt.title,
                recommended=opt.recommended,
                state=st,
                checked=idx == checked_idx,
                summary=_option_summary(opt.posts, by_num),
                posts=proposed_posts,
                unused=unused,
            )
        )

    return ProposalsView(
        batch_id=batch.id,
        mode="ready",
        plan_id=plan.id,
        in_use=in_use,
        has_open=has_open,
        can_use=any(st != "taken" for st in states),
        fallback_note=fallback_note,
        missing_note_info=_note_lacks_details(batch.note or ""),
        options=options,
    )


def proposals_ctx(svc: Services, batch: ArtBatch) -> dict[str, Any]:
    with svc.session_factory() as session:
        return {"proposals": build_proposals(svc, session, batch)}
