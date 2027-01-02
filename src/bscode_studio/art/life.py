"""Prompts, JSON schemas, parsing, and serialization for moving drawing strokes."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from bscode_studio.art.framing import Area
from bscode_studio.art.motion import Life, Move, Point, Stroke
from bscode_studio.authoring.base import load_template, render_prompt

MAX_STROKES = 8
STRENGTHS = {"soft": 0.6, "normal": 1.0, "strong": 1.5}

_MOVES: tuple[Move, ...] = ("sway", "pulse", "twinkle", "fall", "rise", "turn")
_MOVE_BY_NAME: dict[str, Move] = {move: move for move in _MOVES}
_VERDICTS = ("good", "softer", "remove")
_VERDICT_SET = frozenset(_VERDICTS)

_MIN_OUTLINE = 3
_MAX_OUTLINE = 20
_MIN_AREA = 0.0002
_MAX_AREA = 0.6
_MAX_NAME = 40
_SOFTER_GAIN = 0.5

_LIFE_KEYS = frozenset({"strokes", "still"})
_STROKE_KEYS = frozenset({"name", "move", "outline", "anchor", "toward", "gain", "on"})


def _point_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["x", "y"],
        "properties": {
            "x": {"type": "number", "minimum": 0, "maximum": 100},
            "y": {"type": "number", "minimum": 0, "maximum": 100},
        },
    }


def _outline_schema() -> dict[str, Any]:
    return {
        "type": "array",
        "minItems": _MIN_OUTLINE,
        "maxItems": _MAX_OUTLINE,
        "items": _point_schema(),
    }


def _error_block(error: str | None) -> str:
    if error and error.strip():
        return f"\nYour previous answer was refused: {error.strip()}"
    return ""


def _finite_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    out = float(value)
    return out if math.isfinite(out) else None


def _raw_point(raw: Any) -> Point | None:
    if not isinstance(raw, Mapping):
        return None
    x = _finite_float(raw.get("x"))
    y = _finite_float(raw.get("y"))
    if x is None or y is None:
        return None
    return (x, y)


def _clamp_share(pct: float) -> float:
    return min(100.0, max(0.0, pct)) / 100.0


def _to_photo(point: Point, seen: Area) -> Point:
    x = _clamp_share(point[0])
    y = _clamp_share(point[1])
    return (
        seen.left + x * (seen.right - seen.left),
        seen.top + y * (seen.bottom - seen.top),
    )


def _polygon_area(points: Sequence[Point]) -> float:
    """Return the unsigned polygon area using the shoelace formula."""
    total = 0.0
    count = len(points)
    for i in range(count):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % count]
        total += x1 * y2 - x2 * y1
    return abs(total) * 0.5


def _parse_outline(raw: Any, seen: Area) -> tuple[Point, ...] | None:
    if not isinstance(raw, list) or len(raw) < _MIN_OUTLINE:
        return None
    raw_points: list[Point] = []
    for item in raw:
        point = _raw_point(item)
        if point is None:
            return None
        raw_points.append(point)
    if not any(0.0 <= x <= 100.0 and 0.0 <= y <= 100.0 for x, y in raw_points):
        return None
    clamped = [(_clamp_share(x), _clamp_share(y)) for x, y in raw_points]
    area = _polygon_area(clamped)
    if area < _MIN_AREA or area > _MAX_AREA:
        return None
    width = seen.right - seen.left
    height = seen.bottom - seen.top
    return tuple((seen.left + x * width, seen.top + y * height) for x, y in clamped)


def _clean_name(raw: Any) -> str:
    if not isinstance(raw, str):
        return ""
    return " ".join(raw.split())[:_MAX_NAME].strip()


def _parse_stroke(raw: Mapping[str, Any], seen: Area) -> Stroke | None:
    name = _clean_name(raw.get("name"))
    if not name:
        return None
    raw_move = raw.get("move")
    move = _MOVE_BY_NAME.get(raw_move) if isinstance(raw_move, str) else None
    if move is None:
        return None
    outline = _parse_outline(raw.get("outline"), seen)
    anchor_raw = _raw_point(raw.get("anchor"))
    toward_raw = _raw_point(raw.get("toward"))
    if outline is None or anchor_raw is None or toward_raw is None:
        return None
    return Stroke(
        name=name,
        move=move,
        outline=outline,
        anchor=_to_photo(anchor_raw, seen),
        toward=_to_photo(toward_raw, seen),
    )


def life_schema() -> dict[str, Any]:
    """Return a strict JSON Schema for marking moving pieces and still outlines."""
    piece_item: dict[str, Any] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["name", "move", "outline", "anchor", "toward", "why"],
        "properties": {
            "name": {"type": "string"},
            "move": {"type": "string", "enum": list(_MOVES)},
            "outline": _outline_schema(),
            "anchor": _point_schema(),
            "toward": _point_schema(),
            "why": {"type": "string"},
        },
    }
    still_item: dict[str, Any] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["name", "outline"],
        "properties": {
            "name": {"type": "string"},
            "outline": _outline_schema(),
        },
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["idea", "pieces", "still"],
        "properties": {
            "idea": {"type": "string"},
            "pieces": {"type": "array", "maxItems": MAX_STROKES, "items": piece_item},
            "still": {"type": "array", "items": still_item},
        },
    }


def life_prompt(error: str | None) -> str:
    """Render the stroke-marking prompt from ``art_life.md``."""
    return render_prompt(load_template("art_life.md"), extras=_error_block(error)).strip()


def parse_life(raw: Any, seen: Area) -> Life:
    """Validate Claude's stroke marks and convert them from ``seen`` percents to photo shares."""
    if not isinstance(raw, Mapping):
        raise ValueError("la respuesta no es un objeto")
    raw_pieces = raw.get("pieces")
    if not isinstance(raw_pieces, list) or any(not isinstance(p, Mapping) for p in raw_pieces):
        raise ValueError("falta la lista de piezas")

    strokes: list[Stroke] = []
    for item in raw_pieces:
        stroke = _parse_stroke(item, seen)
        if stroke is not None:
            strokes.append(stroke)
            if len(strokes) >= MAX_STROKES:
                break

    if raw_pieces and not strokes:
        raise ValueError("ninguna pieza marcada es válida")

    still: list[tuple[Point, ...]] = []
    raw_still = raw.get("still")
    if isinstance(raw_still, list):
        for item in raw_still:
            if not isinstance(item, Mapping):
                continue
            outline = _parse_outline(item.get("outline"), seen)
            if outline is not None:
                still.append(outline)

    return Life(tuple(strokes), tuple(still))


def check_schema(moving: Sequence[int]) -> dict[str, Any]:
    """Return a strict JSON Schema for reviewing the ``moving`` strokes."""
    piece_item: dict[str, Any] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["number", "verdict", "seen"],
        "properties": {
            "number": {"type": "integer", "enum": [int(idx) + 1 for idx in moving]},
            "verdict": {"type": "string", "enum": list(_VERDICTS)},
            "seen": {"type": "string"},
        },
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["pieces"],
        "properties": {
            "pieces": {"type": "array", "items": piece_item},
        },
    }


def check_prompt(life: Life, moving: Sequence[int], error: str | None) -> str:
    """Render the second-look review prompt from ``art_life_check.md``."""
    lines = [
        f"{idx + 1}. {life.strokes[idx].name} ({life.strokes[idx].move})"
        for idx in moving
        if 0 <= idx < len(life.strokes)
    ]
    return render_prompt(
        load_template("art_life_check.md"),
        pieces="\n".join(lines),
        extras=_error_block(error),
    ).strip()


def parse_check(raw: Any, life: Life, moving: Sequence[int]) -> Life:
    """Apply Claude's second-look verdicts to the ``moving`` strokes of ``life``."""
    if not isinstance(raw, Mapping):
        raise ValueError("la respuesta no es un objeto")
    raw_pieces = raw.get("pieces")
    if not isinstance(raw_pieces, list):
        raise ValueError("falta la lista de piezas")

    moving_set = set(moving)
    verdicts: dict[int, str] = {}
    for item in raw_pieces:
        if not isinstance(item, Mapping):
            raise ValueError("cada pieza debe ser un objeto")
        number = item.get("number")
        if isinstance(number, bool) or not isinstance(number, int):
            raise ValueError("número de pieza inválido")
        verdict = item.get("verdict")
        if not isinstance(verdict, str) or verdict not in _VERDICT_SET:
            raise ValueError("veredicto inválido")
        idx = number - 1
        if idx in moving_set:
            verdicts[idx] = verdict

    kept: list[Stroke] = []
    for idx, stroke in enumerate(life.strokes):
        if idx not in moving_set:
            continue
        verdict = verdicts.get(idx, "good")
        if verdict == "remove":
            continue
        if verdict == "softer":
            kept.append(replace(stroke, gain=stroke.gain * _SOFTER_GAIN))
        else:
            kept.append(stroke)

    return Life(tuple(kept), life.still)


def _point_list(point: Point) -> list[float]:
    return [float(point[0]), float(point[1])]


def _read_point(raw: Any) -> Point | None:
    if not isinstance(raw, list) or len(raw) != 2:
        return None
    x = _finite_float(raw[0])
    y = _finite_float(raw[1])
    if x is None or y is None or not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
        return None
    return (x, y)


def _read_outline(raw: Any) -> tuple[Point, ...] | None:
    if not isinstance(raw, list) or len(raw) < _MIN_OUTLINE:
        return None
    points: list[Point] = []
    for item in raw:
        point = _read_point(item)
        if point is None:
            return None
        points.append(point)
    return tuple(points)


def to_dict(life: Life) -> dict[str, Any]:
    """Serialize ``life`` as plain JSON-friendly data."""
    return {
        "strokes": [
            {
                "name": stroke.name,
                "move": stroke.move,
                "outline": [_point_list(p) for p in stroke.outline],
                "anchor": _point_list(stroke.anchor),
                "toward": _point_list(stroke.toward),
                "gain": float(stroke.gain),
                "on": bool(stroke.on),
            }
            for stroke in life.strokes
        ],
        "still": [[_point_list(p) for p in outline] for outline in life.still],
    }


def from_dict(raw: Any) -> Life | None:
    """Parse plain JSON data produced by :func:`to_dict`, or return ``None`` if invalid."""
    if not isinstance(raw, Mapping) or set(raw.keys()) != _LIFE_KEYS:
        return None
    raw_strokes = raw["strokes"]
    raw_still = raw["still"]
    if not isinstance(raw_strokes, list) or not isinstance(raw_still, list):
        return None

    strokes: list[Stroke] = []
    for item in raw_strokes:
        if not isinstance(item, Mapping) or set(item.keys()) != _STROKE_KEYS:
            return None
        name = item["name"]
        raw_move = item["move"]
        move = _MOVE_BY_NAME.get(raw_move) if isinstance(raw_move, str) else None
        outline = _read_outline(item["outline"])
        anchor = _read_point(item["anchor"])
        toward = _read_point(item["toward"])
        gain = _finite_float(item["gain"])
        on = item["on"]
        if (
            not isinstance(name, str)
            or move is None
            or outline is None
            or anchor is None
            or toward is None
            or gain is None
            or gain < 0.0
            or not isinstance(on, bool)
        ):
            return None
        strokes.append(Stroke(name, move, outline, anchor, toward, gain, on))

    still: list[tuple[Point, ...]] = []
    for raw_outline in raw_still:
        outline = _read_outline(raw_outline)
        if outline is None:
            return None
        still.append(outline)

    return Life(tuple(strokes), tuple(still))
