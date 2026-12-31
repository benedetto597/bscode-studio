"""Where the things of a mural are, and what an author must correct before it can be drawn."""

from __future__ import annotations

import math
from collections.abc import Iterable

from bscode_studio.flat.schema import ENTER, PLANE, Drawing, Mural, Stroke
from bscode_studio.world.kit import check_scenery, spread_out

Box = tuple[float, float, float, float]  # x0, y0, x1, y1
_ROOM = 0.15  # things may touch this much before they count as one over the other


def _points(part: Stroke) -> list[tuple[float, float]]:
    """The corners of a shape around its own centre, before it is turned."""
    if part.points is not None:
        return list(part.points)
    w, h = part.size or (1, 1)
    if part.shape == "arc":
        w = h = w + h
    return [(x, y) for x in (-w / 2, w / 2) for y in (-h / 2, h / 2)]


def part_box(part: Stroke) -> Box:
    a = math.radians(part.rot)
    line = part.width / 2 if part.shape == "line" or part.paint == "stroke" else 0
    grow = line + (part.around[1] if part.around else 0)
    pts = [(x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a))
           for x, y in _points(part)]  # fmt: skip
    (x, y), (dx, dy) = part.at, ((part.n - 1) * s for s in part.step)
    return (
        x + min(p[0] for p in pts) - grow + min(0, dx),
        y + min(p[1] for p in pts) - grow + min(0, dy),
        x + max(p[0] for p in pts) + grow + max(0, dx),
        y + max(p[1] for p in pts) + grow + max(0, dy),
    )


def footprint(thing: Drawing) -> Box:
    boxes = [part_box(p) for p in thing.parts]
    a = math.radians(thing.turn)
    corners = [
        (x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a))
        for b in boxes
        for x in (b[0], b[2])
        for y in (b[1], b[3])
    ]
    xs = [thing.at[0] + c[0] * thing.scale for c in corners]
    ys = [thing.at[1] + c[1] * thing.scale for c in corners]
    return min(xs), min(ys), max(xs), max(ys)


def _overlap(a: Drawing, b: Drawing) -> bool:
    p, q = footprint(a), footprint(b)
    return min(p[2], q[2]) - max(p[0], q[0]) > _ROOM and min(p[3], q[3]) - max(p[1], q[1]) > _ROOM


def check_mural(mural: Mural, beat_ids: Iterable[str]) -> list[str]:
    return check_scenery(mural, beat_ids, _overlap, ENTER)


def tidy_mural(mural: Mural) -> Mural:
    return spread_out(mural, _overlap, PLANE)
