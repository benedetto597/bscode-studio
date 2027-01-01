"""The video engine gets only the subject, large; what it makes goes back to its place.

With the whole vertical frame it filled the empty part below the subject with things of its own."""

from __future__ import annotations

import io
import subprocess

import numpy as np
import pytest
from PIL import Image, ImageDraw
from test_visuals_make import DIM, HF, Engines, _make

from bscode_studio.brand import Brand
from bscode_studio.visuals.brief import PictureReview
from bscode_studio.visuals.compose import put_back, subject_square
from bscode_studio.visuals.store import CLIP_SIZE, frames_dir, image_path, ingest_clip
from bscode_studio.voice.clean import _resolve

BG = (13, 17, 23)


def _frame(box, size=(1080, 1920), color=(60, 130, 246)):
    img = Image.new("RGB", size, BG)
    if box:
        ImageDraw.Draw(img).rectangle(box, fill=color)
    return img


@pytest.mark.parametrize(
    "box",
    [(300, 300, 780, 600), (240, 220, 840, 620), (20, 240, 1060, 600), (400, 900, 700, 1500)],
)
def test_the_square_holds_the_subject_with_room_to_move(box):
    x, y, side = subject_square(_frame(box))
    assert 0 <= x and 0 <= y and x + side <= 1080 and y + side <= 1920
    assert x <= box[0] and y <= box[1] and x + side >= box[2] and y + side >= box[3]
    longest = max(box[2] - box[0], box[3] - box[1])
    assert min(1080, 1.25 * longest) <= side <= min(1080, 1.6 * longest)


def test_without_one_subject_there_is_no_square():
    assert subject_square(_frame(None)) is None
    assert subject_square(_frame((100, 20, 980, 1900))) is None  # it fills the frame


def test_what_comes_back_melts_into_the_still_picture():
    still = _frame((300, 300, 780, 600), CLIP_SIZE)
    square = (100, 60, 300)
    made = put_back(Image.new("RGB", (480, 480), (250, 250, 250)), still, square)
    assert made.size == CLIP_SIZE
    pixels, before = np.asarray(made, dtype=int), np.asarray(still, dtype=int)
    assert pixels[210, 250].min() > 240  # the centre is the clip
    outside = np.ones(pixels.shape[:2], dtype=bool)
    outside[60:360, 100:400] = False
    assert (pixels[outside] == before[outside]).all()
    assert np.abs(pixels[61, 100:400] - before[61, 100:400]).max() < 25  # no visible edge


class OneThing(Engines):
    """Draws one small thing and answers with a square clip of another brightness."""

    def image(self, prompt, out):
        self.images.append(prompt)
        out.parent.mkdir(parents=True, exist_ok=True)
        _frame((250, 260, 520, 470), (768, 1344)).save(out, format="PNG")
        return out

    def clip(self, image, prompt, out):
        with Image.open(image) as img:
            self.size, self.given = img.size, np.asarray(img.convert("RGB"), dtype=int)
        self.clips.append((image, prompt))
        argv = [_resolve("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i"]
        argv += ["color=white:s=320x320:r=16:d=0.5", "-f", "mp4", str(out)]
        subprocess.run(argv, check=True, timeout=60)
        return out


def test_the_engine_sees_the_subject_large_and_the_rest_stays(tmp_path):
    spaces, sheets = OneThing(DIM), []

    def critic(sheet, brief, clip):
        with Image.open(io.BytesIO(sheet)) as img:
            sheets.append((clip, img.size))
        return PictureReview(verdict="good")

    visual, _, _ = _make(HF, spaces=spaces, mdir=tmp_path, critic=critic)
    assert visual.frames == 8 and visual.note == ""
    assert spaces.size == (832, 832)
    lit = (np.abs(spaces.given - spaces.given[2, 2]).max(axis=2) > 40).any(axis=0).mean()
    assert lit > 0.55  # of the width; it is a third of the whole frame
    assert sheets == [(False, (360, 640)), (True, (1800, 360))]  # five moments, close up
    with Image.open(image_path(tmp_path, "b1")) as img:
        still = np.asarray(img.convert("RGB").resize(CLIP_SIZE), dtype=int)
    frames = sorted(frames_dir(tmp_path, "b1").iterdir())
    for file in (frames[0], frames[-1]):
        with Image.open(file) as img:
            assert img.size == CLIP_SIZE
            pixels = np.asarray(img.convert("RGB"), dtype=int)
        assert np.abs(pixels[500:] - still[500:]).max() < 12  # below the subject nothing changes
        assert pixels[211, 270].min() > still[211, 270].min() + 30  # its centre is the clip


def test_a_clip_can_be_read_at_another_size(tmp_path):
    src = OneThing(DIM).clip(_save(tmp_path), "", tmp_path / "c.mp4")
    sizes = []

    def prepare(img):
        sizes.append(img.size)
        return Image.new("RGB", CLIP_SIZE, "blue")

    assert ingest_clip(src, tmp_path, "b1", Brand().bg, prepare=prepare, size=(300, 300)) == 8
    assert set(sizes) == {(300, 300)}
    with Image.open(frames_dir(tmp_path, "b1") / "0001.jpg") as img:
        assert img.size == CLIP_SIZE


def _save(folder):
    _frame(None, (64, 64)).save(folder / "p.png")
    return folder / "p.png"
