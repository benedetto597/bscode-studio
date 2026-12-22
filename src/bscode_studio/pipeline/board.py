"""Pure classification of drafts into panel sections by what is left to do."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from enum import StrEnum

from bscode_studio.domain.enums import DraftState, Platform, PubStatus

_IN_FLIGHT = frozenset({PubStatus.pending, PubStatus.scheduled, PubStatus.publishing})


class Bucket(StrEnum):
    review = "review"
    manual = "manual"
    missing = "missing"
    voice = "voice"
    processing = "processing"
    scheduled = "scheduled"
    failed = "failed"
    done = "done"


@dataclass(frozen=True)
class Placement:
    bucket: Bucket
    missing: tuple[Platform, ...]
    waiting: tuple[Platform, ...]


def place(
    state: DraftState | str,
    pubs: Mapping[Platform | str, PubStatus | str],
    active: Collection[Platform],
    paused: Collection[Platform],
) -> Placement | None:
    """Return where a draft belongs in the panel, or None when it should not be shown."""
    st = DraftState(state)
    pub_map = {Platform(p): PubStatus(s) for p, s in pubs.items()}
    active_set = frozenset(Platform(p) for p in active)
    paused_set = frozenset(Platform(p) for p in paused)

    statuses = frozenset(pub_map.values())
    all_rejected = bool(statuses) and all(s is PubStatus.rejected for s in statuses)
    if st is DraftState.rejected or (st is DraftState.approved and all_rejected):
        return None

    missing = tuple(p for p in Platform if p in active_set and p not in pub_map)
    waiting = tuple(p for p in Platform if p in paused_set and p not in pub_map)

    if st in (DraftState.authoring, DraftState.processing_voice):
        return Placement(Bucket.processing, missing, waiting)
    if st is DraftState.awaiting_voice:
        return Placement(Bucket.voice, missing, waiting)
    if st is DraftState.failed or PubStatus.failed in statuses:
        return Placement(Bucket.failed, missing, waiting)
    if st is DraftState.ready_for_review and all(s is PubStatus.rejected for s in statuses):
        return Placement(Bucket.review, missing, waiting)
    if PubStatus.manual in statuses:
        return Placement(Bucket.manual, missing, waiting)
    if missing:
        return Placement(Bucket.missing, missing, waiting)
    if statuses & _IN_FLIGHT:
        return Placement(Bucket.scheduled, missing, waiting)
    return Placement(Bucket.done, missing, waiting)
