"""Voice pipeline end to end: real ffmpeg + Manim at the test preset, whisper and cover stubbed."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import NOW
from sqlalchemy import select

from bscode_studio.db.models import Draft
from bscode_studio.domain.enums import DraftState
from bscode_studio.domain.states import InvalidTransition
from bscode_studio.pipeline.batch import run_batch
from bscode_studio.pipeline.services import load_storyboard
from bscode_studio.pipeline.voice_job import process_voice, rerender_with_timings
from bscode_studio.render.engine import RenderPreset, render_storyboard
from bscode_studio.voice.align import BeatTiming, nudge
from bscode_studio.voice.clean import run_ffmpeg
from bscode_studio.voice.transcribe import Word

pytestmark = pytest.mark.render

EXPECTED = {
    "voice_clean.wav",
    "alignment.json",
    "final.mp4",
    "captions.es.srt",
    "captions.en.srt",
    "captions.es.vtt",
    "captions.en.vtt",
    "burn.ass",
    "thumb.png",
}


def _tone(dst: Path, seconds: float) -> Path:
    run_ffmpeg(
        ["-y", "-f", "lavfi", "-i", f"sine=f=300:sample_rate=48000:duration={seconds}", str(dst)]
    )
    return dst


def _stub_thumbnail(title, frame, out, brand, brand_dir, **kw):
    Path(out).write_bytes(b"\x89PNG")
    return Path(out)


@pytest.fixture
def awaiting(make_svc):
    svc = make_svc({"a": ["sql"]})
    (draft_id,) = run_batch(svc, NOW)
    sb = load_storyboard(_json(svc, draft_id))

    def fake_transcribe(path):
        # Whisper stand-in: every script word, evenly spread over the 10 s take.
        script = [w for b in sb.beats for w in b.narration_es.split()]
        step = 9.4 / len(script)
        return [Word(w, 0.3 + i * step, 0.3 + (i + 1) * step, 0.95) for i, w in enumerate(script)]

    svc.transcribe = fake_transcribe
    svc.thumbnail = _stub_thumbnail
    svc.final_preset = RenderPreset.test
    svc.render = render_storyboard  # real Manim from here on
    return svc, draft_id


def _json(svc, draft_id):
    with svc.session_factory() as s:
        return s.get(Draft, draft_id).storyboard_json


def _state(svc, draft_id):
    with svc.session_factory() as s:
        d = s.scalars(select(Draft).where(Draft.id == draft_id)).one()
        return d.state, d.error


def test_voice_job_reaches_ready_for_review_with_all_artifacts(awaiting, tmp_path):
    svc, draft_id = awaiting
    process_voice(svc, draft_id, _tone(tmp_path / "take.wav", 10))
    state, error = _state(svc, draft_id)
    assert state == DraftState.ready_for_review and error is None
    names = {p.name for p in svc.media_dir(draft_id).iterdir()}
    assert EXPECTED <= names
    assert (svc.media_dir(draft_id) / "final.mp4").stat().st_size > 1000


def test_rerender_with_nudged_timings(awaiting, tmp_path):
    svc, draft_id = awaiting
    process_voice(svc, draft_id, _tone(tmp_path / "take.wav", 10))
    with svc.session_factory() as s:
        saved = json.loads(s.get(Draft, draft_id).alignment_json)
    timings = [BeatTiming(b["start"], b["end"], b["confidence"]) for b in saved["beats"]]
    rerender_with_timings(svc, draft_id, nudge(timings, 0, 0.5))
    assert _state(svc, draft_id)[0] == DraftState.ready_for_review


def test_short_audio_returns_to_awaiting_voice_with_error(awaiting, tmp_path):
    svc, draft_id = awaiting
    process_voice(svc, draft_id, _tone(tmp_path / "short.wav", 2))
    state, error = _state(svc, draft_id)
    assert state == DraftState.awaiting_voice
    assert error


def test_second_claim_is_refused_while_processing(awaiting, tmp_path):
    svc, draft_id = awaiting
    with svc.session_factory() as s:
        s.get(Draft, draft_id).state = DraftState.processing_voice
        s.commit()
    with pytest.raises(InvalidTransition):
        process_voice(svc, draft_id, _tone(tmp_path / "take.wav", 10))
