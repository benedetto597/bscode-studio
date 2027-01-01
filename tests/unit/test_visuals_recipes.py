"""Each style in words, who chooses it, and the picture that the studio moves by itself."""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

import pytest
from PIL import Image
from test_backdrop_document import _build, _section
from test_visuals_brief import FLOW, STAT, TITLE, WORD, board
from test_visuals_make import BOTH, BRIEF, GEMINI, HF, Eye, _make

from bscode_studio.authoring.base import picture_review_prompt, visuals_prompt
from bscode_studio.brand import Brand
from bscode_studio.render.engine import _backdrops
from bscode_studio.render.html.capture import Backdrop
from bscode_studio.visuals.brief import (
    VisualPlan,
    briefs_for,
    flux_prompt,
    image_prompt,
    motion_prompt,
    visual_plan_schema,
)
from bscode_studio.visuals.recipes import CLIPS, PICTURES
from bscode_studio.visuals.spec import Engine, QuotaExhausted, VisualBrief
from bscode_studio.visuals.store import Visual, ingest_image, save_visuals
from bscode_studio.visuals.styles import keys

STYLES, MOVES = keys(Engine.gemini), keys(Engine.huggingface)
SB = board(TITLE, FLOW, WORD, STAT)
BEATS = [TITLE, WORD]


def test_every_style_has_a_recipe():
    assert set(PICTURES) == set(STYLES) and set(CLIPS) == set(MOVES)


@pytest.mark.parametrize("style", STYLES)
def test_every_look_keeps_the_brand_and_never_shows_text(style):
    brief = VisualBrief("b1", "an open {drawer}", "it closes", style=style)
    brand = Brand()
    said, keywords = image_prompt(brief, brand), flux_prompt(brief)
    assert "an open {drawer}" in said and "an open {drawer}" in keywords
    for color in (brand.accent, brand.warn, brand.bg):
        assert color in said
    assert "only one small" in said and "orange" in said and "no text" in said
    assert "9:16" in said and "upper half" in said and "upper half" in keywords
    assert "blue" in keywords and not re.search(r"\bno\b|without|{accent}|#", keywords)


def test_the_looks_are_really_different():
    said = {s: image_prompt(replace(BRIEF, style=s), Brand()) for s in STYLES}
    assert "toy-like miniature 3D model" in said["objeto_3d"]
    assert "flat vector illustration" in said["plana"].lower()
    assert "isometric" in said["isometrico"].lower()
    assert "paper-cut" in said["papel"]


def test_the_clips_move_as_their_style_says():
    said = {m: motion_prompt(replace(BRIEF, move=m)) for m in MOVES}
    assert "camera moves slowly" in said["camara"] and "Static camera" not in said["camara"]
    assert "drawers open" in said["accion"] and "drawers open" in said["ambiente"]
    assert "ends exactly where it started" in said["ambiente"]


# --- who chooses --------------------------------------------------------------------------


class Artist:
    def __init__(self, style="papel", move="camara"):
        self.style, self.move, self.asked = style, move, []

    def describe_visuals(self, sb, beats, error=None, styles=(), moves=(), hints=""):
        self.asked.append((tuple(styles), tuple(moves)))
        scenes = [
            {"beat_id": b.id, "subject": f"a wooden {n} drawer half open", "motion": "it closes"}
            for n, b in zip(("tall", "small"), beats, strict=False)
        ]
        return VisualPlan.model_validate({"scenes": scenes, "style": self.style, "move": self.move})


def test_the_artist_chooses_among_the_free_styles():
    artist = Artist()
    briefs = briefs_for(artist, SB, BEATS, styles=("plana", "papel"), moves=("camara", "accion"))
    assert {(b.style, b.move) for b in briefs} == {("papel", "camara")}
    assert artist.asked == [(("plana", "papel"), ("camara", "accion"))]


def test_a_style_that_was_not_offered_is_not_used():
    briefs = briefs_for(
        Artist("isometrico", "?"), SB, BEATS, styles=("plana", "papel"), moves=MOVES
    )
    assert {(b.style, b.move) for b in briefs} == {("plana", MOVES[0])}


def test_without_an_artist_the_first_style_is_used():
    briefs = briefs_for(object(), SB, BEATS, styles=("papel",), moves=("ambiente", "camara"))
    assert {(b.style, b.move) for b in briefs} == {("papel", "ambiente")}
    assert {(b.style, b.move) for b in briefs_for(object(), SB, BEATS)} == {("objeto_3d", "accion")}


def test_the_schema_only_asks_for_what_is_open():
    closed = visual_plan_schema(("papel",), ("camara",))
    assert set(closed["properties"]) == {"scenes"} and closed["required"] == ["scenes"]
    both = visual_plan_schema(("papel", "plana"), ("camara", "accion"))
    assert both["properties"]["style"] == {"type": "string", "enum": ["papel", "plana"]}
    assert both["properties"]["move"]["enum"] == ["camara", "accion"]
    assert set(both["required"]) == {"scenes", "style", "move"}


def test_the_prompt_explains_the_fixed_look_or_the_ones_to_choose_from():
    fixed = visuals_prompt(SB, BEATS, None, ("papel",), ("camara",))
    assert PICTURES["papel"].think in fixed and CLIPS["camara"].think in fixed
    assert PICTURES["plana"].think not in fixed and "- style:" not in fixed
    free = visuals_prompt(SB, BEATS, None, ("papel", "plana"), ("camara", "accion"))
    for text in (PICTURES["papel"].think, PICTURES["plana"].think, CLIPS["accion"].think):
        assert text in free
    assert "`papel`" in free and "- style:" in free and "- move:" in free
    assert "$" not in free


# --- looking at it and moving it ----------------------------------------------------------


def test_who_looks_at_it_knows_the_style():
    said = picture_review_prompt("a drawer", "it closes", "texto", False, "plana", "camara")
    assert PICTURES["plana"].expect in said and CLIPS["camara"].expect not in said
    clip = picture_review_prompt("a drawer", "it closes", "texto", True, "plana", "camara")
    assert CLIPS["camara"].expect in clip


def _styled(engines, mdir, move="accion", style="papel", **options):
    import test_visuals_make as base

    before = base.BRIEF
    base.BRIEF = replace(before, style=style, move=move)
    try:
        return _make(engines, mdir=mdir, **options)
    finally:
        base.BRIEF = before


def test_a_picture_keeps_its_style_and_a_clip_its_movement(tmp_path):
    still, gemini, _ = _styled(GEMINI, tmp_path)
    assert (still.style, still.move, still.frames) == ("papel", "", 0)
    assert "paper-cut" in gemini.images[0]
    moving, _, spaces = _styled(BOTH, tmp_path, move="ambiente")
    assert (moving.style, moving.move) == ("papel", "ambiente") and moving.frames > 0
    assert "ends exactly where it started" in spaces.clips[0][1]


@pytest.mark.parametrize("trouble", ["deformed", "no quota"])
def test_the_studio_moves_the_camera_when_the_clip_is_not_good(tmp_path, trouble):
    import test_visuals_make as base

    if trouble == "deformed":
        options = {"critic": Eye("good", "bad")}
    else:
        options = {"spaces": base.Engines(base.DIM, clip_error=QuotaExhausted("Sin cuota."))}
    visual, _, _ = _styled(HF, tmp_path, move="camara", **options)
    assert (visual.move, visual.frames) == ("camara", 0)
    assert visual.note == "La cámara la mueve el estudio."


@pytest.mark.parametrize("move", ["accion", "ambiente"])
def test_the_other_movements_leave_a_still_picture(tmp_path, move):
    visual, _, _ = _styled(HF, tmp_path, move=move, critic=Eye("good", "bad"))
    assert (visual.move, visual.frames) == ("", 0)
    assert visual.note.startswith("Sin movimiento: ")


def test_a_travelling_picture_goes_closer_than_the_usual_push():
    html = _build(b2=Backdrop(Path("b2.jpg"), travel=True))
    layer = _section(html, 1)
    assert re.findall(r"bdTravel ([\d.]+)s \S+ ([\d.]+)s both", layer) == [("4.0000", "3.0000")]
    assert "bdPush" not in layer
    assert "@keyframes bdTravel" in html


def test_the_render_knows_which_picture_travels(tmp_path):
    for beat_id in ("b1", "b3"):
        src = tmp_path / "raw.png"
        Image.new("RGB", (90, 160), "blue").save(src)
        ingest_image(src, tmp_path, beat_id, "#0d1117")
    save_visuals(
        tmp_path,
        {"b1": Visual("b1", "gemini"), "b3": Visual("b3", "huggingface", move="camara")},
    )
    jobs = _backdrops(SB, tmp_path)
    assert {k: v["travel"] for k, v in jobs.items()} == {"b1": False, "b3": True}
