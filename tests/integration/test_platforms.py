"""Paused networks, late additions and several approvals at once (fake publishers)."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from conftest import NOW, radar_status
from sqlalchemy import select

from bscode_studio.db.models import Draft, Publication
from bscode_studio.domain.enums import DraftState, Platform, PubStatus
from bscode_studio.domain.states import InvalidTransition
from bscode_studio.pipeline.approval import approve, approve_many, reject_platform
from bscode_studio.pipeline.batch import run_batch
from bscode_studio.pipeline.platforms import (
    PAUSED_FILE,
    active_platforms,
    paused_platforms,
    set_paused,
)

YT, IG, FB, TT = Platform.youtube, Platform.instagram, Platform.facebook, Platform.tiktok
WHEN = NOW + timedelta(hours=6)


@pytest.fixture
def ready(make_svc):
    svc = make_svc({"a": ["sql"]})
    (draft_id,) = run_batch(svc, NOW)
    for name in ("final.mp4", "thumb.png"):
        (svc.media_dir(draft_id) / name).write_bytes(b"x")
    _set_state(svc, draft_id, DraftState.ready_for_review)
    return svc, draft_id


def _set_state(svc, draft_id, state):
    with svc.session_factory() as s:
        s.get(Draft, draft_id).state = state
        s.commit()


def _state(svc, draft_id):
    with svc.session_factory() as s:
        return DraftState(s.get(Draft, draft_id).state)


def _pubs(svc, draft_id):
    with svc.session_factory() as s:
        rows = s.scalars(select(Publication).where(Publication.draft_id == draft_id))
        return {Platform(p.platform): PubStatus(p.status) for p in rows}


def _add(svc, draft_id, **statuses):
    with svc.session_factory() as s:
        for name, status in statuses.items():
            s.add(Publication(draft_id=draft_id, platform=Platform(name), status=status))
        s.commit()


# --- the setting ---------------------------------------------------------------------------


def test_nothing_is_paused_by_default(ready):
    svc, _ = ready
    assert paused_platforms(svc) == frozenset()
    assert active_platforms(svc) == frozenset(Platform)


def test_pause_and_resume_are_stored(ready):
    svc, _ = ready
    set_paused(svc, TT, True)
    set_paused(svc, TT, True)  # twice is the same
    assert paused_platforms(svc) == {TT} and active_platforms(svc) == {YT, IG, FB}
    stored = json.loads((svc.settings.data_dir / PAUSED_FILE).read_text(encoding="utf-8"))
    assert stored == ["tiktok"]
    set_paused(svc, TT, False)
    assert paused_platforms(svc) == frozenset()


@pytest.mark.parametrize("raw", ["", "{", "{}", '"tiktok"', "[1, null]", '["myspace"]', "\xff"])
def test_a_broken_file_pauses_nothing(ready, raw):
    svc, _ = ready
    (svc.settings.data_dir / PAUSED_FILE).write_bytes(raw.encode("latin-1"))
    assert paused_platforms(svc) == frozenset()
    set_paused(svc, TT, True)  # and it can be written again
    assert paused_platforms(svc) == {TT}


def test_a_network_without_publisher_is_not_listed_and_cannot_be_paused(ready):
    svc, _ = ready
    set_paused(svc, TT, True)
    del svc.publishers[TT]
    assert paused_platforms(svc) == frozenset() and active_platforms(svc) == {YT, IG, FB}
    with pytest.raises(ValueError):
        set_paused(svc, TT, True)


def test_the_last_active_network_cannot_be_paused(ready):
    svc, _ = ready
    for p in (YT, IG, FB):
        set_paused(svc, p, True)
    with pytest.raises(ValueError):
        set_paused(svc, TT, True)
    assert active_platforms(svc) == {TT}


# --- what pausing does to drafts --------------------------------------------------------------


def test_pausing_finishes_videos_that_only_waited_for_that_network(ready):
    svc, draft_id = ready
    live = PubStatus.published
    _add(svc, draft_id, youtube=PubStatus.rejected, instagram=live, facebook=live)
    set_paused(svc, TT, True)
    assert _state(svc, draft_id) is DraftState.approved
    assert TT not in _pubs(svc, draft_id)  # no decision was invented
    set_paused(svc, TT, False)
    assert _state(svc, draft_id) is DraftState.approved


def test_pausing_leaves_other_drafts_alone(ready):
    svc, draft_id = ready
    set_paused(svc, TT, True)
    assert _state(svc, draft_id) is DraftState.ready_for_review  # nothing decided yet
    _add(svc, draft_id, instagram=PubStatus.published)
    set_paused(svc, FB, True)
    assert _state(svc, draft_id) is DraftState.ready_for_review  # YouTube is still open


def test_pausing_never_rejects_a_draft(ready):
    svc, draft_id = ready
    no = PubStatus.rejected
    _add(svc, draft_id, youtube=no, instagram=no, facebook=no)
    before = radar_status(svc.radar, "a")
    set_paused(svc, TT, True)
    assert _state(svc, draft_id) is DraftState.ready_for_review
    assert radar_status(svc.radar, "a") == before


def test_pausing_does_not_touch_what_is_already_scheduled_there(ready):
    svc, draft_id = ready
    approve(svc, draft_id, TT, WHEN)
    before = _pubs(svc, draft_id)[TT]
    set_paused(svc, TT, True)
    assert _pubs(svc, draft_id)[TT] is before


def test_with_a_network_paused_the_rest_is_enough(ready):
    svc, draft_id = ready
    set_paused(svc, TT, True)
    for p in (YT, IG):
        approve(svc, draft_id, p, WHEN)
    assert _state(svc, draft_id) is DraftState.ready_for_review
    approve(svc, draft_id, FB, WHEN)
    assert _state(svc, draft_id) is DraftState.approved


def test_a_live_post_on_a_paused_network_counts(ready):
    svc, draft_id = ready
    _add(svc, draft_id, tiktok=PubStatus.published)
    set_paused(svc, TT, True)
    for p in (YT, IG, FB):
        reject_platform(svc, draft_id, p)
    assert _state(svc, draft_id) is DraftState.approved


def test_a_paused_network_cannot_be_approved(ready):
    svc, draft_id = ready
    set_paused(svc, TT, True)
    with pytest.raises(InvalidTransition):
        approve(svc, draft_id, TT, WHEN)
    assert _pubs(svc, draft_id) == {}


# --- adding a network to a finished video ---------------------------------------------------


def test_a_network_can_be_added_after_the_draft_was_approved(ready):
    svc, draft_id = ready
    live = PubStatus.published
    _add(svc, draft_id, youtube=live, instagram=live, facebook=PubStatus.rejected)
    _set_state(svc, draft_id, DraftState.approved)
    assert approve(svc, draft_id, TT, WHEN).status == PubStatus.manual
    assert approve(svc, draft_id, FB, WHEN).status == PubStatus.manual  # changed his mind
    assert _state(svc, draft_id) is DraftState.approved


def test_a_network_can_be_ruled_out_after_the_draft_was_approved(ready):
    svc, draft_id = ready
    _add(svc, draft_id, youtube=PubStatus.published)
    _set_state(svc, draft_id, DraftState.approved)
    reject_platform(svc, draft_id, TT)
    assert _pubs(svc, draft_id)[TT] is PubStatus.rejected
    assert _state(svc, draft_id) is DraftState.approved


@pytest.mark.parametrize(
    "state", [DraftState.awaiting_voice, DraftState.failed, DraftState.rejected]
)
def test_other_states_still_refuse(ready, state):
    svc, draft_id = ready
    _set_state(svc, draft_id, state)
    with pytest.raises(InvalidTransition):
        approve(svc, draft_id, YT, WHEN)
    with pytest.raises(InvalidTransition):
        reject_platform(svc, draft_id, YT)


# --- several at once ---------------------------------------------------------------------------


def test_approve_many_schedules_each_network_once(ready):
    svc, draft_id = ready
    later = WHEN + timedelta(hours=1)
    approve_many(svc, draft_id, [(YT, WHEN), (IG, later)])
    approve_many(svc, draft_id, [(YT, WHEN), (IG, later)])
    assert _pubs(svc, draft_id) == {YT: PubStatus.scheduled, IG: PubStatus.manual}
    assert len(svc.publishers[YT].submits) == 1
    assert _state(svc, draft_id) is DraftState.ready_for_review  # Facebook and TikTok are open


def test_approve_many_goes_on_after_a_failure_and_reports_it(ready):
    svc, draft_id = ready
    set_paused(svc, IG, True)
    with pytest.raises(InvalidTransition):
        approve_many(svc, draft_id, [(IG, WHEN), (FB, WHEN)])
    assert _pubs(svc, draft_id) == {FB: PubStatus.manual}
