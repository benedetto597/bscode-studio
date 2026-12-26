"""Where the pieces of a ``scene`` go and how lines run between them (pure geometry).

Coordinates are CSS px inside the 468x528 content zone. Rows share the height that the title and
the conclusions leave; between two rows there is always room for a line."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

ZONE_W, ZONE_H = 468, 528
TITLE_H, TAG_H = 62, 60
ROW_GAP = {1: 0, 2: 46, 3: 38}  # by rows: a line and its arrow head live here
ART_MAX = {1: 200, 2: 168, 3: 122}  # by pieces in the row
ART_MIN = 50
LABEL_H, NOTE_H, TEXT_GAP = 30, 23, 8
CLEAR = 7  # between a line and what it touches
BOW = 48  # how high a line jumps over the piece in between
ARC_H = 40  # extra room above a row for that jump


@dataclass(frozen=True)
class Spot:
    row: int
    col: int
    cx: float
    top: float  # top of the drawing
    size: float  # side of the drawing
    width: float  # room for its texts
    bottom: float  # end of its texts

    @property
    def cy(self) -> float:
        return self.top + self.size / 2


@dataclass(frozen=True)
class Stage:
    spots: tuple[Spot, ...]
    top: float
    title_top: float
    tags_top: float
    bottom: float


@dataclass(frozen=True)
class Line:
    d: str
    end: tuple[float, float]
    angle: float  # degrees of the arrow head, 0 points right


def layout(
    counts: Sequence[int],
    notes: Sequence[bool],
    *,
    title: bool,
    tags: int,
    arcs: frozenset[int] = frozenset(),
) -> Stage:
    """Spots of the actors, row by row. ``counts`` are pieces per row, ``notes`` says which rows
    have a second line of text and ``arcs`` which ones have a line jumping over a piece."""
    n = len(counts)
    gap = ROW_GAP[n]
    head = TITLE_H if title else 0
    foot = TAG_H * tags
    texts = [TEXT_GAP + LABEL_H + (NOTE_H if note else 0) for note in notes]
    fixed = head + foot + gap * (n - 1) + ARC_H * len(arcs) + sum(texts)
    room = ZONE_H - fixed
    # The same size for every row unless its pieces would not fit side by side.
    share = max(ART_MIN, room / n)
    sizes = [min(ART_MAX[c], share) for c in counts]
    spare = room - sum(sizes)
    if n > 1 and spare > 0:  # one crowded row leaves height for the others
        growing = [i for i, c in enumerate(counts) if ART_MAX[c] > sizes[i]]
        for i in growing:
            sizes[i] = min(ART_MAX[counts[i]], sizes[i] + spare / len(growing))
    title_top = max(0.0, (room - sum(sizes)) / 2)
    y = title_top + head
    spots: list[Spot] = []
    for row, (count, size, text) in enumerate(zip(counts, sizes, texts, strict=True)):
        width = ZONE_W / count
        y += ARC_H if row in arcs else 0
        spots += [
            Spot(row, col, width * (col + 0.5), y, size, width - 8, y + size + text)
            for col in range(count)
        ]
        y += size + text + gap
    rows_end = y - gap
    return Stage(tuple(spots), title_top + head, title_top, rows_end + 12, rows_end + foot)


def _p(x: float, y: float) -> str:
    return f"{x:.1f} {y:.1f}"


def route(a: Spot, b: Spot) -> Line:
    """The line from ``a`` to ``b``. It never runs over a label."""
    if a.row == b.row:
        side = 1 if b.col > a.col else -1
        if abs(a.col - b.col) == 1:
            x0 = a.cx + side * (a.size / 2 + CLEAR)
            x1 = b.cx - side * (b.size / 2 + CLEAR + 4)
            y0, y1 = a.cy, b.cy
            return Line(f"M{_p(x0, y0)}L{_p(x1, y1)}", (x1, y1), 0 if side > 0 else 180)
        y = a.top - CLEAR
        end_y = b.top - CLEAR - 4
        d = f"M{_p(a.cx, y)}C{_p(a.cx, y - BOW)} {_p(b.cx, y - BOW)} {_p(b.cx, end_y)}"
        return Line(d, (b.cx, end_y), 90)
    down = b.row > a.row
    if abs(a.row - b.row) == 1:
        y0 = a.bottom + 2 if down else a.top - CLEAR
        y1 = b.top - CLEAR - 4 if down else b.bottom + CLEAR
        mid = (y0 + y1) / 2
        d = f"M{_p(a.cx, y0)}C{_p(a.cx, mid)} {_p(b.cx, mid)} {_p(b.cx, y1)}"
        return Line(d, (b.cx, y1), 90 if down else -90)
    # Two rows away: around the outside.
    side = 1 if a.cx + b.cx >= ZONE_W else -1
    edge = ZONE_W - 6 if side > 0 else 6
    x0 = a.cx + side * (a.size / 2 + CLEAR)
    x1 = b.cx + side * (b.size / 2 + CLEAR + 4)
    d = f"M{_p(x0, a.cy)}C{_p(edge, a.cy)} {_p(edge, b.cy)} {_p(x1, b.cy)}"
    return Line(d, (x1, b.cy), 180 if side > 0 else 0)


def camera(spot: Spot, stage: Stage, scale: float) -> str:
    """CSS transform (origin 0 0) that moves in on ``spot`` without losing the others."""
    mid_y = (stage.top + stage.tags_top) / 2
    pull = 0.2  # any more and the neighbour's label leaves the frame
    x = spot.cx + pull * (ZONE_W / 2 - spot.cx) - scale * spot.cx
    y = spot.cy + pull * (mid_y - spot.cy) - scale * spot.cy
    return f"translate({x:.1f}px, {y:.1f}px) scale({scale:g})"
