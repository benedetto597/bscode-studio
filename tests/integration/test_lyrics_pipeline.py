"""Lyrics draft end to end with fakes: authoring -> ready_for_review, publishing rules."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
from conftest import NOW
from sqlalchemy import select

from bscode_studio.db.models import Draft, Publication
from bscode_studio.domain.enums import DraftState, Platform, PubStatus
from bscode_studio.lyrics.source import LyricsError, Track, parse_lrc
from bscode_studio.pipeline.approval import approve, publisher_for
from bscode_studio.pipeline.lyrics import (
    LyricsRequest,
    build_lyrics_draft,
    create_lyrics_draft,
    rebuild_lyrics_draft,
)
from bscode_studio.pipeline.services import FINAL, THUMB, load_storyboard

LRC = "[00:10.00] si me das tu hombro\n[00:13.00] yo te doy mi abrazo\n[00:16.50] no me sueltes\n"


def fake_fetch(artist: str, title: str) -> Track:
    return Track(artist=artist, title=title, lines=parse_lrc(LRC), duration=60.0)


def fake_render(code, frag, style, out: Path, **kw) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(b"mp4")
    if kw.get("poster") is not None:  # the poster comes out of the same render
        Path(kw["poster"]).write_bytes(b"png")
    return out


class ApiPublisher:
    mode = "api"
    native_schedule = True

    def __init__(self, platform):
        self.platform = platform
        self.submits = []

    def can_resume(self, external_id):
        return False

    def submit(self, ctx):
        self.submits.append(ctx)
        raise AssertionError("lyrics must never go through the IG/FB API")

    def check(self, external_id):
        raise AssertionError


def _build(svc, **req) -> str:
    draft_id = create_lyrics_draft(
        svc, LyricsRequest(artist="Bulin 47", title="Dame Hombro", **req)
    )
    build_lyrics_draft(svc, draft_id, fetch=fake_fetch, render=fake_render)
    return draft_id


def test_lyrics_draft_is_ready_with_sound_cue_and_youtube_rejected(make_svc):
    svc = make_svc()
    draft_id = _build(svc, start="0:10", end="0:19")
    mdir = svc.media_dir(draft_id)
    assert (mdir / FINAL).is_file() and (mdir / THUMB).is_file()
    with svc.session_factory() as s:
        draft = s.get(Draft, draft_id)
        assert DraftState(draft.state) is DraftState.ready_for_review
        assert draft.content_line == "lyrics"
        sb = load_storyboard(draft.storyboard_json)
        pubs = {p.platform: p for p in s.scalars(select(Publication))}
    assert sb.sound.title == "Dame Hombro" and sb.sound.start_seconds == 10.0
    assert sb.sound.style == "sql" and len(sb.beats) == 3
    assert PubStatus(pubs[Platform.youtube].status) is PubStatus.rejected
    assert set(pubs) == {Platform.youtube}


def test_style_alternates_between_drafts(make_svc):
    svc = make_svc()
    first, second = _build(svc), _build(svc)
    styles = []
    for draft_id in (first, second):
        with svc.session_factory() as s:
            styles.append(load_storyboard(s.get(Draft, draft_id).storyboard_json).sound.style)
    assert styles == ["sql", "editor"]


def test_instagram_and_facebook_are_forced_manual(make_svc):
    svc = make_svc()
    svc.publishers[Platform.instagram] = ApiPublisher(Platform.instagram)
    svc.publishers[Platform.facebook] = ApiPublisher(Platform.facebook)
    draft_id = _build(svc)
    with svc.session_factory() as s:
        draft = s.get(Draft, draft_id)
        assert publisher_for(svc, draft, Platform.instagram).mode == "manual"
    pub = approve(svc, draft_id, Platform.instagram, NOW + timedelta(hours=3))
    assert PubStatus(pub.status) is PubStatus.manual and pub.adapter == "manual"
    assert svc.publishers[Platform.instagram].submits == []


def test_fetch_failure_fails_the_draft_and_rebuild_recovers(make_svc):
    svc = make_svc()
    draft_id = create_lyrics_draft(svc, LyricsRequest(artist="X", title="Y"))

    def broken(artist, title):
        raise LyricsError("no synced lyrics")

    with pytest.raises(LyricsError):
        build_lyrics_draft(svc, draft_id, fetch=broken, render=fake_render)
    with svc.session_factory() as s:
        draft = s.get(Draft, draft_id)
        assert DraftState(draft.state) is DraftState.failed
        assert "no synced lyrics" in draft.error
    rebuild_lyrics_draft(svc, draft_id, fetch=fake_fetch, render=fake_render)
    with svc.session_factory() as s:
        assert DraftState(s.get(Draft, draft_id).state) is DraftState.ready_for_review


def test_create_rejects_bad_input(make_svc):
    svc = make_svc()
    with pytest.raises(LyricsError):
        create_lyrics_draft(svc, LyricsRequest(artist=" ", title="Y"))
    with pytest.raises(LyricsError):
        create_lyrics_draft(svc, LyricsRequest(artist="A", title="Y", style="neon"))
    with pytest.raises(ValueError):
        create_lyrics_draft(svc, LyricsRequest(artist="A", title="Y", start="ab"))
