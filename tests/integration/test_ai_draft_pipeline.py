"""Draft with AI visuals: from a saved idea to "Por grabar", and changing its pictures later."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import NOW, radar_status
from PIL import Image
from sqlalchemy import select

from bscode_studio.authoring.base import AuthorError, parse_storyboard
from bscode_studio.authoring.fake import FakeAuthor
from bscode_studio.db.models import Draft, Event, LocalIdea, Publication
from bscode_studio.domain.enums import DraftState, Platform, PubStatus
from bscode_studio.pipeline.ai_draft import IdeaTaken, create_ai_draft, usable_ideas
from bscode_studio.pipeline.batch import author_existing, duplicate_draft, regenerate, run_batch
from bscode_studio.pipeline.services import ALIGNMENT, PREVIEW, SILENT
from bscode_studio.pipeline.visual_edits import (
    redo_visual,
    remove_visual,
    replace_visual,
    visual_blocker,
)
from bscode_studio.pipeline.visuals import engines_of, visual_notes
from bscode_studio.visuals.plan import GooglePlan, save_plan
from bscode_studio.visuals.spec import Engine, QuotaExhausted, VisualError
from bscode_studio.visuals.store import Visual, image_path, ingest_image, load_visuals

GEMINI, HF = frozenset({Engine.gemini}), frozenset({Engine.huggingface})
BOTH = GEMINI | HF


class Author(FakeAuthor):
    """Writes the sample script with two scenes that can carry a picture besides the title."""

    def __init__(self, fail=False):
        self.notes, self.errors, self.fail = [], [], fail

    def write_storyboard(self, idea, note=None, error=None):
        self.notes.append(note)
        if self.fail:
            raise AuthorError("no authors")
        raw = json.loads(super().write_storyboard(idea).model_dump_json())
        raw["beats"][1] |= {"kind": "keyword", "params": {"word": "Punteros"}}
        items = [{"value": 2, "unit": "", "label": "punteros"}]
        raw["beats"][3] |= {"kind": "stat", "params": {"items": items}}
        return parse_storyboard(raw)

    def describe_visuals(self, sb, beats, error=None, styles=(), moves=(), hints=""):
        self.errors.append(error)
        raise RuntimeError("the plain description is enough here")


class Maker:
    """Records what it is asked for and leaves a picture, or fails."""

    def __init__(self, *errors):
        self.calls, self.errors, self.redraws, self.briefs = [], list(errors), [], []

    def make(self, brief, engines, mdir, *, allow_gemini=True, redraw=True, critic=None):
        self.redraws.append(redraw)
        self.briefs.append(brief)
        self.calls.append((brief.beat_id, engines, allow_gemini))
        error = self.errors.pop(0) if self.errors else None
        if error:
            raise error
        src = mdir / "raw.png"
        mdir.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (90, 160), "blue").save(src)
        ingest_image(src, mdir, brief.beat_id, "#0d1117")
        src.unlink()
        engine = "gemini" if Engine.gemini in engines and allow_gemini else "huggingface"
        move = brief.move if Engine.huggingface in engines else ""
        return Visual(
            brief.beat_id, engine, brief.subject, brief.motion, style=brief.style, move=move
        )


class Render:
    """Fake render that notes which backdrops were on disk for each video."""

    def __init__(self):
        self.calls = []

    def __call__(self, sb, durations, out, preset, codes, brand_dir, **kwargs):
        out = Path(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"\x00")
        self.calls.append((out.name, sorted(load_visuals(out.parent))))
        return out


@pytest.fixture
def studio(make_svc):
    def _make(*errors, author=None):
        maker, render = Maker(*errors), Render()
        svc = make_svc(author=author or Author(), visual_maker=maker, render=render)
        return svc, maker, render

    return _make


def _draft(svc, draft_id) -> Draft:
    with svc.session_factory() as s:
        return s.get(Draft, draft_id)


def _set(svc, draft_id, state, pub=None):
    with svc.session_factory() as s:
        s.get(Draft, draft_id).state = state
        if pub:
            s.add(
                Publication(draft_id=draft_id, platform=Platform.youtube, status=pub, adapter="api")
            )
        s.commit()


def _new(svc, engines=BOTH, idea="a") -> str:
    draft_id = create_ai_draft(svc, idea, "radar", engines)
    author_existing(svc, draft_id, None)
    return draft_id


# --- choosing the idea -------------------------------------------------------------


def test_his_ideas_come_first_and_taken_ones_are_left_out(studio):
    svc, _, _ = studio()
    with svc.session_factory() as s:
        s.add(
            LocalIdea(
                id="mine",
                platform="youtube",
                content_line="educacion",
                language="es",
                title_hint="Mi idea",
                keywords='["git"]',
            )
        )
        s.commit()
    assert [i.id for i in usable_ideas(svc)] == ["mine", "a", "b"]
    assert [i.id for i in usable_ideas(svc, limit=1)] == ["mine"]
    create_ai_draft(svc, "a", "radar", GEMINI)
    assert [i.id for i in usable_ideas(svc)] == ["mine", "b"]


def test_an_idea_makes_one_draft_even_with_a_double_tap(studio):
    svc, _, _ = studio()
    draft_id = create_ai_draft(svc, "a", "radar", BOTH)
    assert _draft(svc, draft_id).state == DraftState.authoring
    assert radar_status(svc.radar, "a") == "selected"
    assert engines_of(svc, draft_id) == BOTH
    with pytest.raises(IdeaTaken):
        create_ai_draft(svc, "a", "radar", BOTH)
    with svc.session_factory() as s:
        assert len(list(s.scalars(select(Draft)))) == 1


@pytest.mark.parametrize(("idea", "source"), [("zz", "radar"), ("a", "manual"), ("", "x")])
def test_an_unknown_idea_is_refused(studio, idea, source):
    svc, _, _ = studio()
    with pytest.raises(IdeaTaken):
        create_ai_draft(svc, idea, source, BOTH)


def test_without_engines_there_is_no_draft(studio):
    svc, _, _ = studio()
    with pytest.raises(ValueError):
        create_ai_draft(svc, "a", "radar", frozenset())


# --- making the draft ----------------------------------------------------------------


def test_the_draft_ends_waiting_for_the_voice_with_its_pictures_in_the_preview(studio):
    svc, maker, render = studio()
    draft_id = _new(svc)
    assert _draft(svc, draft_id).state == DraftState.awaiting_voice
    assert maker.calls == [("b1", BOTH, True), ("b2", BOTH, True), ("b4", BOTH, True)]
    assert render.calls == [(PREVIEW, ["b1", "b2", "b4"])]
    assert visual_notes(svc, draft_id) == {}


def test_the_author_is_asked_for_scenes_that_can_carry_a_picture(studio):
    svc, _, _ = studio()
    draft_id = _new(svc)
    (note,) = svc.author.notes
    assert "`keyword`" in note and "`stat`" in note
    regenerate(svc, draft_id, "Más corto")
    assert svc.author.notes[1].startswith("Más corto") and "`keyword`" in svc.author.notes[1]


def test_the_nightly_batch_stays_as_it_was(studio):
    svc, maker, _ = studio()
    for draft_id in run_batch(svc, NOW):
        assert engines_of(svc, draft_id) == frozenset()
        assert visual_blocker(svc, draft_id)
    assert maker.calls == []
    assert svc.author.notes == [None, None]


def test_one_failed_picture_leaves_a_normal_scene_and_a_note(studio):
    svc, _, render = studio(None, VisualError("Hugging Face no respondió."))
    draft_id = _new(svc)
    assert _draft(svc, draft_id).state == DraftState.awaiting_voice
    assert render.calls == [(PREVIEW, ["b1", "b4"])]
    assert visual_notes(svc, draft_id) == {"b2": "Hugging Face no respondió."}


def test_without_quota_it_stops_asking_and_the_draft_still_comes_out(studio):
    svc, maker, render = studio(QuotaExhausted("Sin cuota."))
    draft_id = _new(svc, HF)
    assert _draft(svc, draft_id).state == DraftState.awaiting_voice
    assert len(maker.calls) == 1
    assert render.calls == [(PREVIEW, [])]
    assert visual_notes(svc, draft_id) == dict.fromkeys(("b1", "b2", "b4"), "Sin cuota.")


def test_one_engine_without_quota_does_not_stop_the_other(studio):
    svc, maker, _ = studio(QuotaExhausted("Sin cuota."))
    draft_id = _new(svc, BOTH)
    assert maker.calls == [("b1", BOTH, True), ("b2", BOTH, True), ("b4", BOTH, True)]
    assert visual_notes(svc, draft_id) == {"b1": "Sin cuota."}


def test_two_failures_in_a_row_are_enough(studio):
    svc, maker, _ = studio(VisualError("x"), VisualError("y"))
    draft_id = _new(svc)
    assert len(maker.calls) == 2
    assert set(visual_notes(svc, draft_id)) == {"b1", "b2", "b4"}


def test_an_unexpected_error_never_stops_the_draft(studio):
    svc, _, _ = studio(RuntimeError("boom"), RuntimeError("boom"))
    draft_id = _new(svc)
    assert _draft(svc, draft_id).state == DraftState.awaiting_voice
    assert "boom" not in " ".join(visual_notes(svc, draft_id).values())


def test_a_studio_without_engines_still_makes_the_draft(make_svc):
    svc = make_svc(author=Author())
    draft_id = _new(svc)
    assert _draft(svc, draft_id).state == DraftState.awaiting_voice
    assert len(visual_notes(svc, draft_id)) == 3


def test_ai_plus_spends_one_gemini_picture_per_draft(studio):
    svc, maker, _ = studio()
    save_plan(svc.settings.data_dir, GooglePlan.plus)
    _new(svc)
    assert [allowed for _, _, allowed in maker.calls] == [True, False, False]
    _new(svc, GEMINI, "b")
    assert len(maker.calls) == 4
    assert not any(maker.redraws)  # a second try would be a second picture


def test_when_the_author_fails_no_picture_is_spent(studio):
    svc, maker, _ = studio(author=Author(fail=True))
    draft_id = _new(svc)
    assert _draft(svc, draft_id).state == DraftState.failed
    assert maker.calls == []


def test_regenerating_or_duplicating_makes_the_pictures_again(studio):
    svc, maker, _ = studio()
    draft_id = _new(svc, HF)
    regenerate(svc, draft_id, "")
    copy = duplicate_draft(svc, draft_id)
    author_existing(svc, copy, None)
    assert engines_of(svc, copy) == HF
    assert len(maker.calls) == 9
    assert sorted(load_visuals(svc.media_dir(copy))) == ["b1", "b2", "b4"]


# --- changing a picture -----------------------------------------------------------------


@pytest.fixture
def ready(studio):
    svc, maker, render = studio()
    draft_id = _new(svc)
    maker.calls.clear()
    render.calls.clear()
    svc.author.errors.clear()
    return svc, draft_id, maker, render


def test_another_picture_is_a_different_idea_and_updates_the_preview(ready):
    svc, draft_id, maker, render = ready
    redo_visual(svc, draft_id, "b2")
    assert maker.calls == [("b2", BOTH, True)]
    assert "programming idea" in svc.author.errors[0]  # the rejected subject
    assert render.calls == [(PREVIEW, ["b1", "b2", "b4"])]


def test_a_scene_left_without_a_picture_can_get_one(ready):
    svc, draft_id, maker, render = ready
    remove_visual(svc, draft_id, "b2")
    render.calls.clear()
    redo_visual(svc, draft_id, "b2")
    assert maker.calls == [("b2", BOTH, True)]
    assert svc.author.errors[-1] is None  # nothing was rejected
    assert render.calls == [(PREVIEW, ["b1", "b2", "b4"])]


def test_a_failed_retry_keeps_the_picture_and_the_video(ready):
    svc, draft_id, maker, render = ready
    before = image_path(svc.media_dir(draft_id), "b2").read_bytes()
    maker.errors = [QuotaExhausted("Sin cuota.")]
    with pytest.raises(VisualError):
        redo_visual(svc, draft_id, "b2")
    assert image_path(svc.media_dir(draft_id), "b2").read_bytes() == before
    assert "b2" in load_visuals(svc.media_dir(draft_id))
    assert render.calls == []


def test_removing_a_picture_brings_the_normal_scene_back(ready):
    svc, draft_id, _, render = ready
    remove_visual(svc, draft_id, "b1")
    assert render.calls == [(PREVIEW, ["b2", "b4"])]
    assert not image_path(svc.media_dir(draft_id), "b1").exists()
    assert visual_notes(svc, draft_id) == {}


def test_his_own_picture_or_clip_replaces_it(ready, tmp_path):
    svc, draft_id, _, render = ready
    mdir, photo, clip = svc.media_dir(draft_id), tmp_path / "f.PNG", tmp_path / "c.mp4"
    Image.new("RGB", (400, 300), "white").save(photo)
    replace_visual(svc, draft_id, "b1", photo)
    assert (load_visuals(mdir)["b1"].engine, load_visuals(mdir)["b1"].frames) == ("upload", 0)

    from bscode_studio.voice.clean import run_ffmpeg

    source = "color=white:s=96x160:r=16:d=0.3"
    run_ffmpeg(["-y", "-f", "lavfi", "-i", source, "-pix_fmt", "yuv420p", str(clip)])
    replace_visual(svc, draft_id, "b2", clip)
    assert load_visuals(mdir)["b2"].frames in (4, 5)
    assert image_path(mdir, "b2").is_file()
    assert len(render.calls) == 2


def test_a_bad_upload_changes_nothing(ready, tmp_path):
    svc, draft_id, _, render = ready
    bad = tmp_path / "bad.mp4"
    bad.write_bytes(b"nope")
    with pytest.raises(VisualError):
        replace_visual(svc, draft_id, "b1", bad)
    assert load_visuals(svc.media_dir(draft_id))["b1"].engine == "gemini"
    assert render.calls == []


def test_with_the_voice_recorded_the_final_is_made_again_with_the_same_voice(ready, monkeypatch):
    svc, draft_id, _, _ = ready
    _set(svc, draft_id, DraftState.ready_for_review)
    beats = [{"start": i, "end": i + 1, "confidence": 1.0} for i in range(5)]
    (svc.media_dir(draft_id) / ALIGNMENT).write_text(json.dumps({"beats": beats}), "utf-8")
    seen = []
    monkeypatch.setattr(
        "bscode_studio.pipeline.rerender.rerender_with_timings",
        lambda svc, draft_id, timings: seen.append((draft_id, len(timings))),
    )
    remove_visual(svc, draft_id, "b1")
    assert seen == [(draft_id, 5)]
    assert not (svc.media_dir(draft_id) / SILENT).exists()


@pytest.mark.parametrize(
    ("state", "pub"),
    [
        (DraftState.ready_for_review, PubStatus.scheduled),
        (DraftState.approved, PubStatus.published),
        (DraftState.authoring, None),
        (DraftState.failed, None),
    ],
)
def test_a_busy_or_published_video_refuses_changes(ready, state, pub):
    svc, draft_id, maker, _ = ready
    assert visual_blocker(svc, draft_id) is None
    _set(svc, draft_id, state, pub)
    assert visual_blocker(svc, draft_id)
    for change in (redo_visual, remove_visual):
        with pytest.raises(VisualError):
            change(svc, draft_id, "b1")
    assert maker.calls == []
    assert "b1" in load_visuals(svc.media_dir(draft_id))


def test_only_scenes_that_can_carry_a_picture_take_one(ready):
    svc, draft_id, _, _ = ready
    for beat_id in ("b3", "nope", "../x"):
        with pytest.raises(VisualError):
            redo_visual(svc, draft_id, beat_id)


def test_the_plan_limits_also_count_when_asking_for_another(ready):
    svc, draft_id, maker, _ = ready
    save_plan(svc.settings.data_dir, GooglePlan.plus)
    redo_visual(svc, draft_id, "b2")  # b1 and b4 already came from Gemini
    assert maker.calls == [("b2", BOTH, False)]


def test_events_never_carry_paths_or_tokens(ready):
    svc, draft_id, _, _ = ready
    with svc.session_factory() as s:
        rows = s.scalars(select(Event).where(Event.draft_id == draft_id))
        text = json.dumps([e.payload for e in rows])
    assert str(svc.settings.data_dir) not in text
