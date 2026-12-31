"""Beat kinds group E, the ones that explain one thing: anatomy, cycle, layers, zoom.

Styles go in ``static/kinds/kinds_e.css``. Register every kind in ``KINDS``. Coordinates are CSS
px inside the 468x528 content zone.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

from bscode_studio.render.html.art import RESTING_LEVEL, Fill, art_file, seconds
from bscode_studio.render.html.kind_spec import KindSpec
from bscode_studio.render.html.kinds_a import _safe_uid
from bscode_studio.render.html.kinds_d import _opening_schedule, _title
from bscode_studio.render.html.schedule import StepSpec, Timed
from bscode_studio.render.html.stage import TITLE_H, ZONE_H, ZONE_W
from bscode_studio.render.html.textwidth import fit_px
from bscode_studio.storyboard.explain import (
    AnatomyParams,
    CycleParams,
    LayersParams,
    ZoomParams,
)
from bscode_studio.storyboard.schema import Beat
from bscode_studio.voice.transcribe import Word

RESTING = Fill("rest", RESTING_LEVEL)
TEXT_X = 268  # where the texts of anatomy and layers begin
TEXT_W = ZONE_W - TEXT_X


def _head(params: Any) -> float:
    return TITLE_H if params.title else 0


def _rows(count: int, top: float, tallest: float) -> tuple[list[float], float]:
    """Centres of ``count`` rows in the zone under ``top``, and their height."""
    height = min(tallest, (ZONE_H - top) / count)
    first = top + (ZONE_H - top - height * (count - 1)) / 2
    return [first + height * i for i in range(count)], height


def _texts(items: Sequence[Any], width: float) -> dict[str, int]:
    """One size for all the names and one for all the notes: they are read as a list."""
    return {
        "label_size": min(fit_px(i.label, width, 27, 16) for i in items),
        "note_size": min((fit_px(i.note, width, 18, 15) for i in items if i.note), default=0),
    }


# --- anatomy -----------------------------------------------------------------

DRAWING = 232  # side of the large drawing
_ACROSS = {"left": 0.2, "center": 0.5, "right": 0.8}
_DOWN = {"top": 0.2, "center": 0.5, "bottom": 0.8}


def _anchor(at: str) -> tuple[float, float]:
    """Where a named part of the drawing is, from 0 to 1."""
    words = at.split("-")
    x = next((_ACROSS[w] for w in words if w in ("left", "right")), 0.5)
    y = next((_DOWN[w] for w in words if w in ("top", "bottom")), 0.5)
    return x, y


def plan_anatomy(
    beat: Beat,
    start: float,
    duration: float,
    fps: int,
    words: Sequence[Word] | None = None,
) -> dict[str, Any]:
    """A large drawing on the left; each part gets a line to its name on the right."""
    params = beat.typed_params
    assert isinstance(params, AnatomyParams)
    parts = params.parts
    specs = [StepSpec(weight=0.8, max_anim=0.6)]
    specs += [StepSpec(weight=1.1, max_anim=0.6, anchor=p.on or p.label) for p in parts]
    timed = _opening_schedule(specs, start, duration, fps, words)
    centres, height = _rows(len(parts), _head(params), 104)
    top = (centres[0] + centres[-1]) / 2 - DRAWING / 2

    def upright(k: int) -> tuple[float, float]:
        x, y = _anchor(parts[k].at)
        return y, x if y < 0.5 else -x

    views: list[dict[str, Any]] = [{} for _ in parts]
    # From top to bottom in the order of the drawing, so that no line crosses another.
    for row, k in zip(centres, sorted(range(len(parts)), key=upright), strict=True):
        x, y = _anchor(parts[k].at)
        ax, ay = 8 + x * DRAWING, top + y * DRAWING
        elbow = TEXT_X - 34 if ax < TEXT_X - 60 else TEXT_X - 26
        views[k] = {
            "x": ax,
            "y": ay,
            "row": row,
            "path": f"M{ax:.1f} {ay:.1f}L{elbow:.1f} {row:.1f}H{TEXT_X - 10}",
            "label": parts[k].label,
            "note": parts[k].note,
            "when": timed[k + 1],
        }
    return {
        "title": _title(params.title),
        "title_when": Timed(start=start, dur=max(timed[0].dur, 1 / fps)),
        "title_top": max(0.0, min(top, centres[0] - height / 2) - _head(params)),
        "art": art_file(params.art),
        "fill": RESTING,
        "tone": params.tone,
        "size": DRAWING,
        "top": top,
        "art_when": timed[0],
        "text_x": TEXT_X,
        "text_w": TEXT_W,
        "parts": views,
        "steps": timed,
    } | _texts(parts, TEXT_W - 4)


# --- cycle -------------------------------------------------------------------

RING = 152  # radius
LAP_SECONDS = 3.2


def _turned(angle: float, cy: float) -> tuple[float, float]:
    return ZONE_W / 2 + RING * math.cos(angle), cy + RING * math.sin(angle)


def plan_cycle(
    beat: Beat,
    start: float,
    duration: float,
    fps: int,
    words: Sequence[Word] | None = None,
) -> dict[str, Any]:
    """Pieces around a ring. Each arrow brings the next one and the last closes the circle."""
    params = beat.typed_params
    assert isinstance(params, CycleParams)
    stops, n = params.stops, len(params.stops)
    size = {3: 118, 4: 104, 5: 92}[n]
    specs = [StepSpec(weight=1.0, max_anim=0.55, anchor=s.on or s.label) for s in stops]
    specs.append(StepSpec(weight=1.0, max_anim=0.7))
    timed = _opening_schedule(specs, start, duration, fps, words)
    label_h = 28
    head = _head(params)
    angles = [-math.pi / 2 + 2 * math.pi * i / n for i in range(n)]
    lowest = max(math.sin(a) for a in angles) * RING + size / 2 + label_h
    room = ZONE_H - head - (RING + size / 2 + lowest)
    cy = head + max(0.0, room / 2) + RING + size / 2
    end = start + duration

    def gap(angle: float, way: int) -> float:
        """How far from a piece its arrow stays: more where its name is in the way."""
        below = math.cos(angle) * way > 0.2 or math.sin(angle) < -0.9
        return (size / 2 + (label_h + 8 if below else 10)) / RING

    arrows = []
    for i, a in enumerate(angles):
        b = angles[i] + 2 * math.pi / n
        a0, a1 = a + gap(a, 1), b - gap(b, -1) - 0.05
        if a1 - a0 < 0.12:  # crowded: a short arrow in the middle of the way
            mid = (a0 + a1) / 2
            a0, a1 = mid - 0.07, mid + 0.07
        (x0, y0), (x1, y1) = _turned(a0, cy), _turned(a1, cy)
        arrows.append(
            {
                "d": f"M{x0:.1f} {y0:.1f}A{RING} {RING} 0 0 1 {x1:.1f} {y1:.1f}",
                "x": x1,
                "y": y1,
                "angle": math.degrees(a1 + math.pi / 2),
                "tone": stops[i].tone,
                "when": timed[i + 1],
                "last": i == n - 1,
            }
        )
    views = []
    for i, (stop, a) in enumerate(zip(stops, angles, strict=True)):
        x, y = _turned(a, cy)
        width = min(196.0, 2 * min(x, ZONE_W - x))
        views.append(
            {
                "x": x,
                "y": y,
                "w": width,
                "art": art_file(stop.art),
                "label": stop.label,
                "note": stop.note,
                "tone": stop.tone,
                "when": timed[i],
                # Its note stays in the middle until the next piece speaks.
                "gone": timed[i + 1].start,
            }
        )
    lap = timed[-1].start + timed[-1].dur
    notes = [s.note for s in stops if s.note]
    return {
        "uid": _safe_uid(beat, start),
        "title": _title(params.title),
        "title_when": Timed(start=start, dur=max(timed[0].dur, 1 / fps)),
        "title_top": max(0.0, cy - RING - size / 2 - head - 6),
        "fill": RESTING,
        "size": size,
        "label_size": min(fit_px(v["label"], v["w"] - 6, 22 if n < 5 else 20, 15) for v in views),
        "note_size": min((_wrapped(t, 176, 20) for t in notes), default=0),
        "stops": views,
        "arrows": arrows,
        "ring": f"M{ZONE_W / 2:.1f} {cy - RING:.1f}"
        f"A{RING} {RING} 0 0 1 {ZONE_W / 2:.1f} {cy + RING:.1f}"
        f"A{RING} {RING} 0 0 1 {ZONE_W / 2:.1f} {cy - RING:.1f}",
        "center": params.center,
        "center_size": fit_px(params.center, 180, 40, 22) if params.center else 0,
        "center_y": cy,
        "closed": timed[-1],
        "lap": {
            "start": lap,
            "dur": LAP_SECONDS,
            "loops": max(1, math.ceil((end - lap) / LAP_SECONDS)),
        },
        "steps": timed,
    }


def _wrapped(text: str, width: float, biggest: int) -> int:
    """Size for a text that may take two lines."""
    words = text.split()
    pairs = [(" ".join(words[:i]), " ".join(words[i:])) for i in range(1, len(words))]
    best = max(
        (min(fit_px(a, width, biggest, 15), fit_px(b, width, biggest, 15)) for a, b in pairs),
        default=15,
    )
    return max(best, fit_px(text, width, biggest, 15))


# --- layers ------------------------------------------------------------------

SLAB_W = 236


def plan_layers(
    beat: Beat,
    start: float,
    duration: float,
    fps: int,
    words: Sequence[Word] | None = None,
) -> dict[str, Any]:
    """A block that comes apart: the slabs slide away from each other and get their names."""
    params = beat.typed_params
    assert isinstance(params, LayersParams)
    items, n = params.items, len(params.items)
    specs = [StepSpec(weight=0.7, max_anim=0.45), StepSpec(weight=1.0, max_anim=0.8)]
    specs += [StepSpec(weight=1.0, max_anim=0.5, anchor=i.on or i.label) for i in items]
    if params.focus is not None:
        specs.append(StepSpec(weight=0.9, max_anim=0.5))
    timed = _opening_schedule(specs, start, duration, fps, words)
    thick = 20 if n < 5 else 16
    row = min(116.0, (ZONE_H - _head(params) - thick) / (n + 0.12))
    slab_h = min(112.0, row * 1.12)
    middle_row = _head(params) + (ZONE_H - _head(params)) / 2
    centres = [middle_row + (i - (n - 1) / 2) * row for i in range(n)]
    middle = (centres[0] + centres[-1]) / 2
    shut = [middle + (i - (n - 1) / 2) * (thick + 3) for i in range(n)]  # one on another
    views = [
        {
            "y": centres[i],
            "from": shut[i] - centres[i],
            "label": item.label,
            "note": item.note,
            "art": art_file(item.art) if item.art else None,
            "tone": item.tone,
            "when": timed[2 + i],
            "z": n - i,
            "lost": params.focus is not None and i != params.focus,
            "won": i == params.focus,
        }
        for i, item in enumerate(items)
    ]
    return {
        "title": _title(params.title),
        "title_when": Timed(start=start, dur=max(timed[0].dur, 1 / fps)),
        "title_top": max(0.0, centres[0] - slab_h / 2 - _head(params) - 10),
        "fill": RESTING,
        "slab": {"w": SLAB_W, "h": slab_h, "thick": thick},
        "art_size": slab_h * 0.58,
        "text_x": TEXT_X,
        "text_w": TEXT_W,
        "block_when": timed[0],
        "open_when": timed[1],
        "items": views,
        "focus_when": timed[-1] if params.focus is not None else None,
        "steps": timed,
    } | _texts(items, TEXT_W - 4)


# --- zoom --------------------------------------------------------------------

CRUMB = 52


def plan_zoom(
    beat: Beat,
    start: float,
    duration: float,
    fps: int,
    words: Sequence[Word] | None = None,
) -> dict[str, Any]:
    """The camera falls into each thing and finds the next one in its middle."""
    params = beat.typed_params
    assert isinstance(params, ZoomParams)
    levels, n = params.levels, len(params.levels)
    specs = [StepSpec(weight=1.0, max_anim=0.5)]
    specs += [StepSpec(weight=1.2, max_anim=1.0, anchor=i.on or i.label) for i in levels[1:]]
    timed = _opening_schedule(specs, start, duration, fps, words)
    head = _head(params)
    size = min(290.0, ZONE_H - head - CRUMB - 100)
    top = head + 6
    views = []
    for i, (level, when) in enumerate(zip(levels, timed, strict=True)):
        leaves = timed[i + 1] if i < n - 1 else None
        moves = []
        if i == 0:
            moves.append(
                f"pop {seconds(max(0.001, when.dur))} var(--ease) {seconds(when.start)} both"
            )
        else:
            moves.append(
                f"e-dive-in {seconds(max(0.001, when.dur))} ease-in-out {seconds(when.start)} both"
            )
        if leaves:
            moves.append(
                f"e-dive-out {seconds(max(0.001, leaves.dur))} ease-in-out "
                f"{seconds(leaves.start)} forwards"
            )
        else:
            rest = start + duration - when.start - when.dur
            moves.append(
                f"e-settle {seconds(max(0.001, rest))} linear {seconds(when.start + when.dur)}"
                " forwards"
            )
        views.append(
            {
                "art": art_file(level.art),
                "label": level.label,
                "note": level.note,
                "tone": level.tone,
                "when": when,
                "gone": leaves,
                "move": ", ".join(moves),
            }
        )
    return {
        "title": _title(params.title),
        "title_when": Timed(start=start, dur=max(timed[0].dur, 1 / fps)),
        "title_top": 0,
        "fill": RESTING,
        "size": size,
        "top": top,
        "text_top": top + size + 12,
        "label_size": min(fit_px(i.label, ZONE_W, 40, 24) for i in levels),
        "note_size": min((fit_px(i.note, ZONE_W, 23, 16) for i in levels if i.note), default=0),
        "crumb": CRUMB,
        "crumbs_top": ZONE_H - CRUMB,
        "levels": views,
        "steps": timed,
    }


KINDS: dict[str, KindSpec] = {
    "anatomy": KindSpec("kinds/anatomy.html.j2", plan_anatomy),
    "cycle": KindSpec("kinds/cycle.html.j2", plan_cycle),
    "layers": KindSpec("kinds/layers.html.j2", plan_layers),
    "zoom": KindSpec("kinds/zoom.html.j2", plan_zoom),
}
