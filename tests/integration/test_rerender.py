"""``draft rerender``: open drafts get the new look from saved inputs, no LLM or voice redo."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import NOW
from test_lyrics_pipeline import _build, fake_fetch

from bscode_studio.db.models import Draft
from bscode_studio.domain.enums import DraftState
from bscode_studio.pipeline import rerender as rerender_mod
from bscode_studio.pipeline.batch import run_batch
from bscode_studio.pipeline.rerender import open_draft_ids, rerender_draft
from bscode_studio.pipeline.services import ALIGNMENT, PREVIEW


class RecRender:
    def __init__(self):
        self.calls = []

    def __call__(self, sb, durations, out, preset, custom_code, brand_dir, **kw):
        self.calls.append({"out": Path(out), "preset": preset, "durations": durations})
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_bytes(b"\x00")
        return Path(out)


def _set_state(svc, draft_id, state):
    with svc.session_factory() as s:
        s.get(Draft, draft_id).state = state
        s.commit()


@pytest.fixture
def edu(make_svc):
    rec = RecRender()
    svc = make_svc({"a": ["sql"]}, render=rec)
    (draft_id,) = run_batch(svc, NOW)
    rec.calls.clear()
    return svc, draft_id, rec


def test_awaiting_voice_renders_preview_with_est_seconds(edu):
    svc, draft_id, rec = edu
    assert rerender_draft(svc, draft_id) == "preview"
    (call,) = rec.calls
    assert call["out"].name == PREVIEW
    assert call["preset"] == svc.preview_preset
    with svc.session_factory() as s:
        assert s.get(Draft, draft_id).state == DraftState.awaiting_voice


@pytest.mark.parametrize("state", [DraftState.approved, DraftState.rejected, DraftState.failed])
def test_closed_drafts_are_skipped(edu, state):
    svc, draft_id, rec = edu
    _set_state(svc, draft_id, state)
    assert rerender_draft(svc, draft_id) == f"skipped:{state.value}"
    assert rec.calls == []


def test_ready_for_review_uses_saved_alignment(edu, monkeypatch):
    svc, draft_id, _ = edu
    _set_state(svc, draft_id, DraftState.ready_for_review)
    beats = [
        {
            "start": 0.0,
            "end": 2.5,
            "confidence": 0.9,
            "words": [{"text": "hola", "start": 0.1, "end": 0.4, "prob": 0.9}],
        },
        {"start": 2.5, "end": 6.0, "confidence": 0.8, "words": []},
    ]
    (svc.media_dir(draft_id) / ALIGNMENT).write_text(
        json.dumps({"words": [], "beats": beats}), encoding="utf-8"
    )
    seen = {}
    monkeypatch.setattr(
        rerender_mod, "rerender_with_timings", lambda s, d, t: seen.update(draft=d, timings=t)
    )
    svc.transcribe = lambda *a, **k: pytest.fail("must not transcribe again")
    assert rerender_draft(svc, draft_id) == "final"
    assert seen["draft"] == draft_id
    assert [(t.start, t.end, t.confidence) for t in seen["timings"]] == [
        (0.0, 2.5, 0.9),
        (2.5, 6.0, 0.8),
    ]
    assert seen["timings"][0].words[0].text == "hola"


def test_ready_without_alignment_is_skipped(edu):
    svc, draft_id, rec = edu
    _set_state(svc, draft_id, DraftState.ready_for_review)
    assert rerender_draft(svc, draft_id) == "skipped:no_alignment"
    assert rec.calls == []


def test_lyrics_rebuild_reuses_saved_code_and_style(make_svc):
    svc = make_svc({})
    draft_id = _build(svc, style="auto")
    with svc.session_factory() as s:
        before = json.loads(s.get(Draft, draft_id).storyboard_json)["sound"]["style"]
    svc.author.write_lyrics_code = lambda *a, **k: pytest.fail("must not ask the author")
    seen = []

    def render(code, frag, style, out, **kw):
        seen.append(style)
        Path(out).write_bytes(b"mp4")
        Path(kw["poster"]).write_bytes(b"png")
        return Path(out)

    monkeypatch_fetch = fake_fetch
    assert (
        rerender_draft(svc, draft_id, lyrics_fetch=monkeypatch_fetch, lyrics_render=render)
        == "lyrics"
    )
    assert seen == [before]
    with svc.session_factory() as s:
        assert s.get(Draft, draft_id).state == DraftState.ready_for_review


def test_open_draft_ids_lists_only_open_states(make_svc):
    svc = make_svc({"a": ["sql"], "b": ["python"]})
    a, b = run_batch(svc, NOW)
    _set_state(svc, b, DraftState.approved)
    assert open_draft_ids(svc) == [a]


def test_unknown_draft_raises(edu):
    svc, _, _ = edu
    with pytest.raises(LookupError):
        rerender_draft(svc, "nope")


# --- safety: never touch a video a platform took, never strand a draft ---------------------


def _add_pub(svc, draft_id, platform, status, **kw):
    from bscode_studio.db.models import Publication

    with svc.session_factory() as s:
        s.add(Publication(draft_id=draft_id, platform=platform, status=status, **kw))
        s.commit()


def _lyrics_render(seen):
    def render(code, frag, style, out, **kw):
        seen.append(style)
        Path(out).write_bytes(b"new-mp4")
        Path(kw["poster"]).write_bytes(b"new-png")
        return Path(out)

    return render


@pytest.mark.parametrize(
    ("status", "extra"),
    [
        ("published", {}),
        ("manual", {}),  # handed over for manual posting: it may already be live
        ("pending", {}),
        ("scheduled", {}),
        ("failed", {"external_id": "abc"}),  # uploaded, then failed: the file is out there
    ],
)
def test_lyrics_taken_by_a_platform_is_skipped(make_svc, status, extra):
    from bscode_studio.domain.enums import Platform, PubStatus
    from bscode_studio.pipeline.lyrics import FINAL

    svc = make_svc({})
    draft_id = _build(svc)
    _add_pub(svc, draft_id, Platform.facebook, PubStatus(status), **extra)
    before = (svc.media_dir(draft_id) / FINAL).read_bytes()
    seen = []
    assert (
        rerender_draft(svc, draft_id, lyrics_fetch=fake_fetch, lyrics_render=_lyrics_render(seen))
        == "skipped:frozen"
    )
    assert seen == []
    assert (svc.media_dir(draft_id) / FINAL).read_bytes() == before
    with svc.session_factory() as s:
        assert s.get(Draft, draft_id).state == DraftState.ready_for_review


def test_lyrics_with_only_rejected_platforms_is_rerendered(make_svc):
    """YouTube starts rejected for lyrics: that alone must not freeze the video."""
    svc = make_svc({})
    draft_id = _build(svc)
    seen = []
    assert (
        rerender_draft(svc, draft_id, lyrics_fetch=fake_fetch, lyrics_render=_lyrics_render(seen))
        == "lyrics"
    )
    assert len(seen) == 1


def test_final_taken_by_a_platform_is_skipped_not_an_error(edu):
    from bscode_studio.domain.enums import Platform, PubStatus

    svc, draft_id, rec = edu
    _set_state(svc, draft_id, DraftState.ready_for_review)
    (svc.media_dir(draft_id) / ALIGNMENT).write_text(
        json.dumps({"words": [], "beats": []}), encoding="utf-8"
    )
    _add_pub(svc, draft_id, Platform.tiktok, PubStatus.manual)
    assert rerender_draft(svc, draft_id) == "skipped:frozen"
    assert rec.calls == []


def test_lyrics_rerender_keeps_texts_edited_by_the_user(make_svc):
    from bscode_studio.db.models import PlatformText
    from bscode_studio.domain.enums import Platform

    svc = make_svc({})
    draft_id = _build(svc)
    with svc.session_factory() as s:
        t = s.get(PlatformText, (draft_id, Platform.instagram))
        t.body_es = "Mi caption editado"
        t.edited_by_user = True
        s.commit()
    rerender_draft(svc, draft_id, lyrics_fetch=fake_fetch, lyrics_render=_lyrics_render([]))
    with svc.session_factory() as s:
        t = s.get(PlatformText, (draft_id, Platform.instagram))
        assert (t.body_es, t.edited_by_user) == ("Mi caption editado", True)


def test_lyrics_rerender_failure_returns_to_review(make_svc):
    svc = make_svc({})
    draft_id = _build(svc)

    def broken(*a, **k):
        raise RuntimeError("chromium crashed")

    with pytest.raises(RuntimeError):
        rerender_draft(svc, draft_id, lyrics_fetch=fake_fetch, lyrics_render=broken)
    with svc.session_factory() as s:
        draft = s.get(Draft, draft_id)
        assert draft.state == DraftState.ready_for_review
        assert "re-render failed" in (draft.error or "")


def test_lyrics_rerender_never_asks_the_author_for_missing_code(make_svc):
    from bscode_studio.pipeline.lyrics import CODE_FILE

    svc = make_svc({})
    draft_id = _build(svc)
    (svc.media_dir(draft_id) / CODE_FILE).unlink()
    svc.author.write_lyrics_code = lambda *a, **k: pytest.fail("must not ask the author")
    with pytest.raises(Exception, match="saved"):
        rerender_draft(svc, draft_id, lyrics_fetch=fake_fetch, lyrics_render=_lyrics_render([]))
    with svc.session_factory() as s:
        assert s.get(Draft, draft_id).state == DraftState.ready_for_review


def test_lyrics_rerender_rejects_saved_code_that_no_longer_fits_the_fragment(make_svc):
    from bscode_studio.pipeline.lyrics import CODE_FILE

    svc = make_svc({})
    draft_id = _build(svc)
    path = svc.media_dir(draft_id) / CODE_FILE
    code = json.loads(path.read_text(encoding="utf-8"))
    code["lines"] = [ln for ln in code["lines"] if ln["lyric"] != 0]  # lyric 0 loses its code
    path.write_text(json.dumps(code), encoding="utf-8")
    seen = []
    with pytest.raises(ValueError, match="missing"):
        rerender_draft(svc, draft_id, lyrics_fetch=fake_fetch, lyrics_render=_lyrics_render(seen))
    assert seen == []
    with svc.session_factory() as s:
        assert s.get(Draft, draft_id).state == DraftState.ready_for_review


def test_interrupted_lyrics_rerender_returns_to_review(make_svc):
    svc = make_svc({})
    draft_id = _build(svc)

    def interrupted(*a, **k):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        rerender_draft(svc, draft_id, lyrics_fetch=fake_fetch, lyrics_render=interrupted)
    with svc.session_factory() as s:
        assert s.get(Draft, draft_id).state == DraftState.ready_for_review


def test_interrupted_final_rerender_returns_to_review(edu, monkeypatch):
    from bscode_studio.pipeline import voice_job

    svc, draft_id, _ = edu
    _set_state(svc, draft_id, DraftState.ready_for_review)
    (svc.media_dir(draft_id) / ALIGNMENT).write_text(
        json.dumps({"words": [], "beats": []}), encoding="utf-8"
    )

    def interrupted(*a, **k):
        raise KeyboardInterrupt

    monkeypatch.setattr(voice_job, "_finalize", interrupted)
    with pytest.raises(KeyboardInterrupt):
        rerender_draft(svc, draft_id)
    with svc.session_factory() as s:
        assert s.get(Draft, draft_id).state == DraftState.ready_for_review
