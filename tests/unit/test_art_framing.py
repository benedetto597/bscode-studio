"""Where the camera looks on a photo: always inside it, sharp, and never in a hurry."""

from __future__ import annotations

import itertools

import numpy as np
import pytest
from PIL import Image

from bscode_studio.art.framing import (
    MAX_SPEED,
    MIN_WINDOW,
    WHOLE,
    Framing,
    Spot,
    busiest,
    extend,
    from_dict,
    is_empty,
    limits,
    looks_the_same,
    settle,
    windows,
)
from tests.art_support import texture

PHONE = (3000, 4000)
SIZES = [PHONE, (4000, 3000), (2000, 2000), (6000, 1500), (1500, 6000), (1440, 1920)]


def peak_speed(boxes) -> float:
    """Fastest step, in screens per second."""
    steps = []
    for (ax, ay, ar, ab), (bx, by, _, _) in itertools.pairwise(boxes):
        steps.append(max(abs(bx - ax) / (ar - ax), abs(by - ay) / (ab - ay)) * 30)
    return max(steps)


def test_how_close_a_photo_lets_us_get():
    near, far = limits(PHONE)
    assert near == pytest.approx(MIN_WINDOW / 3000)
    assert far == pytest.approx(0.75)  # a 9:16 window as tall as the photo
    assert limits((1500, 6000))[1] == 1.0  # narrower than the screen: the whole width
    assert limits((720, 1280)) == (400 / 720, 1.0)  # what is left of a photo sent by chat
    assert limits((500, 700)) is None and limits((600, 800)) is None  # it would look blurry


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize(
    "asked",
    [
        Framing("detail", Spot(0.5, 0.5, 0.3)),
        Framing("detail", Spot(0.0, 1.0, 0.01)),
        Framing("detail", Spot(-4.0, 9.0, 7.0)),
        Framing("travel", Spot(0.0, 0.0, 0.2), Spot(1.0, 1.0, 0.2)),
        Framing("travel", Spot(0.9, 0.1, 0.9), Spot(0.1, 0.9, 0.05)),
    ],
)
def test_every_window_is_inside_sharp_and_vertical(size, asked):
    settled = settle(asked, size, 3.0)
    assert settled.view == asked.view
    boxes = windows(settled, size, 90)
    assert len(boxes) == 90
    for left, top, right, bottom in boxes:
        assert left >= -1e-6 and top >= -1e-6
        assert right <= size[0] + 1e-6 and bottom <= size[1] + 1e-6
        assert right - left >= MIN_WINDOW - 1e-6
        assert (right - left) / (bottom - top) == pytest.approx(9 / 16)
    again = windows(settle(settled, size, 3.0), size, 90)
    assert np.allclose(again, boxes, atol=0.01)  # saying it twice changes nothing


def test_a_small_photo_is_only_shown_whole():
    for asked in (
        Framing("detail", Spot(0.5, 0.5, 0.3)),
        Framing("travel", Spot(0.2, 0.2, 0.3), Spot(0.8, 0.8, 0.3)),
    ):
        assert settle(asked, (600, 800), 3.0) == WHOLE


def test_a_detail_comes_a_little_closer_to_the_same_place():
    size = PHONE
    boxes = windows(settle(Framing("detail", Spot(0.4, 0.6, 0.5)), size, 2.0), size, 60)
    widths = [r - left for left, _, r, _ in boxes]
    assert all(b <= a + 1e-9 for a, b in itertools.pairwise(widths))
    assert widths[-1] / widths[0] == pytest.approx(0.88, abs=0.01)
    for left, top, right, bottom in (boxes[0], boxes[-1]):
        assert (left + right) / 2 == pytest.approx(0.4 * 3000, abs=1)
        assert (top + bottom) / 2 == pytest.approx(0.6 * 4000, abs=1)


@pytest.mark.parametrize("seconds", [3.0, 5.0, 8.0])
def test_a_trip_is_smooth_and_never_in_a_hurry(seconds):
    asked = Framing("travel", Spot(0.15, 0.2, 0.25), Spot(0.85, 0.8, 0.25))
    frames = round(seconds * 30)
    boxes = windows(settle(asked, PHONE, seconds), PHONE, frames)
    assert 0.15 < peak_speed(boxes) <= MAX_SPEED + 1e-6  # shortened, not stopped
    steps = [b[0] - a[0] for a, b in itertools.pairwise(boxes)]
    assert min(steps) >= -1e-9
    middle = steps[len(steps) // 2]
    assert steps[0] < middle / 4 and steps[-1] < middle / 4  # starts and brakes softly
    jumps = [abs(b - a) for a, b in itertools.pairwise(steps)]
    assert max(jumps) < middle / 5


def test_a_short_trip_keeps_its_two_ends():
    size = PHONE
    a, b = Spot(0.45, 0.5, 0.4), Spot(0.55, 0.5, 0.4)
    boxes = windows(settle(Framing("travel", a, b), size, 6.0), size, 180)
    centers = [(left + right) / 2 / 3000 for left, _, right, _ in boxes]
    assert centers[0] == pytest.approx(0.45, abs=0.002)
    assert centers[-1] == pytest.approx(0.55, abs=0.002)


def _on_a_table() -> Image.Image:
    """Paper with the grain of a camera, and two painted zones."""
    grain = np.random.default_rng(1).normal(235, 2.0, (2000, 1500, 3))
    image = Image.fromarray(np.clip(grain, 0, 255).astype(np.uint8))
    image.paste(texture(3, (500, 500)), (80, 100))
    image.paste(texture(4, (500, 500)), (900, 1400))
    return image


def test_when_a_cut_changes_nothing():
    chat = (720, 1280)
    near, far = Spot(0.3, 0.4, 0.35), Spot(0.7, 0.65, 0.35)
    one, other = Framing("detail", near), Framing("detail", far)
    trip = Framing("travel", near, far)
    assert looks_the_same(one, one, PHONE) and not looks_the_same(one, other, PHONE)
    assert looks_the_same(one, trip, PHONE) and looks_the_same(trip, other, PHONE)
    assert not looks_the_same(trip, one, PHONE) and not looks_the_same(other, trip, PHONE)
    face, lips = Framing("detail", Spot(0.45, 0.57, 0.3)), Framing("detail", Spot(0.5, 0.5, 0.3))
    assert looks_the_same(face, lips, chat) and not looks_the_same(face, lips, (6000, 10667))
    for pair in ((WHOLE, one), (one, WHOLE), (WHOLE, WHOLE)):
        assert not looks_the_same(*pair, PHONE)  # complete, it is another picture


def test_bare_paper_is_not_a_detail():
    image = _on_a_table()
    assert is_empty(image, Spot(0.75, 0.25, 0.3))
    assert not is_empty(image, Spot(330 / 1500, 350 / 2000, 0.3))


def test_a_soft_wash_is_not_bare_paper():
    across = Image.linear_gradient("L").resize((1500, 2000))
    paper = Image.new("RGB", (1500, 2000), (247, 243, 232))
    wash = Image.composite(paper, Image.new("RGB", paper.size, (196, 222, 240)), across)
    assert not is_empty(wash, Spot(0.5, 0.5, 0.5))
    shade = Image.composite(paper, Image.new("RGB", paper.size, (222, 218, 207)), across)
    assert is_empty(shade, Spot(0.5, 0.5, 0.5))  # the same paper under a lamp


def test_without_claude_it_looks_where_there_is_more_to_see():
    found = busiest(_on_a_table(), 2)
    assert len(found) == 2
    ys = sorted(spot.y for spot in found)
    assert ys[0] < 0.45 and ys[1] > 0.55
    assert not any(is_empty(_on_a_table(), spot) for spot in found)
    assert busiest(Image.new("RGB", (1500, 2000), "white"), 2) == []


def test_what_is_saved_and_read_again():
    travel = Framing("travel", Spot(0.1, 0.2, 0.3), Spot(0.4, 0.5, 0.6))
    for one in (WHOLE, Framing("detail", Spot(0.1, 0.2, 0.3)), travel):
        assert from_dict(one.as_dict()) == one
    assert from_dict(None) == WHOLE  # an edit saved before this existed
    assert from_dict({"view": "spin"}) == WHOLE
    assert from_dict({"view": "detail", "a": None}) == WHOLE


@pytest.mark.parametrize("side", ["top", "left"])
def test_the_added_paper_has_no_streaks(side):
    """On a grainy photo the edge pixels were repeated outwards as thin lines."""
    grain = np.random.default_rng(5).normal(0, 9, (900, 600, 1))
    photo = Image.fromarray(np.clip(205 + grain, 0, 255).astype(np.uint8).repeat(3, axis=2))
    added = 120
    box = (0, -added, 600, 900) if side == "top" else (-added, 0, 600, 900)
    look = np.asarray(extend(photo, box).convert("L")).astype(float)
    look = look if side == "top" else look.T
    outside = look[added - 20 : added - 2]
    bumps = outside - outside.mean(axis=1, keepdims=True)
    lines = np.corrcoef(bumps[0], bumps[8])[0, 1]  # a streak is the same in every row
    assert abs(lines) < 0.5
    assert abs(outside.mean() - 205) < 4  # still the color of the paper
    kept = np.asarray(photo.convert("L")).astype(float)
    assert (look[added:] == (kept if side == "top" else kept.T)).all()  # the photo is not touched
