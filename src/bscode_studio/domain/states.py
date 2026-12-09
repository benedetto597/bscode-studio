"""State machines for drafts and publications (pure functions, no I/O)."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

from bscode_studio.domain.enums import DraftState, Platform, PubStatus

if TYPE_CHECKING:
    from bscode_studio.db.models import Draft, Publication


class InvalidTransition(Exception):
    """Raised when a state change is not allowed by the transition table."""


DRAFT_TRANSITIONS: dict[DraftState, frozenset[DraftState]] = {
    # authoring -> ready_for_review: lyrics drafts have no voice step
    DraftState.authoring: frozenset(
        {DraftState.awaiting_voice, DraftState.ready_for_review, DraftState.failed}
    ),
    DraftState.awaiting_voice: frozenset(
        {
            DraftState.processing_voice,
            DraftState.authoring,
            DraftState.rejected,
            DraftState.failed,
        }
    ),
    DraftState.processing_voice: frozenset(
        {DraftState.ready_for_review, DraftState.awaiting_voice, DraftState.failed}
    ),
    DraftState.ready_for_review: frozenset(
        {
            DraftState.approved,
            DraftState.rejected,
            DraftState.authoring,
            DraftState.processing_voice,
            DraftState.failed,
        }
    ),
    DraftState.approved: frozenset({DraftState.failed}),
    DraftState.rejected: frozenset({DraftState.failed}),
    DraftState.failed: frozenset({DraftState.authoring}),
}

PUB_TRANSITIONS: dict[PubStatus, frozenset[PubStatus]] = {
    PubStatus.pending: frozenset(
        {PubStatus.scheduled, PubStatus.publishing, PubStatus.rejected, PubStatus.manual}
    ),
    PubStatus.publishing: frozenset(
        {
            PubStatus.scheduled,
            PubStatus.published,
            PubStatus.failed,
            PubStatus.manual,
            # requeue after a dead attempt (crash/restart) whose resume id is still usable
            PubStatus.pending,
        }
    ),
    PubStatus.scheduled: frozenset(
        {PubStatus.publishing, PubStatus.published, PubStatus.pending, PubStatus.failed}
    ),
    PubStatus.failed: frozenset({PubStatus.pending}),
    PubStatus.manual: frozenset({PubStatus.published, PubStatus.pending}),
    PubStatus.published: frozenset(),
    PubStatus.rejected: frozenset({PubStatus.pending}),
}

# A publication in one of these statuses blocks "regenerate" (spec section 6).
_REGENERATE_BLOCKERS = frozenset({PubStatus.scheduled, PubStatus.publishing, PubStatus.published})


def transition_draft(draft: Draft, to: DraftState) -> None:
    current = DraftState(draft.state)
    if to not in DRAFT_TRANSITIONS[current]:
        raise InvalidTransition(f"draft: {current.value} -> {to.value}")
    draft.state = to


def transition_pub(pub: Publication, to: PubStatus) -> None:
    current = PubStatus(pub.status)
    if to not in PUB_TRANSITIONS[current]:
        raise InvalidTransition(f"publication: {current.value} -> {to.value}")
    pub.status = to


def resolve_draft_after_platform_decision(
    pubs: dict[Platform, PubStatus | None], enabled: set[Platform]
) -> DraftState | None:
    """Draft state implied by the per-platform decisions, or None while any is undecided.

    A platform is undecided when it has no publication (None or missing). A
    `rejected` publication is a rejection; any other status means it was approved.
    """
    if not enabled:
        return None
    statuses = [pubs.get(p) for p in enabled]
    if any(s is None for s in statuses):
        return None
    if any(s != PubStatus.rejected for s in statuses):
        return DraftState.approved
    return DraftState.rejected


def can_regenerate(pubs: Iterable[PubStatus]) -> bool:
    return not any(s in _REGENERATE_BLOCKERS for s in pubs)
