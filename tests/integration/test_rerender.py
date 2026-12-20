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
