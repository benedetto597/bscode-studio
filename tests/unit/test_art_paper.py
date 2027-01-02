"""Without Claude, the studio finds the sheet of paper by itself: the table stays out."""

from __future__ import annotations

import math
import random

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFilter

from bscode_studio.art.framing import Area, Framing, Scene, Spot, busiest, stage, windows
from bscode_studio.art.paper import find_scene
from tests.art_support import texture

SIZE = (1200, 1600)
SHEET = (200, 260, 1000, 1360)  # the paper, before it is turned
DRAWN = (340, 480, 860, 1100)
DARK, RED_CLOTH, WOOD = (28, 30, 46), (150, 40, 44), (150, 112, 76)
CREAM, GREY = (236, 232, 220), (150, 146, 140)


def table(color, size=SIZE, seed=3) -> Image.Image:
    """Something with a weave or a grain: never one flat color."""
    rng = np.random.default_rng(seed)
    bands = np.repeat(rng.normal(0, 16, (size[1] // 20 + 1, 1, 1)), 20, axis=0)[: size[1]]
    grain = rng.normal(0, 5, (size[1], size[0], 1))
    return Image.fromarray(np.clip(np.array(color) + bands + grain, 0, 255).astype(np.uint8))


def strokes(draw: ImageDraw.ImageDraw, box, seed=5) -> None:
    """A pen drawing that touches the four sides of ``box``."""
    rng, (left, top, right, bottom) = random.Random(seed), box
    draw.ellipse(box, outline=(20, 20, 30), width=7)
    for _ in range(60):
        x, y = rng.uniform(left + 120, right - 120), rng.uniform(top + 140, bottom - 140)
        turn = rng.uniform(0, math.tau)
        end = (x + 90 * math.cos(turn), y + 90 * math.sin(turn))
        draw.line([(x, y), end], fill=(25, 25, 40), width=6)
    draw.ellipse([left + 180, top + 200, left + 300, top + 340], fill=(190, 30, 40))


def photo(color=RED_CLOTH, paper=CREAM, turn=0.0, lined=False, drawn=DRAWN):
    """The photo, where the paper is and where the ink is (both as masks)."""
    shade = np.linspace(1.0, 0.86, SIZE[0])[None, :, None]  # light comes from one side
    sheet = Image.fromarray((np.ones((*SIZE[::-1], 3)) * np.array(paper) * shade).astype(np.uint8))
    if lined:
        lines = ImageDraw.Draw(sheet)
        for y in range(SHEET[1] + 60, SHEET[3], 60):
            lines.line([(0, y), (SIZE[0], y)], fill=(150, 165, 205), width=2)
    plain = sheet.copy()
    strokes(ImageDraw.Draw(sheet), drawn)
    ink = Image.fromarray((np.asarray(sheet) != np.asarray(plain)).any(axis=2))
    mask = Image.new("L", SIZE, 0)
    ImageDraw.Draw(mask).rectangle(SHEET, fill=255)
    sheet, mask, ink = (im.rotate(turn, Image.Resampling.BILINEAR if n < 1 else 0)
                        for n, im in enumerate((sheet, mask, ink.convert("L"))))  # fmt: skip
    image = Image.composite(sheet, table(color), mask).filter(ImageFilter.GaussianBlur(1))
    return image, np.asarray(mask) > 0, np.asarray(ink) > 0


def part(mask: np.ndarray, area: Area) -> np.ndarray:
    height, width = mask.shape
    return mask[
        round(area.top * height) : round(area.bottom * height),
        round(area.left * width) : round(area.right * width),
    ]


@pytest.mark.parametrize("lined", [False, True])
@pytest.mark.parametrize(
    "color, paper", [(RED_CLOTH, CREAM), (DARK, CREAM), (WOOD, CREAM), (DARK, GREY)]
)
def test_it_finds_the_paper_and_the_work(color, paper, lined):
    image, sheet, ink = photo(color, paper, lined=lined)
    scene = find_scene(image)
    assert part(sheet, scene.clean).mean() > 0.985  # almost nothing of the table
    assert part(sheet, scene.clean).sum() > 0.7 * sheet.sum()
    assert part(ink, scene.work).sum() > 0.995 * ink.sum()  # the work is complete
    work, clean = scene.work, scene.clean
    assert clean.left <= work.left < work.right <= clean.right
    assert clean.top <= work.top < work.bottom <= clean.bottom


@pytest.mark.parametrize("turn", [-12, -5, 5, 12])
def test_on_a_tilted_sheet_the_work_comes_first(turn):
    image, sheet, ink = photo(DARK, turn=turn)
    scene = find_scene(image)
    assert part(ink, scene.work).sum() > 0.995 * ink.sum()
    assert part(sheet, scene.clean).mean() > 0.9 > sheet.mean()


def test_a_drawing_next_to_the_edge_is_not_cut():
    image, sheet, ink = photo(DARK, turn=8, drawn=(225, 300, 760, 900))
    scene = find_scene(image)
    assert part(ink, scene.work).sum() > 0.97 * ink.sum()
    assert part(sheet, scene.clean).mean() > 0.8


def test_the_drawing_is_as_large_as_it_can_be():
    """A small drawing on a large sheet: the work is the drawing, not the sheet."""
    image, _, _ = photo(DARK, drawn=(400, 500, 720, 860))
    work = find_scene(image).work
    assert work.right - work.left < 0.45 and work.bottom - work.top < 0.4


@pytest.mark.parametrize(
    "image",
    [
        texture(4, SIZE),  # a painting that fills the photo
        table(RED_CLOTH),  # no paper at all
        Image.new("RGB", SIZE, CREAM),  # paper without a table and without a drawing
        Image.new("RGB", (3, 3), CREAM),
    ],
)
def test_if_it_is_not_sure_the_photo_stays_complete(image):
    assert find_scene(image) is None


def painting(kind: str) -> Image.Image:
    """A work that fills the photo: there is no sheet and no table in it."""
    w, h = SIZE
    if kind == "two colors":
        image = Image.new("RGB", SIZE, (200, 30, 40))
        image.paste((30, 60, 190), (w // 2, 0, w, h))
    elif kind == "sky and ground":
        image = Image.new("RGB", SIZE, CREAM)
        draw = ImageDraw.Draw(image)
        draw.rectangle((0, h * 0.55, w, h), fill=(95, 70, 50))
        for x in range(60, w, w // 9):
            draw.polygon([(x - 40, h * 0.56), (x, h * 0.42), (x + 40, h * 0.56)], fill=(40, 70, 50))
        draw.ellipse((w * 0.6, h * 0.1, w * 0.75, h * 0.2), fill=(200, 90, 60))
    else:  # a pale figure on a dark background
        image = Image.new("RGB", SIZE, (50, 40, 60))
        draw = ImageDraw.Draw(image)
        skin = (225, 205, 185)
        draw.ellipse((w * 0.28, h * 0.12, w * 0.72, h * 0.5), fill=skin)
        draw.polygon(
            [(w * 0.16, h), (w * 0.33, h * 0.46), (w * 0.67, h * 0.46), (w * 0.86, h)], fill=skin
        )
        for x in (0.42, 0.54):
            draw.ellipse((w * x, h * 0.27, w * (x + 0.05), h * 0.3), fill=(20, 20, 20))
    return Image.blend(image, texture(4, SIZE).convert("RGB"), 0.04)


@pytest.mark.parametrize("kind", ["two colors", "sky and ground", "pale figure"])
def test_a_work_that_fills_the_photo_is_not_taken_for_a_sheet(kind):
    assert find_scene(painting(kind)) is None


def test_it_reads_any_photo_and_does_not_change_it():
    image, _, _ = photo(DARK)
    before = image.tobytes()
    scene = find_scene(image)
    assert image.tobytes() == before and find_scene(image) == scene
    assert find_scene(image.convert("L")) is not None
    assert find_scene(image.convert("RGBA")) == scene


def test_what_the_camera_sees_has_no_table():
    image, sheet, _ = photo(DARK)
    scene = find_scene(image)
    for left, top, right, bottom in windows(Framing(scene=scene), image.size, 20):
        seen = sheet[max(0, int(top)) : int(bottom), max(0, int(left)) : int(right)]
        home = stage(image.size, scene)
        assert home[0] - 1 <= left and right <= home[2] + 1
        assert seen.mean() > 0.97


def test_the_busy_places_are_in_the_work():
    """The table is full of detail: without the scene the camera would go there."""
    image, _, _ = photo(RED_CLOTH)
    noisy = Image.composite(image, texture(9, SIZE), Image.new("L", SIZE, 0))
    noisy.paste(image.crop(SHEET), SHEET[:2])
    scene = find_scene(image)
    spots = busiest(noisy, 2, scene)
    assert len(spots) == 2 and all(isinstance(s, Spot) for s in spots)
    for spot in spots:
        assert scene.work.left <= spot.x <= scene.work.right
        assert scene.work.top <= spot.y <= scene.work.bottom
    assert isinstance(scene, Scene)
