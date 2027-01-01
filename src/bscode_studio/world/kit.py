"""The kit: ready-made things described with the same basic shapes an author may use."""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Iterable
from functools import lru_cache
from importlib import resources
from typing import Any

from bscode_studio.world.schema import ENTER, TABLE, Model, Part, Scenery, Thing, World

Box = tuple[float, float, float, float, float, float]  # x0, y0, z0, x1, y1, z1
_ROOM = 0.12  # things may touch this much before they count as one inside the other


@lru_cache(maxsize=1)
def load_kit() -> dict[str, Model]:
    folder = resources.files("bscode_studio.world").joinpath("models")
    kit: dict[str, Model] = {}
    for f in sorted(folder.iterdir(), key=lambda f: f.name):
        if f.name.endswith(".json"):
            for name, raw in json.loads(f.read_text(encoding="utf-8")).items():
                if name in kit:
                    raise ValueError(f"two models are called {name}")
                kit[name] = Model.model_validate(raw)
    return kit


def kit_names() -> tuple[str, ...]:
    return tuple(load_kit())


def _extent(part: Part) -> tuple[float, float, float]:
    """Width, height and depth of one shape, turned to its axis."""
    s = part.size
    if part.shape in ("box", "ball", "dome", "prism"):
        w, h, d = s[0], s[1], s[2]
    elif part.shape == "cyl":
        wide = max(s[0], s[2] if len(s) > 2 else 0)
        w, h, d = wide, s[1], wide
    elif part.shape == "capsule":
        w, h, d = s[0], max(s[1], s[0]), s[0]
    elif part.shape == "ring":
        w, h, d = s[0] + s[1], s[1], s[0] + s[1]
    elif part.shape == "text":
        return s[0], s[1], 0.02
    elif part.shape == "outline" and part.outline:
        xs, ys = [p[0] for p in part.outline], [p[1] for p in part.outline]
        return max(xs) - min(xs), max(ys) - min(ys), s[0]
    else:
        w = h = d = s[0]
    return {"x": (h, w, d), "y": (w, h, d), "z": (w, d, h)}[part.axis]


def _turned(w: float, h: float, d: float, rot: tuple[float, ...]) -> tuple[float, float, float]:
    """The straight box that holds a box turned around x, then y, then z (as three.js does)."""
    (a, b, c) = (math.radians(r) for r in rot)
    ca, sa, cb, sb, cc, sc = (f(x) for x in (a, b, c) for f in (math.cos, math.sin))
    rows = (
        (cb * cc, -cb * sc, sb),
        (ca * sc + sa * cc * sb, ca * cc - sa * sc * sb, -sa * cb),
        (sa * sc - ca * cc * sb, sa * cc + ca * sc * sb, ca * cb),
    )
    x, y, z = (abs(r[0]) * w + abs(r[1]) * h + abs(r[2]) * d for r in rows)
    return x, y, z


def part_box(part: Part) -> Box:
    x, y, z = part.at
    if part.path:
        r = part.size[0] / 2
        lo = [min(p[i] for p in part.path) - r for i in range(3)]
        hi = [max(p[i] for p in part.path) + r for i in range(3)]
        box = (lo[0] + x, lo[1] + y, lo[2] + z, hi[0] + x, hi[1] + y, hi[2] + z)
    else:
        w, h, d = _extent(part)
        if part.axis != "y":  # turned shapes are placed by their centre
            y -= h / 2
        if any(part.rot):
            cy = y + h / 2
            w, h, d = _turned(w, h, d, part.rot)
            y = cy - h / 2
        if part.around:
            grow = 2 * part.around[1]
            w, d = (w + grow, d + grow) if part.axis == "y" else (w + grow, d)
            if part.axis != "y":
                h += grow
                y -= part.around[1]
            if part.axis == "x":
                w, d = w - grow, d + grow
        box = (x - w / 2, y, z - d / 2, x + w / 2, y + h, z + d / 2)
    last = [(part.n - 1) * s for s in part.step]
    return (
        box[0] + min(0, last[0]), box[1] + min(0, last[1]), box[2] + min(0, last[2]),
        box[3] + max(0, last[0]), box[4] + max(0, last[1]), box[5] + max(0, last[2]),
    )  # fmt: skip


def bounds(parts: Iterable[Part]) -> Box:
    boxes = [part_box(p) for p in parts]
    return (*(min(b[i] for b in boxes) for i in range(3)),
            *(max(b[i] for b in boxes) for i in range(3, 6)))  # type: ignore[return-value]  # fmt: skip


def parts_of(thing: Thing) -> list[Part]:
    return thing.parts if thing.parts is not None else load_kit()[thing.model or ""].parts


def footprint(thing: Thing) -> tuple[float, float, float, float]:
    """x0, z0, x1, z1 on the table."""
    x0, _, z0, x1, _, z1 = bounds(parts_of(thing))
    corners = [(x, z) for x in (x0, x1) for z in (z0, z1)]
    a = math.radians(thing.turn)
    turned = [
        (x * math.cos(a) + z * math.sin(a), z * math.cos(a) - x * math.sin(a)) for x, z in corners
    ]
    xs = [thing.at[0] + p[0] * thing.scale for p in turned]
    zs = [thing.at[1] + p[1] * thing.scale for p in turned]
    return min(xs), min(zs), max(xs), max(zs)


def _overlap(a: Thing, b: Thing) -> bool:
    p, q = footprint(a), footprint(b)
    return min(p[2], q[2]) - max(p[0], q[0]) > _ROOM and min(p[3], q[3]) - max(p[1], q[1]) > _ROOM


def check_world(world: World, beat_ids: Iterable[str]) -> list[str]:
    """What the author must correct before the world can be drawn."""
    kit, problems = load_kit(), []
    for t in world.things:
        if t.model is not None and t.model not in kit:
            problems.append(f"model {t.model!r} does not exist; use the kit or give parts")
    return problems or check_scenery(world, beat_ids, _overlap)


Overlap = Callable[[Any, Any], bool]


def check_scenery(
    world: Scenery, beat_ids: Iterable[str], overlap: Overlap, enter: tuple[str, ...] = ENTER
) -> list[str]:
    """The same for any scenery: one shot per scene, nothing hidden, nothing over another."""
    beats = list(beat_ids)
    seen = [s.beat_id for s in world.shots]
    problems = [f"beat {b} needs exactly one shot" for b in beats if seen.count(b) != 1]
    problems += [f"shot {b}: there is no such beat" for b in seen if b not in beats]
    solo = [t for t in world.things if t.count == 1 and t.on is None]
    movers = {w for s in world.shots for a in s.actions if a.do in ("go", "stack") for w in a.who}
    for i, a in enumerate(solo):
        for b in solo[i + 1 :]:
            if overlap(a, b) and not {a.id, b.id} & movers:
                problems.append(f"{a.id} and {b.id} are one inside the other: move them apart")
    by_id = {t.id: t for t in world.things}
    out = {t.id for t in world.things if t.hidden}
    for s in world.shots:
        for act in s.actions:
            if act.do in enter:
                out -= set(act.who)
            for who in act.who:
                roles = {p.role for p in parts_of(by_id[who])}
                if act.do == "open" and "lid" not in roles:
                    problems.append(f"shot {s.beat_id}: {who} has no lid to open")
                if act.do == "fill" and "level" not in roles:
                    problems.append(f"shot {s.beat_id}: {who} has no level to fill")
                if who in out and act.do != "leave":
                    problems.append(f"shot {s.beat_id}: {who} is hidden; bring it in first")
        problems += [f"shot {s.beat_id} looks at {x}, which is hidden" for x in s.look if x in out]
    return list(dict.fromkeys(problems))[:10]


def tidy(world: World) -> World:
    return spread_out(world, _overlap, TABLE)


def spread_out[S: Scenery](world: S, overlap: Overlap, edge: float) -> S:
    """Move apart what is still one inside the other: a small push beats losing the world."""
    done: list[Any] = []
    for t in world.things:
        if t.count == 1 and t.on is None:
            for _ in range(24):
                hit = next((d for d in done if overlap(d, t)), None)
                if hit is None:
                    break
                step = 0.5 if t.at[0] >= hit.at[0] else -0.5
                t = t.model_copy(update={"at": (max(-edge, min(edge, t.at[0] + step)), t.at[1])})
            done.append(t)
    moved = {t.id: t for t in done}
    return world.model_copy(update={"things": [moved.get(t.id, t) for t in world.things]})
