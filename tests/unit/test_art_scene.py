"""The work fills the screen, complete and without the table it was photographed on."""

from __future__ import annotations

import itertools

import numpy as np
import pytest
from PIL import Image

from bscode_studio.art.framing import (
    MIN_WINDOW,
    WHOLE,
    Area,
    Framing,
    Scene,
    Spot,
    extend,
    from_dict,
    limits,
    settle,
    stage,
    windows,
)
from tests.art_support import RED, texture

GIRL = ((720, 1280), Scene(Area(0, 0.39, 0.74, 0.96), Area(0, 0.34, 0.89, 1)))
SUIT = ((1186, 1600), Scene(Area(0.21, 0.24, 0.83, 0.85), Area(0.16, 0.2, 0.89, 0.86)))
HAND = ((1039, 1280), Scene(Area(0.04, 0.25, 0.92, 0.96), Area(0.04, 0.13, 0.92, 0.99)))
WIDE = ((4000, 3000), Scene(Area(0.1, 0.1, 0.9, 0.9), Area(0.05, 0.05, 0.95, 0.95)))
PHONES = [GIRL, SUIT, HAND, WIDE]
TINY = ((1186, 1600), Scene(Area(0.45, 0.45, 0.55, 0.5), Area(0.1, 0.1, 0.9, 0.9)))
NEAR = 0.01


def pixels(area: Area, size) -> tuple[float, float, float, float]:
    (w, h) = size
    return (area.left * w, area.top * h, area.right * w, area.bottom * h)


def holds(outer, inner, slack=NEAR) -> bool:
    return (
        outer[0] <= inner[0] + slack
        and outer[1] <= inner[1] + slack
        and outer[2] >= inner[2] - slack
        and outer[3] >= inner[3] - slack
    )


def on_paper(box, clean) -> None:
    """Where there is enough clean paper, the window does not leave it."""
    for a, b in ((0, 2), (1, 3)):
        if box[b] - box[a] <= clean[b] - clean[a]:
            assert box[a] >= clean[a] - NEAR and box[b] <= clean[b] + NEAR
        else:
            assert box[a] <= clean[a] + NEAR and box[b] >= clean[b] - NEAR


@pytest.mark.parametrize("size, scene", [*PHONES, TINY])
def test_the_whole_work_fills_the_screen(size, scene):
    home = stage(size, scene)
    assert (home[2] - home[0]) / (home[3] - home[1]) == pytest.approx(9 / 16)
    on_paper(home, pixels(scene.clean, size))
    boxes = windows(settle(Framing(scene=scene), size, 3.0), size, 60)
    assert boxes[0] == pytest.approx(home)
    for box in boxes:  # complete from the first frame to the last
        assert holds(home, box) and holds(box, pixels(scene.work, size))
    widths = [right - left for left, _, right, _ in boxes]
    assert all(b <= a + 1e-9 for a, b in itertools.pairwise(widths))
    assert widths[-1] / widths[0] == pytest.approx(0.94) and widths[-1] >= MIN_WINDOW - NEAR


@pytest.mark.parametrize("size, scene", [GIRL, SUIT, WIDE])
def test_it_is_as_large_as_it_can_be(size, scene):
    left, top, right, bottom = pixels(scene.work, size)
    box = windows(Framing(scene=scene), size, 30)[-1]
    used = max((right - left) / (box[2] - box[0]), (bottom - top) / (box[3] - box[1]))
    assert used == pytest.approx(1 / 1.06, abs=0.001)  # only a little air around it


@pytest.mark.parametrize("size", [(3000, 4000), (4000, 3000), (1080, 1920), (600, 2400)])
def test_without_a_scene_the_photo_is_complete(size):
    boxes = windows(WHOLE, size, 60)
    assert boxes[0] == pytest.approx(stage(size))
    for box in boxes:
        assert holds(box, (0, 0, *size))
    width = boxes[-1][2] - boxes[-1][0]
    assert width == pytest.approx(max(size[0], size[1] * 9 / 16))


@pytest.mark.parametrize("size, scene", PHONES)
@pytest.mark.parametrize(
    "view, a, b",
    [
        ("detail", Spot(0.4, 0.5, 0.1), None),
        ("detail", Spot(0.0, 0.0, 0.5), None),
        ("detail", Spot(1.0, 1.0, 1.0), None),
        ("travel", Spot(0.1, 0.1, 0.9), Spot(0.6, 0.6, 0.2)),
        ("travel", Spot(0.9, 0.2, 0.3), Spot(0.2, 0.9, 0.3)),
    ],
)
def test_the_camera_stays_on_the_work(size, scene, view, a, b):
    settled = settle(Framing(view, a, b, scene), size, 3.0)
    assert settled.view == view and settled.scene == scene
    boxes = windows(settled, size, 90)
    for box in boxes:
        assert holds(stage(size, scene), box) and box[2] - box[0] >= MIN_WINDOW - NEAR
        assert (box[2] - box[0]) / (box[3] - box[1]) == pytest.approx(9 / 16)
        on_paper(box, pixels(scene.clean, size))
    again = windows(settle(settled, size, 3.0), size, 90)
    assert np.allclose(again, boxes, atol=1)


def test_how_close_and_how_far_it_goes():
    near, far = limits(*GIRL)
    assert near == pytest.approx(MIN_WINDOW / 720)
    assert far == pytest.approx(0.74 * 1.06)  # no farther than the whole work
    assert limits(*HAND)[1] == pytest.approx(0.86 * 1280 * 9 / 16 / 0.75 / 1039)
    assert limits(*TINY) is None  # a small drawing in a large photo: only whole
    lonely = settle(Framing("detail", Spot(0.5, 0.5, 0.3), scene=TINY[1]), TINY[0], 2.0)
    assert lonely == Framing(scene=TINY[1])


def test_it_is_saved_with_the_cut():
    for framing in (
        Framing(scene=SUIT[1]),
        Framing("detail", Spot(0.5, 0.5, 0.4), scene=SUIT[1]),
        Framing("travel", Spot(0.5, 0.5, 0.4), Spot(0.6, 0.6, 0.4), SUIT[1]),
    ):
        assert from_dict(framing.as_dict()) == framing
    assert "scene" not in WHOLE.as_dict() and from_dict({"view": "whole"}) == WHOLE
    good = Framing("detail", Spot(0.5, 0.5, 0.4), scene=SUIT[1]).as_dict()
    for bad in (None, 3, {}, {"work": [0, 0, 1]}, {"work": [0, 0, "a", 1], "clean": [0, 0, 1, 1]},
                {"work": [0.5, 0, 0.5, 1], "clean": [0, 0, 1, 1]}):  # fmt: skip
        assert from_dict(good | {"scene": bad}) == Framing("detail", Spot(0.5, 0.5, 0.4))


PAPER = (238, 234, 226)
CLEAN = Area(0.1, 0.1, 0.9, 0.9)


def _on_a_red_table() -> Image.Image:
    image = Image.new("RGB", (600, 800), RED)
    image.paste(Image.new("RGB", (480, 640), PAPER), (60, 80))
    image.paste(texture(1, (300, 400)), (150, 200))
    return image


def test_the_paper_goes_on_where_the_table_was():
    image = _on_a_red_table()
    box = (-60, -400, 660, 1200)
    out = extend(image, box, CLEAN)
    assert out.size == (720, 1600) and out.mode == "RGB"
    got = np.asarray(out, np.int16)
    inside = np.asarray(image, np.int16)[80:720, 60:540]
    assert np.array_equal(got[480:1120, 120:600], inside)  # his drawing is never touched
    got[480:1120, 120:600] = PAPER
    assert np.abs(got - np.array(PAPER)).max() <= 6  # and nothing of the table is left


def test_a_corner_of_the_table_does_not_go_on():
    """A tilted sheet: its clean area still has a little of the table in a corner."""
    image = _on_a_red_table()
    image.paste(Image.new("RGB", (70, 120), (20, 20, 40)), (60, 80))
    out = np.asarray(extend(image, (-60, -400, 660, 1200), CLEAN), np.int16)
    assert np.abs(out[:340] - np.array(PAPER)).max() <= 6  # above it there is only paper


def test_a_piece_of_the_photo_is_only_cut():
    image = _on_a_red_table()
    box = (150, 200, 375, 600)
    assert np.array_equal(np.asarray(extend(image, box, CLEAN)), np.asarray(image.crop(box)))
    assert np.array_equal(np.asarray(extend(image, box)), np.asarray(image.crop(box)))


def test_without_a_scene_its_edges_go_on():
    image = Image.new("RGB", (400, 300), (30, 60, 190))
    image.paste(Image.new("RGB", (400, 150), RED), (0, 0))
    out = np.asarray(extend(image, (0, -200, 400, 500)), np.int16)
    assert np.abs(out[:200] - np.array(RED)).max() <= 6
    assert np.abs(out[500:] - np.array((30, 60, 190))).max() <= 6
