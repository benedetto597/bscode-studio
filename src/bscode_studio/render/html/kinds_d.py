"""Beat kinds group D, the drawn ones: scene, chart, timeline, versus.

The pieces are partials in ``templates/art``; styles go in ``static/kinds/art.css`` and
``static/kinds/kinds_d.css``. Register every kind in ``KINDS``.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Any

from markupsafe import Markup

from bscode_studio.render.html.acts import Acts
from bscode_studio.render.html.art import RESTING_LEVEL, Fill, art_file, seconds
from bscode_studio.render.html.kind_spec import KindSpec
from bscode_studio.render.html.kinds_a import _safe_uid
from bscode_studio.render.html.kinds_c import (
    _count_decimals,
    _format_target,
    _formatted_num_len,
)
from bscode_studio.render.html.schedule import StepSpec, Timed, schedule
from bscode_studio.render.html.stage import ZONE_W, camera, layout, route
from bscode_studio.render.html.textwidth import fit_px, sans_em
from bscode_studio.storyboard.art import FILLABLE
from bscode_studio.storyboard.drawn import (
    ChartParams,
    SceneParams,
    Series,
    Side,
    Step,
    TimelineParams,
    VersusParams,
)
from bscode_studio.storyboard.schema import Beat
from bscode_studio.voice.transcribe import Word

ZOOM = 1.16
FOCUS_SECONDS = (0.9, 2.6)

# weight in the beat, longest animation in seconds
_STEP: dict[str, tuple[float, float]] = {
    "show": (1.0, 0.5),
    "link": (0.9, 0.55),
    "send": (1.25, 1.05),
    "fill": (1.2, 0.9),
    "mark": (0.9, 0.45),
    "focus": (1.2, 0.5),
    "say": (0.9, 0.4),
    "tag": (1.0, 0.45),
    "morph": (1.2, 0.7),
    "swap": (1.2, 0.8),
    "multiply": (1.2, 0.9),
    "break": (1.1, 0.7),
    "scan": (1.2, 1.1),
    "count": (1.2, 1.0),
    "drop": (1.1, 0.75),
    "orbit": (1.0, 0.45),
}
_ENTER = {  # by ``how``: animation and its curve
    "pop": ("pop", "var(--ease)"),
    "fall": ("d-fall-in", "var(--spring)"),
    "slide": ("d-slide-in", "var(--ease)"),
    "grow": ("d-grow-in", "var(--spring)"),
    "spin": ("d-spin-in", "var(--ease)"),
}
_MARK_TONE = {"ok": "green", "fail": "orange", "warn": "orange"}


@dataclass(frozen=True)
class _Clock:
    """Steps of a beat with what comes after each one."""

    timed: list[Timed]
    end: float
    fps: int

    def until_next(self, k: int) -> float:
        nxt = self.timed[k + 1].start if k + 1 < len(self.timed) else self.end
        return nxt - self.timed[k].start


def _title(text: str | None) -> dict[str, Any] | None:
    return {"text": text, "size": fit_px(text, ZONE_W, 38, 24)} if text else None


def _join(moves: Sequence[str]) -> str:
    return f"animation: {', '.join(moves)};" if moves else ""


def _arcs(params: SceneParams) -> frozenset[int]:
    """Rows where a line has to jump over the piece in the middle."""
    place = {a.id: (r, c) for r, row in enumerate(params.rows) for c, a in enumerate(row)}
    jumps = set()
    for s in params.steps:
        if not s.to:
            continue
        a, b = place[s.who[0]], place[s.to]
        if s.do == "swap":
            place[s.who[0]], place[s.to] = b, a
        elif a[0] == b[0] and abs(a[1] - b[1]) > 1:
            jumps.add(a[0])
    return frozenset(jumps)


def _opening_schedule(
    specs: list[StepSpec],
    start: float,
    duration: float,
    fps: int,
    words: Sequence[Word] | None,
) -> list[Timed]:
    """The usual schedule, but the first step opens the scene instead of waiting for its word.

    Waiting left the screen empty for as long as the sentence took to reach that word.
    """
    return schedule([replace(specs[0], anchor=None), *specs[1:]], start, duration, fps, words)


def plan_scene(
    beat: Beat,
    start: float,
    duration: float,
    fps: int,
    words: Sequence[Word] | None = None,
) -> dict[str, Any]:
    """Place the pieces and turn each step into animations on the video clock."""
    params = beat.typed_params
    assert isinstance(params, SceneParams)
    uid = _safe_uid(beat, start)
    actors = params.actors
    tags = sum(s.do == "tag" for s in params.steps)
    row_of = {a.id: r for r, row in enumerate(params.rows) for a in row}
    notes = [any(a.note for a in row) for row in params.rows]
    for s in params.steps:
        if s.do == "swap":  # whoever moves takes its note along
            pair = (row_of[s.who[0]], row_of[s.to or ""])
            notes[pair[0]] = notes[pair[1]] = notes[pair[0]] or notes[pair[1]]
    stage = layout(
        [len(row) for row in params.rows],
        notes,
        title=params.title is not None,
        tags=min(tags, 1) if len(params.rows) == 3 else tags,
        arcs=_arcs(params),
    )
    spots = {a.id: spot for a, spot in zip(actors, stage.spots, strict=True)}

    # Whoever is not introduced by a ``show`` is there from the beginning.
    introduced = {ref for s in params.steps if s.do == "show" for ref in s.who}
    opening = [a.id for a in actors if a.id not in introduced]
    specs = [StepSpec(weight=0.8, max_anim=0.5)] if opening else []
    specs += [
        StepSpec(weight=_STEP[s.do][0], max_anim=_STEP[s.do][1], anchor=s.on) for s in params.steps
    ]
    timed = _opening_schedule(specs, start, duration, fps, words)
    clock = _Clock(timed[1:] if opening else timed, start + duration, fps)

    appears: dict[str, tuple[float, float]] = {}
    entrances: dict[str, str] = {}
    for order, ref in enumerate(opening):
        appears[ref] = (timed[0].start + min(0.12, timed[0].dur / 4) * order, timed[0].dur)
    for step, when in zip(params.steps, clock.timed, strict=True):
        for order, ref in enumerate([*step.who, *([step.to] if step.to else [])]):
            # A piece used before its ``show`` comes in when it is needed.
            appears.setdefault(ref, (when.start + min(0.12, when.dur / 4) * order, when.dur))
            entrances.setdefault(ref, step.how)

    fills = {
        a.id: Fill(
            f"{uid}-{k}",
            a.level
            if a.level is not None
            else (
                0.0
                if any(s.do == "fill" and s.who == [a.id] for s in params.steps)
                else RESTING_LEVEL
            ),
        )
        for k, a in enumerate(actors)
    }
    motions: dict[str, list[str]] = {a.id: [] for a in actors}  # the drawing itself
    dims: dict[str, list[str]] = {a.id: [] for a in actors}
    marks: list[dict[str, Any]] = []
    bubbles: list[dict[str, Any]] = []
    lines: list[dict[str, Any]] = []
    packets: list[dict[str, Any]] = []
    pills: list[dict[str, Any]] = []
    frames: list[str] = []
    cam: list[str] = []
    drawn: set[frozenset[str]] = set()
    acts = Acts(uid, actors, fills, spots, motions)

    def line(step: Step, when: Timed, k: int, *, solid: bool) -> str:
        a, b = spots[step.who[0]], spots[step.to or ""]
        path = route(a, b)
        ident = f"ln-{uid}-{k}"
        tone = next(x.tone for x in actors if x.id == step.who[0])
        lines.append(
            {
                "id": ident,
                "d": path.d,
                "end": path.end,
                "angle": path.angle,
                "tone": tone,
                "solid": solid,
                "shown": solid or frozenset((step.who[0], step.to)) not in drawn,
                "when": when,
                "gone": None,
                "ends": {step.who[0], step.to},
                "loops": max(1, math.ceil((clock.end - when.start - when.dur) / 1.5)),
            }
        )
        drawn.add(frozenset((step.who[0], step.to or "")))
        return ident

    for k, (step, when) in enumerate(zip(params.steps, clock.timed, strict=True)):
        ref = step.who[0] if step.who else ""
        if step.do == "swap":  # what was tied to their old places lets go
            pair = {ref, step.to}
            for old in lines:
                if old["ends"] & pair and old["gone"] is None:
                    old["gone"] = when.start
            for old in bubbles:
                if old["who"] in pair and old["gone"] is None:
                    old["gone"] = when.start
            drawn = {ends for ends in drawn if not ends & pair}
        if acts.play(step, when, k):
            continue
        if step.do == "link":
            line(step, when, k, solid=True)
        elif step.do == "send":
            packets.append(
                {
                    "path": line(step, when, k, solid=False),
                    "art": art_file(step.art or "package"),
                    "tone": next(a.tone for a in actors if a.id == ref),
                    "when": when,
                    "fill": Fill(f"{uid}-p{k}", RESTING_LEVEL),
                }
            )
            hit = max(0.001, min(0.4, when.dur * 0.4))
            motions[step.to or ""].append(
                f"d-hit {seconds(hit)} ease-out {seconds(when.start + when.dur * 0.88)}"
            )
        elif step.do == "fill":
            fills[ref].to(when, step.level or 0.0)
        elif step.do == "mark":
            for old in marks:
                if old["who"] == ref:
                    old["gone"] = when.start
            marks.append({"who": ref, "mark": step.mark, "when": when, "gone": None})
            if step.mark == "fail":
                motions[ref].append(
                    f"d-shake {seconds(max(0.001, when.dur))} linear {seconds(when.start)}"
                )
            elif step.mark == "ok":
                motions[ref].append(
                    f"d-hit {seconds(max(0.001, when.dur))} ease-out {seconds(when.start)}"
                )
        elif step.do == "focus":
            low, high = FOCUS_SECONDS
            stay = min(high, max(low, clock.until_next(k)), clock.end - when.start)
            name = f"cam-{uid}-{k}"
            near = camera(spots[ref], stage, ZOOM)
            frames.append(
                f"@keyframes {name} {{ 0%, 100% {{ transform: none; }} "
                f"20%, 80% {{ transform: {near}; }} }}"
            )
            cam.append(f"{name} {seconds(max(0.001, stay))} ease-in-out {seconds(when.start)}")
            for other in dims:
                if other != ref:
                    dims[other].append(
                        f"d-dim {seconds(max(0.001, stay))} ease-in-out {seconds(when.start)}"
                    )
        elif step.do == "say":
            spot = spots[ref]
            text = step.text or ""
            width = min(ZONE_W, 21 * sans_em(text) + 34)
            left = min(max(0.0, spot.cx - width / 2), ZONE_W - width)
            for old in bubbles:
                if old["who"] == ref:
                    old["gone"] = when.start
            bubbles.append(
                {
                    "who": ref,
                    "text": text,
                    "x": left,
                    "w": width,
                    # Under the title there is less room: it leans on the piece.
                    "y": max(0.0, spot.top - (16 if params.title and spot.row == 0 else 26)),
                    "tail": min(max(16.0, spot.cx - left), width - 16),
                    "when": when,
                    "gone": None,
                }
            )
        elif step.do == "tag":
            text = step.text or ""
            if pills and len(params.rows) == 3:  # room for one: the last one replaces it
                pills[-1]["gone"] = when.start
            pills.append(
                {
                    "gone": None,
                    "text": text,
                    "size": fit_px(text, ZONE_W - 46 - (34 if step.mark else 0), 26, 17),
                    "tone": _MARK_TONE.get(step.mark or "", "accent"),
                    "mark": step.mark,
                    "when": when,
                }
            )

    frames += [f.keyframes() for f in fills.values() if f.changes] + acts.frames
    # One size per row: neighbours with different ones look like a mistake.
    label_sizes = [
        min(
            fit_px(name["text"], ZONE_W / len(row) - 8, 22 if len(row) == 3 else 27, 15)
            for a in row
            for name in acts.labels[a.id]
        )
        for row in params.rows
    ]
    note_sizes = [
        min(
            (
                fit_px(a.note, ZONE_W / len(row) - 8, 17 if len(row) == 3 else 19, 15, mono=True)
                for a in row
                if a.note
            ),
            default=0,
        )
        for row in params.rows
    ]
    cards = []
    for a in actors:
        spot = acts.home[a.id]
        t0, dur = appears[a.id]
        enter, curve = _ENTER[entrances.get(a.id, "pop")]
        cards.append(
            {
                "id": a.id,
                "tone": a.tone,
                "label_size": label_sizes[spot.row],
                "note": a.note,
                "note_size": note_sizes[spot.row],
                "x": spot.cx - spot.width / 2,
                "w": spot.width,
                "top": spot.top,
                "size": spot.size,
                "enter": f"animation: {enter} {seconds(dur)} {curve} {seconds(t0)} both;",
                "place": _join(acts.places[a.id]),
                "dim": _join(dims[a.id]),
                "motion": _join(motions[a.id]),
                "hero": a.id == params.main.id,
                "marks": [m for m in marks if m["who"] == a.id],
            }
            | acts.card(a.id)
        )
    first = timed[0]
    return {
        "uid": uid,
        "title": _title(params.title),
        "title_top": stage.title_top,
        "title_when": Timed(start=start, dur=max(first.dur, 1 / fps)),
        "cards": cards,
        "lines": lines,
        "packets": packets,
        "drops": acts.drops,
        "packet_size": 40 if len(params.rows) == 3 else 48,
        "bubbles": bubbles,
        "pills": pills,
        "single_pill": len(params.rows) == 3,
        "tags_top": stage.tags_top,
        "camera": _join(cam),
        "keyframes": Markup("\n".join(frames)),
        "steps": timed,
    }


# --- chart -------------------------------------------------------------------

PLOT = (34, 40, 306, 262)  # x0, y0, x1, y1 inside the 468x304 card
CARD_H = 304

_SHAPES: dict[str, Callable[[float], float]] = {
    "flat": lambda x: 0.12,
    "log": lambda x: 0.07 + 0.22 * math.log1p(30 * x) / math.log(31),
    "linear": lambda x: 0.05 + 0.52 * x,
    "nlogn": lambda x: 0.05 + 0.66 * x * math.log1p(9 * x) / math.log(10),
    "quadratic": lambda x: 0.05 + 0.90 * x * x,
    "exponential": lambda x: 0.05 + 0.92 * math.expm1(6 * x) / math.expm1(6),
    "drop": lambda x: 0.14 + 0.76 / (1 + math.exp(14 * (x - 0.5))),
    "spike": lambda x: 0.12 + 0.78 / (1 + math.exp(-26 * (x - 0.76))),
}


def _curve(series: Series, top: float) -> list[tuple[float, float]]:
    x0, y0, x1, y1 = PLOT
    if series.points is not None:
        n = len(series.points) - 1
        raw = [(i / n, v / top * 0.94 if top else 0.0) for i, v in enumerate(series.points)]
    else:
        shape = _SHAPES[series.shape or "linear"]
        raw = [(i / 40, shape(i / 40)) for i in range(41)]
    return [(x0 + x * (x1 - x0), y1 - y * (y1 - y0)) for x, y in raw]


def _spread(ys: list[float], gap: float, low: float, high: float) -> list[float]:
    """Move labels apart so that none covers another, keeping their order."""
    order = sorted(range(len(ys)), key=lambda i: ys[i])
    out = list(ys)
    for a, b in zip(order, order[1:], strict=False):
        out[b] = max(out[b], out[a] + gap)
    over = max(0.0, out[order[-1]] - high)
    for i in reversed(order):
        out[i] -= over
        over = max(0.0, over) if i == order[0] else over
    floor = low
    for i in order:
        out[i] = max(out[i], floor)
        floor = out[i] + gap
    return out


def plan_chart(
    beat: Beat,
    start: float,
    duration: float,
    fps: int,
    words: Sequence[Word] | None = None,
) -> dict[str, Any]:
    """Curves that draw themselves, or bars that grow, one per step."""
    params = beat.typed_params
    assert isinstance(params, ChartParams)
    items = params.series or params.bars
    specs = [StepSpec(weight=0.6, max_anim=0.45)]
    specs += [
        StepSpec(weight=1.3, max_anim=1.2 if params.series else 0.9, anchor=i.label) for i in items
    ]
    if params.note:
        specs.append(StepSpec(weight=0.8, max_anim=0.45))
    timed = schedule(specs, start, duration, fps, words)
    note = (
        {"text": params.note, "size": fit_px(params.note, ZONE_W - 48, 25, 17), "when": timed[-1]}
        if params.note
        else None
    )
    base = {
        "title": _title(params.title),
        "frame_when": timed[0],
        "note": note,
        "steps": timed,
        "x": params.x,
        "y": params.y,
    }
    if params.bars:
        top = max(b.value for b in params.bars)
        n = len(params.bars)
        # Label, number and unit share a line of the card; the widest number sets the size.
        num_w = max(_formatted_num_len(b.value, _count_decimals(b.value)) for b in params.bars)
        unit_w = max(len(b.unit) for b in params.bars)
        num_size = max(17, min(25, int(200 / (0.6 * num_w + 0.45 * unit_w))))
        label_room = 398 - num_size * (0.6 * num_w + 0.45 * unit_w)
        label_size = min(fit_px(b.label, label_room, 26 if n < 4 else 22, 15) for b in params.bars)
        return base | {
            "type": "bars",
            "num_size": num_size,
            "bar_h": {2: 40, 3: 34, 4: 26, 5: 20}[n],
            "gap": {2: 40, 3: 26, 4: 18, 5: 13}[n],
            "bars": [
                {
                    "label": b.label,
                    "label_size": label_size,
                    "to": _format_target(b.value, _count_decimals(b.value)),
                    "decimals": _count_decimals(b.value),
                    "unit": b.unit,
                    "pct": round(max(3.0, 100 * b.value / top), 2),
                    "tone": b.tone,
                    "when": when,
                }
                for b, when in zip(params.bars, timed[1 : 1 + n], strict=True)
            ],
        }
    peak = max((max(s.points) for s in params.series if s.points), default=0.0)
    curves = [_curve(s, peak) for s in params.series]
    ends = _spread([c[-1][1] for c in curves], 34, PLOT[1] - 6, PLOT[3] - 6)
    return base | {
        "type": "lines",
        "card_h": CARD_H,
        "plot": PLOT,
        "series": [
            {
                "label": s.label,
                "label_size": fit_px(s.label, 138, 22, 15),
                "tone": s.tone,
                "d": "M" + "L".join(f"{x:.1f} {y:.1f}" for x, y in curve),
                "area": len(params.series) == 1
                and "M"
                + "L".join(f"{x:.1f} {y:.1f}" for x, y in curve)
                + f"L{curve[-1][0]:.1f} {PLOT[3]}L{curve[0][0]:.1f} {PLOT[3]}Z",
                "end": curve[-1],
                "dots": curve if s.points else [],
                "label_y": y,
                "when": when,
            }
            for s, curve, y, when in zip(params.series, curves, ends, timed[1:], strict=False)
        ],
    }


# --- timeline ----------------------------------------------------------------


def _two_lines(text: str, width: float, height: float) -> int:
    """Largest size that fits ``text`` in the box, breaking between words when that helps."""
    words = text.split()
    breaks = [(" ".join(words[:i]), " ".join(words[i:])) for i in range(1, len(words))]
    pairs = [min(fit_px(a, width, 26, 15), fit_px(b, width, 26, 15)) for a, b in breaks]
    double = min(max(pairs, default=0), int(height / 2.4))
    return max(fit_px(text, width, 26, 15), double)


def plan_timeline(
    beat: Beat,
    start: float,
    duration: float,
    fps: int,
    words: Sequence[Word] | None = None,
) -> dict[str, Any]:
    """Dated moments that light up along a line."""
    params = beat.typed_params
    assert isinstance(params, TimelineParams)
    specs = [StepSpec(weight=1.0, max_anim=0.5, anchor=e.when) for e in params.events]
    timed = _opening_schedule(specs, start, duration, fps, words)
    n = len(params.events)
    row_h = min(116, (528 - (62 if params.title else 0)) // n)
    size = min(64, row_h - 34)
    label_size = min(
        _two_lines(e.label, 284 - (size + 12 if e.art else 0), row_h - 24) for e in params.events
    )
    when_size = min(fit_px(e.when, 104, 27, 15, mono=True) for e in params.events)
    return {
        "title": _title(params.title),
        "title_when": timed[0],
        "row_h": row_h,
        "art_size": size,
        "events": [
            {
                "when_text": e.when,
                "when_size": when_size,
                "label": e.label,
                "label_size": label_size,
                "art": art_file(e.art) if e.art else None,
                "fill": Fill("rest", RESTING_LEVEL),
                "tone": e.tone,
                "when": when,
                "line": i < n - 1,
                "line_when": timed[i + 1] if i < n - 1 else None,
            }
            for i, (e, when) in enumerate(zip(params.events, timed, strict=True))
        ],
        "steps": timed,
    }


# --- versus ------------------------------------------------------------------


def _side(
    side: Side,
    uid: str,
    point_size: int,
    enter: Timed,
    detail: Timed | None,
    verdict: Timed | None,
) -> dict[str, Any]:
    tone = _MARK_TONE.get(side.mark or "", "blue")
    fillable = side.art in FILLABLE
    fill = Fill(uid, 0.0 if side.level is not None and fillable else RESTING_LEVEL)
    if side.level is not None and fillable:
        fill.to(detail or enter, side.level)
    return {
        "title": side.title,
        "title_size": fit_px(side.title, 196, 30, 15),
        "art": art_file(side.art),
        "fill": fill,
        "tone": tone,
        "value": side.value,
        "value_size": fit_px(side.value, 196, 44, 24) if side.value else 0,
        "points": [{"text": p, "size": point_size} for p in side.points],
        "meter": round(side.level * 100, 1) if side.level is not None and not fillable else None,
        "mark": side.mark,
        "enter": enter,
        "detail": detail,
        "verdict": verdict,
    }


def plan_versus(
    beat: Beat,
    start: float,
    duration: float,
    fps: int,
    words: Sequence[Word] | None = None,
) -> dict[str, Any]:
    """Two sides, each with its drawing, its details and, at the end, the verdict."""
    params = beat.typed_params
    assert isinstance(params, VersusParams)
    uid = _safe_uid(beat, start)
    sides = (params.left, params.right)
    detailed = [bool(s.points or s.value or s.level is not None) for s in sides]
    specs = [StepSpec(weight=1.0, max_anim=0.5, anchor=s.title) for s in sides]
    specs += [StepSpec(weight=1.1, max_anim=0.7) for has in detailed if has]
    if any(s.mark for s in sides):
        specs.append(StepSpec(weight=0.8, max_anim=0.5))
    timed = _opening_schedule(specs, start, duration, fps, words)
    rest = iter(timed[2:])
    details = [next(rest) if has else None for has in detailed]
    verdict = next(rest, None)
    # One size for both sides: the eye compares them line by line.
    point_size = min((fit_px(p, 196, 21, 15) for s in sides for p in s.points), default=0)
    views = [
        _side(s, f"{uid}-{k}", point_size, timed[k], details[k], verdict if s.mark else None)
        for k, s in enumerate(sides)
    ]
    return {
        "title": _title(params.title),
        "title_when": timed[0],
        "sides": views,
        "vs_when": timed[1],
        "keyframes": Markup("\n".join(v["fill"].keyframes() for v in views)),
        "steps": timed,
    }


KINDS: dict[str, KindSpec] = {
    "scene": KindSpec("kinds/scene.html.j2", plan_scene),
    "chart": KindSpec("kinds/chart.html.j2", plan_chart),
    "timeline": KindSpec("kinds/timeline.html.j2", plan_timeline),
    "versus": KindSpec("kinds/versus.html.j2", plan_versus),
}
