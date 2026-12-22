"""Batch pipeline with FakeAuthor, a fake render and temp DBs."""

from __future__ import annotations

import shutil
from datetime import timedelta

from conftest import NOW, radar_status
from sqlalchemy import select

from bscode_studio.authoring.base import AuthorError
from bscode_studio.db.models import Draft, Event, Example, PlatformText, Publication
from bscode_studio.domain.enums import DraftState, ExampleValidation, Platform, PubStatus
from bscode_studio.pipeline import batch
from bscode_studio.pipeline.batch import cleanup_media, regenerate, run_batch
from bscode_studio.pipeline.services import PREVIEW


def _drafts(svc):
    with svc.session_factory() as s:
        return list(s.scalars(select(Draft)))


def test_batch_creates_drafts_and_marks_radar_selected(make_svc):
    svc = make_svc()
    ids = run_batch(svc, NOW)
    assert len(ids) == 2
    with svc.session_factory() as s:
        for d in s.scalars(select(Draft)):
            assert d.state == DraftState.awaiting_voice
            rows = list(s.scalars(select(PlatformText).where(PlatformText.draft_id == d.id)))
            assert {r.platform for r in rows} == set(Platform)
            assert (svc.media_dir(d.id) / PREVIEW).is_file()
            assert s.get(Example, d.id).validation == ExampleValidation.passed
    assert radar_status(svc.radar, "a") == "selected"
    assert radar_status(svc.radar, "b") == "selected"


def test_batch_is_idempotent_per_idea(make_svc):
    svc = make_svc()
    run_batch(svc, NOW)
    assert run_batch(svc, NOW) == []
    assert len(_drafts(svc)) == 2


def test_batch_skips_ideas_that_already_have_a_draft_even_if_radar_status_reset(make_svc):
    svc = make_svc()
    run_batch(svc, NOW)
    for idea in ("a", "b"):
        svc.radar.set_status(idea, "new")
    assert run_batch(svc, NOW) == []


def test_author_failure_creates_failed_draft_and_batch_continues(make_svc):
    svc = make_svc()
    real = svc.author.write_storyboard
    calls = []

    def flaky(idea, note=None, error=None):
        calls.append(idea.id)
        if len(calls) == 1:
            raise AuthorError("all authors failed: boom")
        return real(idea, note=note, error=error)

    svc.author.write_storyboard = flaky
    ids = run_batch(svc, NOW)
    assert len(ids) == 2
    states = sorted(DraftState(d.state).value for d in _drafts(svc))
    assert states == ["awaiting_voice", "failed"]
    failed = next(d for d in _drafts(svc) if d.state == DraftState.failed)
    assert "boom" in failed.error


def test_low_disk_skips_preview_and_logs(make_svc, monkeypatch):
    svc = make_svc()
    svc.settings.min_free_disk_gb = 5
    monkeypatch.setattr(shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(100, 99, 1024**3))
    ids = run_batch(svc, NOW)
    assert len(ids) == 2
    with svc.session_factory() as s:
        assert all(d.state == DraftState.awaiting_voice for d in s.scalars(select(Draft)))
        ev = list(s.scalars(select(Event).where(Event.type == "preview_skipped")))
        assert len(ev) == 2
    assert not (svc.media_dir(ids[0]) / PREVIEW).exists()


def test_example_validation_failure_still_reaches_awaiting_voice(make_svc, monkeypatch):
    monkeypatch.setattr(batch, "validate_example", lambda ex: (ExampleValidation.failed, "exit 1"))
    svc = make_svc({"a": ["sql"]})
    (draft_id,) = run_batch(svc, NOW)
    with svc.session_factory() as s:
        assert s.get(Draft, draft_id).state == DraftState.awaiting_voice
        ex = s.get(Example, draft_id)
        assert ex.validation == ExampleValidation.failed
        assert ex.validation_log == "exit 1"


def test_regenerate_returns_to_awaiting_voice_and_keeps_user_edits(make_svc):
    svc = make_svc({"a": ["sql"]})
    (draft_id,) = run_batch(svc, NOW)
    with svc.session_factory() as s:
        row = s.get(PlatformText, (draft_id, Platform.instagram))
        row.body_es = "mine"
        row.edited_by_user = True
        s.commit()
    notes = []
    real = svc.author.write_storyboard
    svc.author.write_storyboard = lambda idea, note=None, error=None: (
        notes.append(note) or real(idea, note=note, error=error)
    )
    regenerate(svc, draft_id, "more examples")
    assert notes == ["more examples"]
    with svc.session_factory() as s:
        assert s.get(Draft, draft_id).state == DraftState.awaiting_voice
        assert s.get(PlatformText, (draft_id, Platform.instagram)).body_es == "mine"


# --- cleanup ---------------------------------------------------------------


def _finished_draft(svc, age_days: int, pub_status: PubStatus | None = PubStatus.published) -> str:
    when = NOW - timedelta(days=age_days)
    with svc.session_factory() as s:
        d = Draft(
            idea_id="x",
            idea_source="radar",
            content_line="educacion",
            state=DraftState.approved,
            created_at=when,
            updated_at=when,
        )
        s.add(d)
        s.flush()
        if pub_status is not None:
            s.add(Publication(draft_id=d.id, platform=Platform.youtube, status=pub_status))
        s.commit()
        draft_id = d.id
    mdir = svc.media_dir(draft_id)
    mdir.mkdir(parents=True)
    for name in ("final.mp4", "thumb.png", "storyboard.json", "silent.mp4", "voice_raw.wav"):
        (mdir / name).write_bytes(b"x")
    (mdir / "sub").mkdir()
    (mdir / "sub" / "f").write_bytes(b"x")
    return draft_id


def test_cleanup_keeps_what_a_late_network_and_the_page_need(make_svc):
    """A network can be added months later: YouTube still gets its captions, art its options."""
    svc = make_svc()
    mdir = svc.media_dir(_finished_draft(svc, 15))
    kept = {"captions.es.srt", "captions.es.vtt", "captions.en.srt", "captions.en.vtt"}
    kept.add("terminal_request.json")
    for name in kept:
        (mdir / name).write_bytes(b"x")
    assert cleanup_media(svc, NOW) == 1
    assert {p.name for p in mdir.iterdir()} == kept | {"final.mp4", "storyboard.json", "thumb.png"}


def test_cleanup_keeps_three_files_after_14_days(make_svc):
    svc = make_svc()
    old = _finished_draft(svc, 15)
    young = _finished_draft(svc, 13)
    live = _finished_draft(svc, 20, PubStatus.scheduled)
    assert cleanup_media(svc, NOW) == 1
    assert sorted(p.name for p in svc.media_dir(old).iterdir()) == [
        "final.mp4",
        "storyboard.json",
        "thumb.png",
    ]
    assert len(list(svc.media_dir(young).iterdir())) == 6
    assert len(list(svc.media_dir(live).iterdir())) == 6
    assert cleanup_media(svc, NOW) == 0


def test_authoring_failure_puts_the_idea_back_to_new(make_svc):
    svc = make_svc({"a": ["sql"]})

    def boom(idea, note=None, error=None):
        raise AuthorError("all authors failed: boom")

    svc.author.write_storyboard = boom
    (draft_id,) = run_batch(svc, NOW)
    with svc.session_factory() as s:
        assert s.get(Draft, draft_id).state == DraftState.failed
    assert radar_status(svc.radar, "a") == "new"


def test_regenerate_refuses_when_a_publication_gets_claimed_meanwhile(make_svc, monkeypatch):
    import pytest

    from bscode_studio.domain.states import InvalidTransition

    svc = make_svc({"a": ["sql"]})
    (draft_id,) = run_batch(svc, NOW)
    with svc.session_factory() as s:
        s.add(
            Publication(draft_id=draft_id, platform=Platform.youtube, status=PubStatus.publishing)
        )
        s.commit()
    monkeypatch.setattr(batch, "can_regenerate", lambda statuses: True)  # stale read
    with pytest.raises(InvalidTransition):
        regenerate(svc, draft_id, "again")
    with svc.session_factory() as s:
        assert s.get(Draft, draft_id).state == DraftState.awaiting_voice
        assert len(list(s.scalars(select(Publication)))) == 1
