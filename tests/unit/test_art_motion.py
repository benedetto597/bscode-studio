"""Moving the artist's own strokes: only what was marked moves, and the rest stays as it was."""

from __future__ import annotations

import math
from dataclasses import replace

import numpy as np
import pytest
from PIL import Image, ImageDraw

from bscode_studio.art.motion import MAX_STRETCH, Life, Motion, Stroke, envelope

SIZE = (900, 1200)
PAPER, INK, RED = (236, 232, 222), (40, 36, 34), (190, 40, 36)
MOMENTS = [n * 0.2 for n in range(1, 21)]
FACE = ((0.44, 0.2), (0.75, 0.2), (0.75, 0.5), (0.44, 0.5))


def drawing() -> Image.Image:
    """Hair next to the line of a face, a heart, a loose star, and a star over hatching."""
    image = Image.new("RGB", SIZE, PAPER)
    draw = ImageDraw.Draw(image)
    for n in range(14):  # the hair hangs from the top
        draw.line([(250 + n * 9, 250), (236 + n * 9, 420), (250 + n * 9, 590)], INK, width=3)
    draw.arc((390, 250, 660, 590), 0, 360, fill=INK, width=4)
    draw.polygon([(300, 800), (380, 800), (400, 850), (340, 930), (280, 850)], fill=RED)
    star(draw, 700, 820)
    for n in range(24):
        draw.line([(560 + n * 9, 1010), (600 + n * 9, 1120)], INK, width=3)
    star(draw, 680, 1060)
    grain = np.random.default_rng(3).normal(0, 2.5, (SIZE[1], SIZE[0], 1))
    return Image.fromarray(np.clip(np.asarray(image) + grain, 0, 255).astype(np.uint8))


def star(draw: ImageDraw.ImageDraw, x: int, y: int) -> None:
    points = [
        (x + r * math.sin(n * math.pi / 4), y - r * math.cos(n * math.pi / 4))
        for n, r in enumerate((26, 9) * 4)
    ]
    draw.line([*points, points[0]], INK, width=3)


def ring(x: float, y: float, rx: float, ry: float | None = None, n: int = 10):
    ry = rx if ry is None else ry
    turns = [2 * math.pi * k / n for k in range(n)]
    return tuple(
        ((x + rx * math.cos(a)) / SIZE[0], (y + ry * math.sin(a)) / SIZE[1]) for a in turns
    )


HAIR = Stroke(
    "cabello",
    "sway",
    ((0.25, 0.2), (0.43, 0.2), (0.43, 0.36), (0.42, 0.5), (0.25, 0.5), (0.24, 0.36)),
    (0.34, 0.205),
    (0.34, 0.495),
)
HEART = Stroke("corazón", "pulse", ring(340, 860, 78, 84), (340 / 900, 0.72), (340 / 900, 0.72))
STAR = Stroke("estrella", "twinkle", ring(700, 820, 38), (700 / 900, 820 / 1200), (0.77, 0.68))
BUSY = Stroke("gota", "fall", ring(680, 1060, 34), (680 / 900, 1060 / 1200), (0.75, 0.95))


@pytest.fixture(scope="module")
def photo() -> Image.Image:
    return drawing()


def whole(photo: Image.Image, motion: Motion, second: float, **more) -> np.ndarray:
    out = photo.copy()
    if motion.box is not None:
        out.paste(motion.patch(second, **more), motion.box[:2])
    return np.asarray(out).astype(int)


def moved(photo: Image.Image, motion: Motion, **more) -> np.ndarray:
    """How much each pixel changes, at most, in four seconds."""
    still = np.asarray(photo).astype(int)
    return np.max([abs(whole(photo, motion, s, **more) - still).max(-1) for s in MOMENTS], axis=0)


def area(points) -> np.ndarray:
    mask = Image.new("1", SIZE)
    ImageDraw.Draw(mask).polygon([(x * SIZE[0], y * SIZE[1]) for x, y in points], fill=1)
    return np.asarray(mask)


@pytest.mark.parametrize("stroke", [HAIR, HEART, STAR], ids=lambda s: s.move)
def test_only_the_marked_piece_moves(photo, stroke):
    motion = Motion(photo, Life((stroke,)))
    change = moved(photo, motion)
    assert motion.moving == (0,)
    assert change[area(stroke.outline)].max() > 60
    x0, y0, x1, y1 = motion.box
    inside = np.zeros_like(change, dtype=bool)
    inside[y0:y1, x0:x1] = True
    assert change[~inside].max() == 0
    assert x0 >= 0 and y0 >= 0 and x1 <= SIZE[0] and y1 <= SIZE[1]
    assert (x1 - x0) * (y1 - y0) < 0.3 * SIZE[0] * SIZE[1]


def test_what_must_stay_still_does_not_change(photo):
    motion = Motion(photo, Life((HAIR,), still=(FACE,)), strength=1.5)
    change = moved(photo, motion)
    assert change[area(FACE)].max() == 0  # the line of the face is a few pixels away
    assert change[area(HAIR.outline)].max() > 60


def test_it_rests_as_the_photo(photo):
    motion = Motion(photo, Life((HAIR, HEART, STAR)))
    for second in (0.0, 1.3, 8.0):
        assert (whole(photo, motion, second, env=0.0) == np.asarray(photo)).all()
    assert envelope(0, 10) == envelope(10, 10) == 0
    assert envelope(5, 10) == 1 and 0 < envelope(0.3, 10) < 1
    assert envelope(0.5, 0.9) <= 1 and envelope(3, 2) == 0


def test_hair_hangs_from_its_fixed_end(photo):
    change = moved(photo, Motion(photo, Life((HAIR,))))
    near, far = change[245:300, 230:385], change[520:585, 230:385]
    assert far.mean() > 3 * max(near.mean(), 1)


def test_a_loose_piece_needs_bare_paper_around(photo):
    motion = Motion(photo, Life((BUSY, STAR, HEART)))
    assert motion.moving == (1, 2)
    assert moved(photo, motion)[1000:1130].max() == 0


def test_a_loose_piece_leaves_no_trace(photo):
    """Where the star was, there is paper: it is lifted, not copied."""
    fall = Stroke("gota", "fall", STAR.outline, STAR.anchor, (STAR.anchor[0], 0.8))
    motion = Motion(photo, Life((fall,)))
    assert motion.moving == (0,)
    dark = [(whole(photo, motion, s).mean(-1) < 120)[760:900, 640:760].sum() for s in MOMENTS]
    still = (np.asarray(photo).mean(-1) < 120)[760:900, 640:760].sum()
    assert max(dark) < 1.35 * still  # never two stars


@pytest.mark.parametrize("strength", [0.6, 1.0, 1.5])
def test_nothing_folds(photo, strength):
    motion = Motion(photo, Life((HAIR, HEART), still=(FACE,)), strength=strength)
    assert 0 < motion.stretch <= MAX_STRETCH + 1e-6


def test_strength_and_gain_change_how_much_it_moves(photo):
    def total(strength: float, gain: float = 1.0) -> float:
        star_ = Stroke(STAR.name, STAR.move, STAR.outline, STAR.anchor, STAR.toward, gain)
        return float(moved(photo, Motion(photo, Life((star_,)), strength=strength)).sum())

    assert total(0.6) < total(1.0) < total(1.5)
    assert total(1.0, 0.5) < total(1.0)
    off = Stroke(STAR.name, STAR.move, STAR.outline, STAR.anchor, STAR.toward, on=False)
    assert Motion(photo, Life((off,))).moving == ()


@pytest.mark.parametrize("stroke", [HAIR, HEART], ids=lambda s: s.move)
def test_strength_also_counts_for_a_piece_at_its_limit(photo, stroke):
    """The brake holds a piece back at the normal strength; softer must still be softer."""

    def bend(strength: float, gain: float = 1.0) -> float:
        life = Life((replace(stroke, gain=gain),), still=(FACE,))
        return Motion(photo, life, strength=strength).stretch

    normal = bend(1.0)
    assert bend(0.6) == pytest.approx(0.6 * normal, rel=0.1)
    assert bend(1.0, 0.5) == pytest.approx(0.5 * normal, rel=0.1)
    assert bend(1.5) > 1.2 * normal


def test_the_heart_follows_the_song(photo):
    motion = Motion(photo, Life((HEART,)))

    def red(second: float) -> int:
        look = whole(photo, motion, second, beats=(1.0, 2.0, 3.0, 4.0))
        return int(((look[..., 0] - look[..., 1]) > 90).sum())

    for beat in (2.0, 3.0):
        assert red(beat + 0.08) > 1.04 * red(beat + 0.8)


def test_a_quick_song_gets_a_steady_heart(photo):
    """At 120 beats per minute it beats once a second, never in uneven jumps."""
    motion = Motion(photo, Life((HEART,)))
    jitter = (0.01, -0.01, 0.008, -0.012)
    beats = tuple(n * 0.5 + jitter[n % 4] for n in range(12))
    still = np.asarray(photo).astype(int)

    def size(second: float) -> float:
        return float(abs(whole(photo, motion, second, beats=beats) - still).sum())

    strong, weak = [size(n + 0.01) for n in (1, 2, 3, 4)], [size(n + 0.72) for n in (1, 2, 3, 4)]
    assert min(strong) > 3 * max(weak)


@pytest.mark.parametrize(
    "outline",
    [(), ((0.1, 0.1), (0.2, 0.2)), ((0.3, 0.3),) * 5, ((1.4, 1.4), (1.6, 1.4), (1.5, 1.7))],
    ids=["empty", "two points", "no area", "outside"],
)
def test_a_bad_mark_is_ignored(photo, outline):
    motion = Motion(photo, Life((Stroke("x", "sway", outline, (0.1, 0.1), (0.2, 0.2)),)))
    assert motion.moving == () and motion.box is None and motion.stretch == 0


def test_the_same_second_gives_the_same_picture(photo):
    life = Life((HAIR, STAR))
    first, again = Motion(photo, life), Motion(photo, life)
    assert first.patch(1.4).tobytes() == again.patch(1.4).tobytes() == first.patch(1.4).tobytes()
    assert first.patch(1.4).mode == "RGB"
    assert first.patch(1.4).size == (first.box[2] - first.box[0], first.box[3] - first.box[1])
