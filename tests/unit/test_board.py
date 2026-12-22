"""Where a video belongs in the panel: pure classification by what is left to do."""

from __future__ import annotations

import pytest

from bscode_studio.domain.enums import DraftState, Platform, PubStatus
from bscode_studio.pipeline.board import Bucket, place

YT, IG, FB, TT = Platform.youtube, Platform.instagram, Platform.facebook, Platform.tiktok
ALL = frozenset(Platform)
NO_TT = ALL - {TT}
READY, APPROVED = DraftState.ready_for_review, DraftState.approved
LIVE = PubStatus.published


def test_nothing_decided_is_a_review():
    p = place(READY, {}, ALL, frozenset())
    assert p.bucket is Bucket.review
    assert p.missing == (YT, IG, FB, TT) and p.waiting == ()


def test_a_network_ruled_out_beforehand_is_still_a_review():
    # lyrics drafts are born with YouTube rejected
    assert place(READY, {YT: PubStatus.rejected}, ALL, frozenset()).bucket is Bucket.review


@pytest.mark.parametrize("state", [READY, APPROVED])
def test_only_one_network_left(state):
    p = place(state, {YT: LIVE, IG: LIVE, FB: LIVE}, ALL, frozenset())
    assert p.bucket is Bucket.missing and p.missing == (TT,)


@pytest.mark.parametrize("state", [READY, APPROVED])
def test_a_paused_network_is_not_awaited(state):
    p = place(state, {YT: LIVE, IG: LIVE, FB: LIVE}, NO_TT, frozenset({TT}))
    assert p.bucket is Bucket.done and p.missing == () and p.waiting == (TT,)


def test_missing_keeps_the_network_order_and_leaves_paused_ones_out():
    p = place(READY, {IG: LIVE}, NO_TT, frozenset({TT}))
    assert p.bucket is Bucket.missing and p.missing == (YT, FB) and p.waiting == (TT,)


def test_a_rejected_network_is_a_decision():
    p = place(APPROVED, {YT: PubStatus.rejected, IG: LIVE, FB: LIVE, TT: LIVE}, ALL, frozenset())
    assert p.bucket is Bucket.done and p.missing == ()


@pytest.mark.parametrize("status", [PubStatus.pending, PubStatus.scheduled, PubStatus.publishing])
def test_on_its_way(status):
    p = place(APPROVED, {YT: status, IG: LIVE, FB: LIVE, TT: LIVE}, ALL, frozenset())
    assert p.bucket is Bucket.scheduled


def test_priority_failed_then_manual_then_missing():
    pubs = {YT: PubStatus.failed, IG: PubStatus.manual, FB: PubStatus.scheduled}
    assert place(READY, pubs, ALL, frozenset()).bucket is Bucket.failed
    pubs[YT] = LIVE
    p = place(READY, pubs, ALL, frozenset())
    assert p.bucket is Bucket.manual and p.missing == (TT,)
    pubs[IG] = LIVE
    assert place(READY, pubs, ALL, frozenset()).bucket is Bucket.missing


@pytest.mark.parametrize(
    ("state", "bucket"),
    [
        (DraftState.authoring, Bucket.processing),
        (DraftState.processing_voice, Bucket.processing),
        (DraftState.awaiting_voice, Bucket.voice),
        (DraftState.failed, Bucket.failed),
    ],
)
def test_states_before_the_video(state, bucket):
    assert place(state, {}, ALL, frozenset()).bucket is bucket


def test_what_is_not_shown():
    assert place(DraftState.rejected, {}, ALL, frozenset()) is None
    every_no = dict.fromkeys(Platform, PubStatus.rejected)
    assert place(APPROVED, every_no, ALL, frozenset()) is None


def test_accepts_the_plain_strings_stored_in_the_database():
    p = place("approved", {"youtube": "published", "instagram": "manual"}, ALL, frozenset())
    assert p.bucket is Bucket.manual and p.missing == (FB, TT)
