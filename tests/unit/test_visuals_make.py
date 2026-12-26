"""Acceptance: which engine draws what, and what happens when one fails. Protected: do not edit."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from PIL import Image

from bscode_studio.brand import Brand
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


def _make(engines, *, gemini=None, spaces=None, allow_gemini=True, mdir):
    gemini = gemini or Engines(BRIGHT)
    spaces = spaces or Engines(DIM)
    maker = VisualMaker(gemini=gemini, spaces=spaces, brand=Brand())
    visual = maker.make(BRIEF, engines, mdir, allow_gemini=allow_gemini)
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
