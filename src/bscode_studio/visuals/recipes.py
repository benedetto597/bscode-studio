"""How each style is asked for: the words for every engine, for the one who thinks of the picture
and for the one who looks at it afterwards.

Gemini follows whole sentences and what must not appear. FLUX follows keywords, ignores colour
codes and tends to draw what it is told to leave out, so nothing is said to it in the negative.
Fields in braces are filled by :mod:`bscode_studio.visuals.brief`."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class PictureRecipe:
    gemini: str  # {subject}, {accent}, {warn} and {bg}
    flux: str  # {subject}
    think: str  # for the art director: what kind of subject this style needs
    expect: str  # for the reviewer: what is right in this style


@dataclass(frozen=True)
class ClipRecipe:
    think: str
    prompt: str = ""  # {motion}; empty when the studio moves the picture by code
    expect: str = ""


_BLANK = (
    "Every surface is blank: no text, no letters, no numbers, no logos, no watermarks, no people, "
    "no hands."
)

PICTURES: Mapping[str, PictureRecipe] = {
    "objeto_3d": PictureRecipe(
        gemini=(
            "A studio photograph of one toy-like miniature 3D model: {subject}. It is made of "
            "smooth matte plastic: its main parts are vivid blue ({accent}), the others white or "
            "light blue, and only one small detail is orange ({warn}). Vertical 9:16 frame. The "
            "model is large, whole and centered in the upper half, seen slightly from above at a "
            "three-quarter angle, with soft light from the upper left and a gentle shadow. The "
            "lower half and everything around it are the same empty dark background ({bg}). "
            "Simple thick shapes that are recognized at a glance on a phone. " + _BLANK
        ),
        flux=(
            "{subject}, toy-like miniature 3D model, smooth matte plastic, vivid royal blue and "
            "white parts, blank unmarked surfaces, single object, whole object in frame, "
            "three-quarter view from slightly above, centered in the upper half, soft studio "
            "light from upper left, gentle shadow, empty near-black navy background, dark empty "
            "lower half, thick simple shapes, clean minimal product render, octane render, sharp "
            "focus"
        ),
        think="One object, or one with a second one that touches it, as a solid plastic toy.",
        expect="One solid toy-like object on a dark background.",
    ),
    "plana": PictureRecipe(
        gemini=(
            "A flat vector illustration in the style of a modern poster: {subject}. Only big "
            "geometric shapes with solid, even fills and crisp edges: no gradients, no shading, "
            "no shadows, no outlines, no texture and no perspective, everything seen straight "
            "from the front. The main shapes are vivid blue ({accent}), the others white or light "
            "blue, and only one small detail is orange ({warn}). Vertical 9:16 frame. The drawing "
            "is large, whole and centered in the upper half. The lower half and everything around "
            "it are one single flat dark color ({bg}). It is recognized at a glance on a phone. "
            + _BLANK
        ),
        flux=(
            "{subject}, flat vector illustration, modern minimal poster, front view, solid even "
            "color fills, crisp geometric shapes, vivid royal blue and white shapes, blank "
            "unmarked surfaces, whole drawing in frame, centered in the upper half, plain "
            "near-black navy background, dark empty lower half, bold simple silhouette, clean "
            "edges, screen print"
        ),
        think=(
            "One bold silhouette seen from the front, like a road sign or a poster: an object "
            "whose outline alone says what it is and what state it is in."
        ),
        expect="A flat front-view illustration with solid fills; without volume it is right.",
    ),
    "isometrico": PictureRecipe(
        gemini=(
            "An isometric miniature scene: {subject}. It is one small complete place standing on "
            "a thick square tile that floats in the dark, seen from above in exact isometric "
            "projection, with parallel edges that never converge. Smooth matte plastic: the main "
            "parts are vivid blue ({accent}), the others white or light blue, and only one small "
            "detail is orange ({warn}). Soft even light and a gentle shadow. Vertical 9:16 frame. "
            "The whole tile is large and centered in the upper half. The lower half and "
            "everything around it are the same empty dark background ({bg}). Few thick parts, "
            "each one recognized at a glance on a phone. " + _BLANK
        ),
        flux=(
            "{subject}, isometric miniature diorama on a thick square floating tile, isometric "
            "projection from above, small complete place, few thick chunky parts, smooth matte "
            "plastic, vivid royal blue and white, blank unmarked surfaces, whole tile in frame, "
            "centered in the upper half, soft even light, empty near-black navy background, dark "
            "empty lower half, clean 3D render, sharp focus"
        ),
        think=(
            "Not one object but one small complete place: a room, a yard, a station, a workshop, "
            "with three to five big parts and the thing that happens in the middle of it."
        ),
        expect=(
            "A small complete place on a tile, seen from above; several parts that belong to the "
            "same place are right."
        ),
    ),
    "papel": PictureRecipe(
        gemini=(
            "A photograph of layered paper-cut art: {subject}. It is built from five or six "
            "sheets of thick matte paper, one in front of the other like in a shadow box, each "
            "with clean cut edges and a soft shadow on the sheet behind it, so the depth is easy "
            "to see. The main sheets are vivid blue ({accent}), others white or light blue, and "
            "only one small piece is orange ({warn}). Seen from the front. Vertical 9:16 frame. "
            "The figure is large, whole and centered in the upper half. The lower half and "
            "everything around it are one empty sheet of dark paper ({bg}). Simple thick shapes "
            "that are recognized at a glance on a phone. " + _BLANK
        ),
        flux=(
            "{subject}, layered paper cut art, shadow box, stacked sheets of thick matte paper, "
            "clean cut edges, soft shadows between layers, visible depth, vivid royal blue and "
            "white paper, blank unmarked surfaces, front view, whole figure in frame, centered in "
            "the upper half, plain near-black navy paper background, dark empty lower half, simple "
            "thick shapes, studio photo, sharp focus"
        ),
        think=(
            "One object or a tiny scene that can be cut out of paper: clear outlines one in front "
            "of the other, where what is behind or inside matters."
        ),
        expect="Layers of cut paper with soft shadows between them, seen from the front.",
    ),
}

CLIPS: Mapping[str, ClipRecipe] = {
    # The studio moves the camera by code: no clip is asked for.
    "camara": ClipRecipe(
        think="Nothing moves but the camera: say in `motion` which part it goes toward.",
        expect="Only the camera moves, toward the subject; the subject itself must stay still.",
    ),
    "accion": ClipRecipe(
        prompt=(
            "Static camera, locked off, one continuous shot. {motion}. The movement is slow, "
            "smooth and clearly visible. It is always the same single object: it keeps its shape, "
            "materials, colors and place, and nothing else appears. The dark background stays "
            "still and empty. Soft studio light, no text, no cuts."
        ),
        think=(
            "The one change that happens to that same object, from how it starts to how it ends: "
            "one rigid part that opens, falls, turns or slides. Nothing that melts, multiplies or "
            "turns into something else. The part is big and solid: never paper, cloth, liquid, "
            "many small pieces or something that comes in from outside."
        ),
        expect="The object does one change and keeps its shape.",
    ),
    "ambiente": ClipRecipe(
        prompt=(
            "Static camera, locked off, one continuous shot, a calm loop. {motion}. The movement "
            "is very small and soft, like breathing, and ends exactly where it started. Everything "
            "else is still, the subject keeps its shape, materials and colors, the dark background "
            "stays empty. Soft light, no text, no cuts."
        ),
        think=(
            "A very small movement that repeats and comes back to where it started: it sways, "
            "floats, swings, or one part turns slowly. Only one thing moves; never pages, cloth, "
            "liquid or many pieces."
        ),
        expect="A small soft movement that comes back; barely moving is right.",
    ),
}
