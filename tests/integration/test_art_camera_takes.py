"""A camera over a photo: only the framing changes, and it does not shake."""

from __future__ import annotations

import itertools

import numpy as np
import pytest
from PIL import Image, ImageDraw

from bscode_studio.art.framing import WHOLE, Framing, Spot
from bscode_studio.art.prepare import Take, join_takes
from bscode_studio.voice.clean import run_ffmpeg
from tests.art_support import BLUE, CORNERS, RED, artwork, close, phone_exif

pytestmark = pytest.mark.render
PAPER_RGB = (0xF7, 0xF3, 0xEA)
SIZE = (216, 384)


@pytest.fixture
def film(tmp_path):
    """Every frame of one or more takes, as arrays."""

    def make(*takes: Take) -> np.ndarray:
        out = tmp_path / "out.mp4"
        seconds = join_takes(list(takes), out, SIZE, tmp_path / "work")
        assert seconds == pytest.approx(sum(t.frames for t in takes) / 30)
        raw = tmp_path / "out.rgb"
        run_ffmpeg(["-y", "-i", str(out), "-fps_mode", "passthrough", "-pix_fmt", "rgb24"]
                   + ["-f", "rawvideo", str(raw)])  # fmt: skip
        return np.fromfile(raw, np.uint8).reshape(-1, SIZE[1], SIZE[0], 3)

    return make


def _save(tmp_path, image: Image.Image, **more):
    path = tmp_path / "foto.png" if not more else tmp_path / "foto.jpg"
    image.save(path, **more)
    return path


def _at(frame: np.ndarray, x: float, y: float) -> tuple[int, ...]:
    return tuple(int(v) for v in frame[round(y), round(x)])


def _complete(frame: np.ndarray, width: int, height: int) -> None:
    """The four corners of the photo are on the screen, in their colors."""
    w, h = SIZE
    scale = min(w / width, h / height)
    pw, ph = width * scale, height * scale
    left, top, inset = (w - pw) / 2, (h - ph) / 2, min(pw, ph) / 8
    spots = itertools.product((top + inset, top + ph - inset), (left + inset, left + pw - inset))
    for color, (y, x) in zip(CORNERS, spots, strict=True):
        assert close(_at(frame, x, y), color, 24), (x, y)


@pytest.mark.parametrize("size", [(1500, 2000), (2000, 1500), (2400, 800), (1080, 1920)])
def test_the_whole_work_ends_complete(tmp_path, film, size):
    photo = _save(tmp_path, artwork(*size))
    frames = film(Take(photo, "photo", 0, 45, framing=WHOLE))
    assert len(frames) == 45
    _complete(frames[-1], *size)
    assert close(_at(frames[0], 1, 1), PAPER_RGB, 10)  # it starts a little smaller


def test_a_photo_held_sideways_comes_out_upright(tmp_path, film):
    upright = artwork(1500, 2000)
    path = _save(tmp_path, upright.transpose(Image.Transpose.ROTATE_90), exif=phone_exif(6))
    _complete(film(Take(path, "photo", 0, 30, framing=WHOLE))[-1], 1500, 2000)


def test_cropped_to_fill_leaves_no_margin(tmp_path, film):
    photo = _save(tmp_path, Image.new("RGB", (2000, 2000), RED))
    frames = film(Take(photo, "photo", 0, 30, crop=True, framing=WHOLE))
    for frame in (frames[0], frames[-1]):
        for x, y in itertools.product((1, SIZE[0] - 2), (1, SIZE[1] - 2)):
            assert close(_at(frame, x, y), RED, 20)


def _halves() -> Image.Image:
    image = Image.new("RGB", (2000, 2000), RED)
    image.paste(Image.new("RGB", (1000, 2000), BLUE), (1000, 0))
    return image


def test_a_detail_fills_the_screen(tmp_path, film):
    photo = _save(tmp_path, _halves())
    frames = film(Take(photo, "photo", 0, 30, framing=Framing("detail", Spot(0.2, 0.5, 0.36))))
    for frame in (frames[0], frames[-1]):
        for x, y in itertools.product((2, SIZE[0] - 3), (2, SIZE[1] - 3)):
            assert close(_at(frame, x, y), RED, 20)


def test_a_trip_goes_from_one_side_to_the_other(tmp_path, film):
    photo = _save(tmp_path, _halves())
    trip = Framing("travel", Spot(0.2, 0.5, 0.36), Spot(0.8, 0.5, 0.36))
    frames = film(Take(photo, "photo", 0, 240, framing=trip))
    middle = (SIZE[0] // 2, SIZE[1] // 2)
    assert close(_at(frames[0], *middle), RED, 20) and close(_at(frames[-1], *middle), BLUE, 20)


def _dot(frame: np.ndarray) -> float:
    """Where the dark dot is, with decimals."""
    dark = np.clip(200.0 - frame.mean(2), 0, None)
    return float((dark.sum(0) * np.arange(frame.shape[1])).sum() / dark.sum())


@pytest.mark.parametrize("seconds", [3, 6])
def test_it_does_not_shake(tmp_path, film, seconds):
    image = Image.new("RGB", (3000, 3000), "white")
    ImageDraw.Draw(image).ellipse((1420, 1420, 1580, 1580), fill="black")
    trip = Framing("travel", Spot(0.45, 0.5, 0.4), Spot(0.55, 0.5, 0.4))
    frames = film(Take(_save(tmp_path, image), "photo", 0, seconds * 30, framing=trip))
    where = np.array([_dot(f) for f in frames])
    steps = np.diff(where)
    assert abs(where[-1] - where[0]) > SIZE[0] * 0.2
    assert np.abs(np.diff(steps)).max() < 0.2  # whole-pixel jumps would be 1


def test_photos_and_trips_keep_their_frames(tmp_path, film):
    red = tmp_path / "red.png"
    Image.new("RGB", (1500, 2000), RED).save(red)
    blue = tmp_path / "blue.png"
    Image.new("RGB", (1500, 2000), BLUE).save(blue)
    near = Framing("detail", Spot(0.5, 0.5, 0.6))
    frames = film(
        Take(red, "photo", 0, 17, framing=near),
        Take(blue, "photo", 0, 31, framing=near),
        Take(red, "photo", 0, 20),
    )
    middle = (SIZE[0] // 2, SIZE[1] // 2)
    wanted = [RED] * 17 + [BLUE] * 31 + [RED] * 20
    assert len(frames) == 68
    assert all(close(_at(f, *middle), c, 20) for f, c in zip(frames, wanted, strict=True))
