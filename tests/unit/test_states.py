from __future__ import annotations

import pytest

from bscode_studio.db.models import Draft, Publication
from bscode_studio.domain.enums import DraftState, Platform, PubStatus
from bscode_studio.domain.states import (
    InvalidTransition,
    can_regenerate,
    resolve_draft_after_platform_decision,
    transition_draft,
    transition_pub,
)


def test_happy_path_transitions():
    d = Draft(state=DraftState.authoring)
    for s in [
        DraftState.awaiting_voice,
        DraftState.processing_voice,
        DraftState.ready_for_review,
        DraftState.approved,
    ]:
        transition_draft(d, s)
    assert d.state == DraftState.approved


def test_forbidden_transition_raises():
    with pytest.raises(InvalidTransition):
        transition_draft(Draft(state=DraftState.authoring), DraftState.approved)


def test_any_state_can_fail_and_regenerate_returns_to_authoring():
    d = Draft(state=DraftState.ready_for_review)
    transition_draft(d, DraftState.authoring)  # regenerate
    transition_draft(d, DraftState.failed)
    transition_draft(d, DraftState.authoring)


@pytest.mark.parametrize("state", list(DraftState))
def test_every_draft_state_can_fail(state):
    d = Draft(state=state)
    if state == DraftState.failed:
        with pytest.raises(InvalidTransition):
            transition_draft(d, DraftState.failed)
    else:
        transition_draft(d, DraftState.failed)
        assert d.state == DraftState.failed


def test_transition_draft_accepts_plain_string_state():
    d = Draft(state="authoring")
    transition_draft(d, DraftState.awaiting_voice)
    assert d.state == DraftState.awaiting_voice


def test_pub_transitions():
    p = Publication(status=PubStatus.pending)
    for s in [PubStatus.publishing, PubStatus.scheduled, PubStatus.published]:
        transition_pub(p, s)
    assert p.status == PubStatus.published
    with pytest.raises(InvalidTransition):
        transition_pub(p, PubStatus.pending)


def test_pub_scheduled_can_go_publishing_and_publishing_can_go_scheduled():
    p = Publication(status=PubStatus.pending)
    transition_pub(p, PubStatus.scheduled)  # internally scheduled (phase-2 adapters)
    transition_pub(p, PubStatus.publishing)
    transition_pub(p, PubStatus.published)
    q = Publication(status=PubStatus.publishing)
    transition_pub(q, PubStatus.scheduled)  # YouTube uploads first, then holds the schedule


def test_pub_reschedule_and_retry_go_through_pending():
    p = Publication(status=PubStatus.scheduled)
    transition_pub(p, PubStatus.pending)
    transition_pub(p, PubStatus.publishing)
    transition_pub(p, PubStatus.failed)
    transition_pub(p, PubStatus.pending)
    transition_pub(p, PubStatus.manual)
    transition_pub(p, PubStatus.published)


def test_draft_approved_when_all_resolved_and_one_approved():
    en = {Platform.youtube, Platform.instagram}
    assert (
        resolve_draft_after_platform_decision(
            {Platform.youtube: PubStatus.scheduled, Platform.instagram: None}, en
        )
        is None
    )
    assert (
        resolve_draft_after_platform_decision(
            {Platform.youtube: PubStatus.scheduled, Platform.instagram: PubStatus.rejected}, en
        )
        == DraftState.approved
    )
    assert (
        resolve_draft_after_platform_decision(
            {Platform.youtube: PubStatus.rejected, Platform.instagram: PubStatus.rejected}, en
        )
        == DraftState.rejected
    )


def test_resolve_missing_platform_is_unresolved_and_disabled_ignored():
    en = {Platform.youtube}
    assert resolve_draft_after_platform_decision({}, en) is None
    assert (
        resolve_draft_after_platform_decision(
            {Platform.youtube: PubStatus.manual, Platform.tiktok: None}, en
        )
        == DraftState.approved
    )
    assert resolve_draft_after_platform_decision({}, set()) is None


def test_regenerate_blocked_once_scheduled_or_published():
    assert can_regenerate([PubStatus.manual, PubStatus.rejected])
    assert not can_regenerate([PubStatus.scheduled])
    assert not can_regenerate([PubStatus.publishing])
    assert not can_regenerate([PubStatus.published])


def test_pub_publishing_can_be_requeued_to_pending_after_a_dead_attempt():
    p = Publication(status=PubStatus.publishing)
    transition_pub(p, PubStatus.pending)
    assert p.status == PubStatus.pending
