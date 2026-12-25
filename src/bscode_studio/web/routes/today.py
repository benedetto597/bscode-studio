"""Today: drafts classified by what is left to do, kind filter, paused network summary."""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass

from fastapi import APIRouter, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from bscode_studio.db.models import Draft, Example, Publication
from bscode_studio.domain.enums import DraftState, Platform, PubStatus
from bscode_studio.ideas.local import fetch_local_new
from bscode_studio.ideas.select import count_usable
from bscode_studio.learning import explain
from bscode_studio.learning.store import scripted_storyboard
from bscode_studio.learning.traits import traits_of
from bscode_studio.pipeline import discard
from bscode_studio.pipeline.batch import _recent_keywords
from bscode_studio.pipeline.board import Bucket, Placement, place
from bscode_studio.pipeline.platforms import active_platforms, paused_platforms
from bscode_studio.pipeline.services import Services
from bscode_studio.web.common import (
    PLATFORM_LABELS,
    DraftCard,
    build_draft_card,
    has_processing,
    idea_titles_map,
    is_missing_platform,
    kind_slug,
    meta_renewal_notice,
    missing_sentence,
    render,
    svc_of,
)
from bscode_studio.web.learned import read_learned

log = logging.getLogger(__name__)
router = APIRouter()

IDEA_LOW = 4
FOLD_LIMIT = 4
VALID_KINDS = frozenset({"shorts", "lyrics", "arte"})
TODO_BUCKETS = frozenset(
    {Bucket.review, Bucket.manual, Bucket.missing, Bucket.voice, Bucket.failed}
)
_PLAT_ORDER = {p: i for i, p in enumerate(Platform)}

SECTIONS = (
    (Bucket.review, "Por revisar", "tone-blue", "listos para tu visto bueno"),
    (Bucket.manual, "Publicar a mano", "tone-orange", "listos para subir desde la app"),
    (Bucket.missing, "Les falta una red", "tone-orange", "faltan redes por decidir"),
    (Bucket.voice, "Por grabar", "tone-orange", "esperan tu voz"),
    (Bucket.processing, "En proceso", "tone-blue", "trabajando en segundo plano"),
    (Bucket.scheduled, "Programados", "tone-blue", "en camino a tus redes"),
    (Bucket.failed, "Con error", "tone-red", "necesitan otro intento"),
)


@dataclass
class MissingSubgroup:
    slug: str
    label: str
    total: int
    shown: list[DraftCard]
    rest: list[DraftCard]


@dataclass
class TodayGroup:
    key: str
    label: str
    tone: str
    sub: str
    total: int
    shown: list[DraftCard]
    rest: list[DraftCard]
    subgroups: list[MissingSubgroup]


@dataclass(frozen=True)
class FilterLink:
    slug: str
    label: str
    href: str
    count: int
    active: bool


def usable_ideas(svc: Services) -> int | None:
    """Ideas the next batch could still pick; None if the queue cannot be read."""
    lines = svc.settings.enabled_lines
    try:
        with svc.session_factory() as session:
            known = {(d.idea_id, d.idea_source) for d in session.scalars(select(Draft))}
            candidates = svc.radar.fetch_new(lines) + fetch_local_new(session, lines)
            candidates = [c for c in candidates if (c.id, c.source) not in known]
            return count_usable(candidates, _recent_keywords(session, svc.clock()))
    except Exception:
        log.exception("could not count usable ideas")
        return None


def _clean_tipo(raw: str | None) -> str:
    val = (raw or "").strip().lower()
    return val if val in VALID_KINDS else ""


def _suggested_order(svc: Services, session: Session, waiting: list[Draft]) -> dict[str, str]:
    """{draft id: tip} in the order to record them; empty keeps the newest first."""
    scripts = [(d.id, sb) for d in waiting if (sb := scripted_storyboard(d)) is not None]
    learned = read_learned(svc, session) if scripts else None
    if learned is None or not learned.model.ready:
        return {}
    return {p.id: p.tip for p in explain.queue(learned, [(i, traits_of(sb)) for i, sb in scripts])}


def _today_list_ctx(svc: Services, raw_tipo: str | None = None) -> dict:
    tipo = _clean_tipo(raw_tipo)
    active = active_platforms(svc)
    paused = paused_platforms(svc)

    with svc.session_factory() as session:
        drafts = list(
            session.scalars(
                select(Draft)
                .where(Draft.state != DraftState.rejected)
                .order_by(Draft.created_at.desc())
            )
        )
        ids = [d.id for d in drafts]
        pubs_by_draft: dict[str, list[Publication]] = {did: [] for did in ids}
        if ids:
            for pub in session.scalars(select(Publication).where(Publication.draft_id.in_(ids))):
                pubs_by_draft[pub.draft_id].append(pub)

        paused_counts: dict[Platform, int] = dict.fromkeys(paused, 0)
        kind_counts = {"": 0, "shorts": 0, "lyrics": 0, "arte": 0}
        todo_count = 0
        shown_rows: list[tuple[Draft, list[Publication], Placement]] = []

        for d in drafts:
            pubs = pubs_by_draft[d.id]
            pub_map = {Platform(p.platform): PubStatus(p.status) for p in pubs}
            for p in paused:
                if is_missing_platform(d.state, pub_map, p):
                    paused_counts[p] += 1

            placement = place(d.state, pub_map, active, paused)
            if placement is None or placement.bucket is Bucket.done:
                continue

            slug = kind_slug(d.content_line)
            kind_counts[""] += 1
            kind_counts[slug] += 1
            if placement.bucket in TODO_BUCKETS:
                todo_count += 1
            if tipo and slug != tipo:
                continue
            shown_rows.append((d, pubs, placement))

        failed_ids = [d.id for d, _, pl in shown_rows if pl.bucket is Bucket.failed]
        examples: dict[str, Example] = {}
        if failed_ids:
            for ex in session.scalars(select(Example).where(Example.draft_id.in_(failed_ids))):
                examples[ex.draft_id] = ex

        no_sb = [
            d.id for d, _, _ in shown_rows if not d.storyboard_json or d.storyboard_json == "{}"
        ]
        titles = idea_titles_map(session, no_sb)
        poll = has_processing(session)
        suggested = _suggested_order(
            svc, session, [d for d, _, pl in shown_rows if pl.bucket is Bucket.voice]
        )

    by_bucket: dict[Bucket, list[tuple[DraftCard, Placement]]] = defaultdict(list)
    for d, pubs, placement in shown_rows:
        state = DraftState(d.state)
        is_failed = placement.bucket is Bucket.failed
        card = build_draft_card(
            svc,
            d,
            pubs,
            placement,
            paused,
            idea_titles=titles,
            can_discard=is_failed and discard.discard_blocker(state, pubs) is None,
            can_delete=is_failed
            and discard.delete_blocker(state, pubs, examples.get(d.id)) is None,
        )
        by_bucket[placement.bucket].append((card, placement))

    groups: list[TodayGroup] = []
    for bucket, label, tone, sub in SECTIONS:
        entries = by_bucket.get(bucket, [])
        if not entries:
            continue
        if bucket is Bucket.missing:
            by_combo: dict[tuple[Platform, ...], list[DraftCard]] = defaultdict(list)
            for card, pl in entries:
                by_combo[pl.missing].append(card)
            combos = sorted(
                by_combo.items(),
                key=lambda item: (len(item[0]), tuple(_PLAT_ORDER[p] for p in item[0])),
            )
            subgroups = [
                MissingSubgroup(
                    slug="-".join(p.value for p in combo),
                    label=missing_sentence(combo),
                    total=len(cards),
                    shown=cards[:FOLD_LIMIT],
                    rest=cards[FOLD_LIMIT:],
                )
                for combo, cards in combos
            ]
            groups.append(
                TodayGroup(
                    key=bucket.value,
                    label=label,
                    tone=tone,
                    sub=sub,
                    total=len(entries),
                    shown=[],
                    rest=[],
                    subgroups=subgroups,
                )
            )
        else:
            cards = [card for card, _ in entries]
            if bucket is Bucket.voice and suggested:
                rank = {draft_id: i for i, draft_id in enumerate(suggested)}
                cards.sort(key=lambda c: rank.get(c.id, len(rank)))
                for card in cards:
                    card.tip = suggested.get(card.id, "")
                sub = "esperan tu voz, en el orden de lo aprendido"
            groups.append(
                TodayGroup(
                    key=bucket.value,
                    label=label,
                    tone=tone,
                    sub=sub,
                    total=len(cards),
                    shown=cards[:FOLD_LIMIT],
                    rest=cards[FOLD_LIMIT:],
                    subgroups=[],
                )
            )

    paused_lines = [
        (p.value, PLATFORM_LABELS[p], paused_counts[p])
        for p in Platform
        if p in paused and paused_counts[p] > 0
    ]
    filters = [
        FilterLink("", "Todos", "/", kind_counts[""], tipo == ""),
        FilterLink("shorts", "Shorts", "/?tipo=shorts", kind_counts["shorts"], tipo == "shorts"),
        FilterLink("lyrics", "Lyrics", "/?tipo=lyrics", kind_counts["lyrics"], tipo == "lyrics"),
        FilterLink("arte", "Arte", "/?tipo=arte", kind_counts["arte"], tipo == "arte"),
    ]
    return {
        "groups": groups,
        "total": len(shown_rows),
        "all_total": kind_counts[""],
        "todo": todo_count,
        "tipo": tipo,
        "filters": filters,
        "paused_lines": paused_lines,
        "poll": poll,
    }


@router.get("/")
def today(request: Request, tipo: str | None = None):
    svc = svc_of(request)
    ctx = _today_list_ctx(svc, tipo)
    usable = usable_ideas(svc)
    return render(
        request,
        "today.html",
        nav="today",
        usable=usable,
        idea_low=usable is not None and usable < IDEA_LOW,
        meta_renewal=meta_renewal_notice(svc),
        **ctx,
    )


@router.get("/today/list")
def today_list(request: Request, tipo: str | None = None):
    svc = svc_of(request)
    return render(request, "partials/today_list.html", **_today_list_ctx(svc, tipo))
