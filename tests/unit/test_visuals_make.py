"""Acceptance: which engine draws what, and what happens when one fails. Protected: do not edit."""

from __future__ import annotations

import io
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from bscode_studio.brand import Brand
from bscode_studio.visuals.brief import PictureReview
from bscode_studio.visuals.make import VisualMaker
from bscode_studio.visuals.spec import Engine, QuotaExhausted, VisualBrief, VisualError
from bscode_studio.visuals.store import frames_dir, image_path
from bscode_studio.voice.clean import _resolve

BRIEF = VisualBrief("b1", "a glowing cabinet", "drawers open")
GEMINI, HF = frozenset({Engine.gemini}), frozenset({Engine.huggingface})
BOTH = GEMINI | HF
BRIGHT, DIM = "#ff0000", "#800000"


class Engines:
    """Both engines at once: writes a colored picture, or a short clip, or fails."""

    def __init__(self, color: str, image_error=None, clip_error=None):
        self.color, self.image_error, self.clip_error = color, image_error, clip_error
        self.images: list[str] = []
        self.clips: list[tuple[Path, str]] = []

    def image(self, prompt: str, out: Path) -> Path:
        self.images.append(prompt)
        if self.image_error:
            raise self.image_error
        out.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (768, 1344), self.color).save(out, format="PNG")
        return out

    def clip(self, image: Path, prompt: str, out: Path) -> Path:
        assert image.is_file()
        self.clips.append((image, prompt))
        if self.clip_error:
            raise self.clip_error
        argv = [_resolve("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i"]
        argv += ["color=white:s=96x160:r=16:d=0.5", "-f", "mp4", str(out)]
        subprocess.run(argv, check=True, timeout=60)
        return out


def _drawn_by(mdir: Path) -> str:
    """The palette is always the brand's, so each engine is told apart by its brightness."""
    with Image.open(image_path(mdir, "b1")) as img:
        r, g, b = img.getpixel((540, 960))
    assert b > g > r
    return "gemini" if b > 200 else "huggingface"


def _make(engines, *, gemini=None, spaces=None, allow_gemini=True, mdir, **options):
    gemini = gemini or Engines(BRIGHT)
    spaces = spaces or Engines(DIM)
    maker = VisualMaker(gemini=gemini, spaces=spaces, brand=Brand())
    visual = maker.make(BRIEF, engines, mdir, allow_gemini=allow_gemini, **options)
    return visual, gemini, spaces


def test_gemini_alone_draws_a_still_picture(tmp_path):
    visual, gemini, spaces = _make(GEMINI, mdir=tmp_path)
    assert (visual.beat_id, visual.engine, visual.frames, visual.note) == ("b1", "gemini", 0, "")
    assert (visual.subject, visual.motion) == (BRIEF.subject, BRIEF.motion)
    assert _drawn_by(tmp_path) == "gemini"
    assert "a glowing cabinet" in gemini.images[0] and "#0d1117" in gemini.images[0].lower()
    assert not spaces.images and not spaces.clips


def test_hugging_face_alone_draws_and_animates(tmp_path):
    visual, gemini, spaces = _make(HF, mdir=tmp_path)
    assert (visual.engine, visual.frames, visual.note) == ("huggingface", 8, "")
    assert _drawn_by(tmp_path) == "huggingface"
    assert len(list(frames_dir(tmp_path, "b1").iterdir())) == 8
    assert "drawers open" in spaces.clips[0][1]
    assert not gemini.images


def test_with_both_gemini_draws_and_hugging_face_animates(tmp_path):
    visual, _, spaces = _make(BOTH, mdir=tmp_path)
    assert (visual.engine, visual.frames, visual.note) == ("gemini+huggingface", 8, "")
    assert _drawn_by(tmp_path) == "gemini"
    assert not spaces.images


@pytest.mark.parametrize("error", [QuotaExhausted("sin cuota"), VisualError("no responde")])
def test_hugging_face_draws_when_gemini_cannot(tmp_path, error):
    visual, _, spaces = _make(BOTH, gemini=Engines(BRIGHT, image_error=error), mdir=tmp_path)
    assert (visual.engine, visual.frames) == ("huggingface", 8)
    assert _drawn_by(tmp_path) == "huggingface"
    assert "Gemini" in visual.note


def test_past_the_plan_limit_hugging_face_draws_without_a_note(tmp_path):
    visual, gemini, _ = _make(BOTH, allow_gemini=False, mdir=tmp_path)
    assert (visual.engine, visual.note) == ("huggingface", "")
    assert not gemini.images
    with pytest.raises(VisualError):
        _make(GEMINI, allow_gemini=False, mdir=tmp_path / "other")


@pytest.mark.parametrize("error", [QuotaExhausted("sin cuota"), VisualError("no responde")])
def test_without_a_clip_the_picture_stays_still(tmp_path, error):
    _make(HF, mdir=tmp_path)  # an earlier clip whose frames must not survive
    visual, _, _ = _make(BOTH, spaces=Engines(DIM, clip_error=error), mdir=tmp_path)
    assert (visual.engine, visual.frames) == ("gemini", 0)
    assert visual.note
    assert _drawn_by(tmp_path) == "gemini"
    assert not frames_dir(tmp_path, "b1").exists()


def test_without_any_picture_it_fails_and_keeps_what_there_was(tmp_path):
    _make(GEMINI, mdir=tmp_path)
    broken = Engines(DIM, image_error=QuotaExhausted("sin cuota"))
    with pytest.raises(QuotaExhausted):
        _make(HF, spaces=broken, mdir=tmp_path)
    assert _drawn_by(tmp_path) == "gemini"
    with pytest.raises(VisualError):
        _make(BOTH, gemini=Engines("x", image_error=VisualError("a")), spaces=broken, mdir=tmp_path)


def test_nothing_is_left_behind_and_no_engine_is_an_error(tmp_path):
    _make(BOTH, mdir=tmp_path)
    assert sorted(p.name for p in (tmp_path / "visuals").iterdir()) == ["b1", "b1.jpg"]
    with pytest.raises(VisualError):
        _make(frozenset(), mdir=tmp_path)


# --- somebody looks at the result ---------------------------------------------------------


class Eye:
    """Gives its verdicts in order and notes what it saw."""

    def __init__(self, *verdicts: str):
        self.verdicts, self.seen = list(verdicts), []

    def __call__(self, sheet, brief, clip) -> PictureReview:
        with Image.open(io.BytesIO(sheet)) as img:
            self.seen.append((brief.subject, clip, img.size))
        verdict = self.verdicts.pop(0)
        if verdict == "good":
            return PictureReview(verdict="good")
        return PictureReview(verdict=verdict, problem="tiene letras", subject="a plain drawer")


def test_a_good_picture_and_its_clip_are_looked_at_once_each(tmp_path):
    eye = Eye("good", "good")
    visual, _, spaces = _make(BOTH, mdir=tmp_path, critic=eye)
    assert (visual.engine, visual.note) == ("gemini+huggingface", "")
    assert eye.seen == [(BRIEF.subject, False, (360, 640)), (BRIEF.subject, True, (1080, 640))]
    assert len(spaces.clips) == 1


@pytest.mark.parametrize("first", ["weak", "bad"])
def test_what_he_does_not_like_is_drawn_again_with_a_better_description(tmp_path, first):
    visual, gemini, _ = _make(GEMINI, mdir=tmp_path, critic=Eye(first, "good"))
    assert len(gemini.images) == 2 and "a plain drawer" in gemini.images[1]
    assert visual.subject == "a plain drawer"


def test_a_picture_that_stays_bad_is_never_used(tmp_path):
    with pytest.raises(VisualError, match="tiene letras"):
        _make(GEMINI, mdir=tmp_path, critic=Eye("bad", "bad"))
    assert not image_path(tmp_path, "b1").exists()


def test_a_weak_picture_is_better_than_a_worse_second_one(tmp_path):
    visual, _, _ = _make(GEMINI, mdir=tmp_path, critic=Eye("weak", "bad"))
    assert visual.subject == BRIEF.subject


def test_without_a_second_try_a_weak_one_stays(tmp_path):
    visual, gemini, _ = _make(GEMINI, mdir=tmp_path, critic=Eye("weak"), redraw=False)
    assert visual.subject == BRIEF.subject and len(gemini.images) == 1


def test_a_deformed_clip_leaves_the_still_picture(tmp_path):
    visual, _, spaces = _make(HF, mdir=tmp_path, critic=Eye("good", "bad"))
    assert visual.frames == 0 and "tiene letras" in visual.note
    assert len(spaces.clips) == 1 and not frames_dir(tmp_path, "b1").exists()


def test_if_nobody_can_look_the_picture_is_used(tmp_path):
    visual, _, _ = _make(BOTH, mdir=tmp_path, critic=Eye())
    assert (visual.engine, visual.frames) == ("gemini+huggingface", 8)


def test_each_engine_is_asked_in_its_own_words(tmp_path):
    _, gemini, _ = _make(GEMINI, mdir=tmp_path / "a")
    _, _, spaces = _make(HF, mdir=tmp_path / "b")
    assert "no text" in gemini.images[0]
    assert "text" not in spaces.images[0] and "#" not in spaces.images[0]
    assert BRIEF.subject in spaces.images[0]


def test_the_frames_of_a_clip_wear_the_brand_colors(tmp_path):
    class Orange(Engines):
        def clip(self, image, prompt, out):
            argv = [_resolve("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i"]
            argv += ["color=orange:s=96x160:r=16:d=0.5", "-f", "mp4", str(out)]
            subprocess.run(argv, check=True, timeout=60)
            return out

    _make(HF, spaces=Orange(DIM), mdir=tmp_path)
    for frame in frames_dir(tmp_path, "b1").iterdir():
        with Image.open(frame) as img:
            r, g, b = img.getpixel((270, 480))
        assert b > g > r
