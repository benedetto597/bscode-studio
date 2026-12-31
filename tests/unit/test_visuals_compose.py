"""An engine's picture always ends in the brand palette and out of the way of the text."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image, ImageColor, ImageDraw

from bscode_studio.brand import Brand
from bscode_studio.visuals.compose import (
    MAX_ZOOM,
    WINDOW,
    fit_brand,
    piece_zoom,
    raise_subject,
    recolor,
    settle_background,
)

SIZE = (270, 480)
BLUE, ORANGE, YELLOW = "#2f81f7", "#f0883e", "#ffe080"


def _picture(*shapes) -> Image.Image:
    img = Image.new("RGB", SIZE, "#05070a")
    for box, color in shapes:
        ImageDraw.Draw(img).ellipse(box, fill=color)
    return img


def _rows(img) -> tuple[float, float]:
    bright = np.asarray(img.convert("L")).max(axis=1) > 60
    rows = np.flatnonzero(bright)
    return rows[0] / img.height, (rows[-1] + 1) / img.height


def test_yellow_shapes_in_the_middle_become_blue_ones_at_the_top():
    out = fit_brand(_picture(((85, 190, 185, 290), YELLOW)), Brand())
    assert out.size == SIZE
    top, bottom = _rows(out)
    assert WINDOW[0] - 0.02 <= top and bottom <= WINDOW[1] + 0.02
    red, green, blue = out.getpixel((135, round((top + bottom) / 2 * SIZE[1])))
    assert blue > green > red and blue > 150


def test_a_small_warm_detail_keeps_the_second_colour():
    img = _picture(((60, 30, 200, 160), BLUE), ((120, 80, 140, 100), ORANGE))
    out = recolor(img, Brand())
    red, green, blue = out.getpixel((130, 90))
    assert red > green > blue
    red, green, blue = out.getpixel((80, 95))
    assert blue > green > red


def test_a_subject_already_at_the_top_does_not_move():
    img = _picture(((85, 56, 185, 154), BLUE))
    assert raise_subject(img) is img


def test_a_tall_subject_shrinks_but_stays_visible():
    out = raise_subject(_picture(((60, 60, 210, 400), BLUE)))
    top, bottom = _rows(out)
    assert top >= 0 and 0.3 < bottom - top < 0.45


@pytest.mark.parametrize("color", ["black", "#0d1117", "white"])
def test_a_flat_picture_is_left_alone(color):
    img = Image.new("RGB", SIZE, color)
    assert raise_subject(img) is img
    assert fit_brand(img, Brand()).size == SIZE


def test_a_wide_subject_shrinks_so_the_camera_does_not_cut_it():
    img = _picture(((2, 60, 268, 140), BLUE))
    bright = np.asarray(raise_subject(img).convert("L")).max(axis=0) > 60
    columns = np.flatnonzero(bright)
    assert 0.70 < (columns[-1] - columns[0]) / SIZE[0] < 0.84


def test_a_texture_that_fills_the_frame_does_not_move():
    img = Image.new("RGB", SIZE, "black")
    draw = ImageDraw.Draw(img)
    for y in range(0, SIZE[1], 40):
        draw.rectangle((0, y, SIZE[0], y + 15), fill=BLUE)
    assert raise_subject(img) is img


def test_the_moved_picture_has_no_visible_border():
    img = Image.new("RGB", SIZE, "#101820")
    ImageDraw.Draw(img).ellipse((85, 190, 185, 290), fill=BLUE)
    out = np.asarray(raise_subject(img).convert("L"), dtype=int)
    assert np.abs(np.diff(out[:, 5])).max() <= 2


@pytest.mark.parametrize(
    ("half_width", "half_height", "zoom"),
    [
        (0.40, 0.03, 1.05),  # the widest allowed: whole, almost without margin
        (0.13, 0.075, MAX_ZOOM),  # a small compact object comes closer
        (0.50, 0.50, 1.0),  # a picture without a single subject
    ],
)
def test_a_piece_shows_its_subject_as_large_as_it_fits(half_width, half_height, zoom):
    img = Image.new("RGB", (540, 960), "#0d1117")
    x, y = 540 * half_width, 960 * half_height
    middle = 960 * sum(WINDOW) / 2 if half_height < 0.5 else 480
    box = (270 - x, middle - y, 270 + x, middle + y)
    draw = ImageDraw.Draw(img)
    if half_height < 0.5:
        draw.rectangle(box, fill="#2f81f7")
    else:
        for row in range(0, 960, 80):
            draw.rectangle((0, row, 539, row + 30), fill="#2f81f7")
    assert piece_zoom(img) == pytest.approx(zoom, abs=0.05)


def test_a_piece_without_a_subject_is_shown_as_it_is():
    assert piece_zoom(Image.new("RGB", (540, 960), "#0d1117")) == 1.0


@pytest.mark.parametrize("tone", [(16, 44, 86), (4, 6, 10), (70, 90, 120)])
def test_a_plain_background_becomes_the_one_of_the_video(tone):
    """A real picture came on a lighter blue: its frame was seen as a box in the video."""
    img = Image.new("RGB", (270, 480), tone)
    ImageDraw.Draw(img).ellipse((85, 60, 185, 150), fill=(120, 170, 255))
    out = np.asarray(settle_background(img, Brand())).astype(int)
    bg = np.array(ImageColor.getrgb(Brand().bg))
    assert abs(out[5, 5] - bg).max() <= 1 and abs(out[400, 135] - bg).max() <= 1
    assert out[105, 135, 2] > 220  # the subject keeps its light


def test_a_full_picture_keeps_its_own_background():
    light = Image.new("RGB", (90, 160), (200, 215, 240))
    assert settle_background(light, Brand()) is light
    busy = Image.fromarray(np.random.default_rng(1).integers(0, 150, (160, 90, 3), np.uint8))
    assert settle_background(busy, Brand()) is busy
