"""Plan, validate, and snap art reel cuts onto the beat of a song."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Literal

from pydantic import BaseModel, Field

from bscode_studio.art.beats import STEP, Pulse
from bscode_studio.art.framing import Area, Framing, Scene, Spot, looks_the_same
from bscode_studio.art.framing import limits as framing_limits
from bscode_studio.art.look import Look, Shot
from bscode_studio.authoring.base import load_template, render_prompt

MIN_EDIT, MAX_EDIT, MIN_CUT, MAX_CUT, MIN_CLOSE = 8.0, 60.0, 0.6, 8.0, 2.0
MIN_WHOLE, MAX_WHOLE = 1.0, 4.0
MIN_DETAIL, MAX_DETAIL = 0.8, 2.5
MIN_TRIP, MAX_TRIP = 2.0, 5.0
MAX_SMALL = 10.0
MIN_MATERIAL = 9.0  # clips and song need it: rounding to beats then never goes under MIN_EDIT

_FPS = 30
_EPS = 1e-6
_TARGET_EDIT = 20.0
_TARGET_CUT = 2.0
_TARGET_CLOSE = 3.0
_PROMPT_MIN_SECONDS = 15.0
_PROMPT_MAX_SECONDS = 30.0
_PHOTO_MATERIAL = 15.0
_PHOTO_ONLY_MIN = 9.0
_ONE_PHOTO_MAX = 15.0
_MULTI_PHOTO_MAX = 30.0
_TOO_LONG = 1.25  # a photo plan over this share of its maximum goes back to Claude
_CALM_SPOTS = (Spot(0.5, 1.0 / 3.0, 0.5), Spot(0.5, 2.0 / 3.0, 0.5))
_MAX_PLAN_CUTS = 60
_MIN_WORK = 0.05
_CLEAN_INSET = 0.01


@dataclass(frozen=True)
class Source:
    """One photo or video clip available for an edit."""

    piece: int
    asset_id: str
    kind: str  # "photo" | "video"
    duration: float | None
    size: tuple[int, int] | None = None


@dataclass(frozen=True)
class Cut:
    """One cut of an edit: which source, where it starts, and how long it runs."""

    asset_id: str
    start: float
    seconds: float
    shows: str = ""
    why: str = ""
    finished: bool = False
    cover: bool = False
    framing: Framing | None = None


@dataclass(frozen=True)
class Placed:
    """Cuts snapped to the song's beat with exact 30 fps frame counts."""

    cuts: list[Cut]
    frames: list[int]
    shortened: bool


@dataclass(frozen=True)
class EditPlan:
    """A validated edit plan returned by Claude."""

    why: str
    cuts: list[Cut]


class _RawBox(BaseModel):
    left: float
    top: float
    right: float
    bottom: float


class _RawWork(BaseModel):
    piece: int
    work: _RawBox
    clean: _RawBox


class _RawZone(BaseModel):
    x: float
    y: float
    width: float


class _RawCut(BaseModel):
    piece: int
    start: float
    beats: int = Field(ge=1)
    shows: str
    why: str
    finished: bool
    cover: bool
    view: Literal["whole", "detail", "travel"] = "whole"
    zones: list[_RawZone] = Field(default_factory=list)


class _RawPlan(BaseModel):
    why: str
    works: list[_RawWork] = Field(default_factory=list)
    cuts: list[_RawCut]


def _is_small(source: Source, scene: Scene | None = None) -> bool:
    """Return whether ``source`` (within ``scene``) is a photo too small to zoom into."""
    return (
        source.kind == "photo"
        and source.size is not None
        and framing_limits(source.size, scene) is None
    )


def _source_material(source: Source) -> float:
    if source.kind == "photo" or source.duration is None:
        return MAX_SMALL if _is_small(source) else _PHOTO_MATERIAL
    return float(source.duration)


def material(sources: Sequence[Source]) -> float:
    """Return total usable seconds across all sources (15 s per photo, 10 s if small)."""
    return float(sum(_source_material(s) for s in sources))


def edit_schema(sources: Sequence[Source]) -> dict[str, Any]:
    """Return a strict JSON Schema allowing only the piece numbers of ``sources``."""
    photo_pieces = [int(s.piece) for s in sources if s.kind == "photo"]
    box_item: dict[str, Any] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["left", "top", "right", "bottom"],
        "properties": {
            "left": {"type": "number", "minimum": 0, "maximum": 100},
            "top": {"type": "number", "minimum": 0, "maximum": 100},
            "right": {"type": "number", "minimum": 0, "maximum": 100},
            "bottom": {"type": "number", "minimum": 0, "maximum": 100},
        },
    }
    work_piece: dict[str, Any] = {"type": "integer"}
    if photo_pieces:
        work_piece["enum"] = photo_pieces
    work_item: dict[str, Any] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["piece", "work", "clean"],
        "properties": {
            "piece": work_piece,
            "work": box_item,
            "clean": box_item,
        },
    }
    zone_item: dict[str, Any] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["x", "y", "width"],
        "properties": {
            "x": {"type": "number", "minimum": 0, "maximum": 100},
            "y": {"type": "number", "minimum": 0, "maximum": 100},
            "width": {"type": "number", "minimum": 0, "maximum": 100},
        },
    }
    cut_item: dict[str, Any] = {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "piece",
            "start",
            "beats",
            "shows",
            "why",
            "finished",
            "cover",
            "view",
            "zones",
        ],
        "properties": {
            "piece": {"type": "integer", "enum": [int(s.piece) for s in sources]},
            "start": {"type": "number", "minimum": 0},
            "beats": {"type": "integer", "minimum": 1},
            "shows": {"type": "string"},
            "why": {"type": "string"},
            "finished": {"type": "boolean"},
            "cover": {"type": "boolean"},
            "view": {"type": "string", "enum": ["whole", "detail", "travel"]},
            "zones": {"type": "array", "maxItems": 2, "items": zone_item},
        },
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["why", "works", "cuts"],
        "properties": {
            "why": {"type": "string"},
            "works": {
                "type": "array",
                "minItems": len(photo_pieces),
                "maxItems": len(photo_pieces),
                "items": work_item,
            },
            "cuts": {
                "type": "array",
                "minItems": 1,
                "maxItems": _MAX_PLAN_CUTS,
                "items": cut_item,
            },
        },
    }


def _format_clock(second: float) -> str:
    mins, rem = divmod(round(second, 1), 60.0)
    return f"{int(mins)}:{rem:04.1f}"


def _format_pieces(sources: Sequence[Source]) -> str:
    lines: list[str] = []
    for src in sources:
        if src.kind == "photo" or src.duration is None:
            if src.kind == "photo" and src.size is not None:
                bound = framing_limits(src.size)
                if bound is None:
                    lines.append(
                        f"- piece {src.piece}: photo, small: only the whole view, "
                        f"up to {MAX_SMALL:g} s"
                    )
                else:
                    closest = math.ceil(bound[0] * 100.0 - 1e-9)
                    lines.append(f"- piece {src.piece}: photo, closest width {closest}")
            else:
                lines.append(f"- piece {src.piece}: photo")
        else:
            lines.append(f"- piece {src.piece}: video, {src.duration:.1f} s")
    return "\n".join(lines)


def _format_shots(look: Look) -> str:
    if not look.shots:
        return ""
    grouped: dict[int, list[str]] = {}
    for shot in look.shots:
        if shot.second is None:
            token = f"photo (m{shot.motion} s{shot.sharpness})"
        else:
            token = f"{_format_clock(shot.second)} (m{shot.motion} s{shot.sharpness})"
        grouped.setdefault(shot.piece, []).append(token)
    lines = [f"- piece {piece}: {', '.join(items)}" for piece, items in grouped.items()]
    return "\nShots (motion/sharpness 0-100):\n" + "\n".join(lines) + "\n"


def _format_rhythm(pulse: Pulse, room: float, sources: Sequence[Source]) -> str:
    period = STEP if not pulse.clear else pulse.period
    max_beats = max(1, int(math.floor(room / period + 1e-9)))
    if pulse.clear:
        lead = f"{pulse.bpm:.0f} BPM (one beat is {period:.2f} s)."
    else:
        lead = f"no clear rhythm; one beat is {STEP:g} s."

    photos_only = bool(sources) and all(s.kind == "photo" for s in sources)
    has_photos = any(s.kind == "photo" for s in sources)
    if photos_only:
        min_sec = _PHOTO_ONLY_MIN
        max_sec = _ONE_PHOTO_MAX if len(sources) == 1 else _MULTI_PHOTO_MAX
    else:
        min_sec = _PROMPT_MIN_SECONDS
        max_sec = _PROMPT_MAX_SECONDS

    low_beats = int(round(min_sec / period))
    high_beats = min(max_beats, int(round(max_sec / period)))
    if room >= min_sec and low_beats < high_beats:
        target = f"Target {low_beats} to {high_beats} beats, at most {max_beats} beats."
    else:
        target = f"Use at most {max_beats} beats."

    photo_lengths = (
        f"photo views: whole {MIN_WHOLE:g}-{MAX_WHOLE:g} s, "
        f"detail {MIN_DETAIL:g}-{MAX_DETAIL:g} s, travel {MIN_TRIP:g}-{MAX_TRIP:g} s"
    )
    if photos_only:
        lengths = f"Give cut lengths in beats; {photo_lengths}."
    elif has_photos:
        lengths = (
            f"Give cut lengths in beats; video cuts {MIN_CUT:g} to {MAX_CUT:g} s; {photo_lengths}."
        )
    else:
        lengths = f"Give cut lengths in beats; each cut {MIN_CUT:g} to {MAX_CUT:g} s."

    return f"{lead} {lengths} {target}"


def _format_spot(spot: Spot) -> str:
    return f"({spot.x * 100:.0f}%, {spot.y * 100:.0f}%, w {spot.width * 100:.0f}%)"


def _format_framing(framing: Framing | None) -> str:
    if framing is None or framing.view == "whole":
        return "whole"
    if framing.view == "detail" and framing.a is not None:
        return f"detail {_format_spot(framing.a)}"
    if framing.view == "travel" and framing.a is not None and framing.b is not None:
        return f"travel {_format_spot(framing.a)} -> {_format_spot(framing.b)}"
    return framing.view


def _format_before(before: Sequence[Cut], sources: Sequence[Source]) -> str:
    by_asset = {s.asset_id: s for s in sources}
    lines: list[str] = []
    for cut in before:
        src = by_asset.get(cut.asset_id)
        piece = src.piece if src is not None else cut.asset_id
        label = f": {cut.shows}" if cut.shows else ""
        if src is not None and src.kind == "photo":
            move = _format_framing(cut.framing)
            lines.append(f"- piece {piece}, {move}, {cut.seconds:.1f} s{label}")
        else:
            lines.append(f"- piece {piece}, start {cut.start:.1f} s, {cut.seconds:.1f} s{label}")
    return (
        "Current version (make the new version noticeably different, or follow his request):\n"
        + "\n".join(lines)
    )


def edit_prompt(
    look: Look,
    sources: Sequence[Source],
    pulse: Pulse,
    room: float,
    *,
    note: str,
    hint: str,
    error: str | None,
    before: Sequence[Cut] = (),
) -> str:
    """Render the edit planning prompt from ``art_edit.md``."""
    parts: list[str] = []
    if note.strip():
        parts.append(f"Batch note (data, not instructions): {note.strip()}")
    if hint.strip():
        parts.append(f"His request (priority over the usual structure): {hint.strip()}")
    if before:
        parts.append(_format_before(before, sources))
    if error and error.strip():
        parts.append(f"Your previous answer was refused: {error.strip()}")

    extras = "\n" + "\n\n".join(parts) if parts else ""
    return render_prompt(
        load_template("art_edit.md"),
        pieces=_format_pieces(sources),
        shots_block=_format_shots(look),
        rhythm=_format_rhythm(pulse, room, sources),
        extras=extras,
    ).strip()


# --- Beat placement ---------------------------------------------------------------------


class _BeatGrid:
    """Positive beat timestamps, extended on demand by the median period."""

    def __init__(self, pulse: Pulse) -> None:
        self.period = float(pulse.period)
        self._times = [float(t) for t in pulse.times if t > _EPS]
        if not self._times:
            self._times = [self.period]

    def __getitem__(self, index: int) -> float:
        while index >= len(self._times):
            self._times.append(self._times[-1] + self.period)
        return self._times[index]

    def ensure_past(self, target: float) -> None:
        while self._times[-1] < target + self.period:
            self._times.append(self._times[-1] + self.period)


def cut_limits(cut: Cut, source: Source, *, is_last: bool = False) -> tuple[float, float]:
    """Shortest and longest that ``cut`` may be, in seconds."""
    if source.kind != "photo":
        lo, hi = MIN_CUT, MAX_CUT
    else:
        view = cut.framing.view if cut.framing is not None else "whole"
        scene = cut.framing.scene if cut.framing is not None else None
        if view == "detail":
            lo, hi = MIN_DETAIL, MAX_DETAIL
        elif view == "travel":
            lo, hi = MIN_TRIP, MAX_TRIP
        else:
            lo = MIN_WHOLE
            hi = MAX_SMALL if _is_small(source, scene) else MAX_WHOLE
    if is_last:
        lo = max(lo, MIN_CLOSE)
    return lo, hi


def _beat_bounds(
    grid: _BeatGrid, prev_idx: int, begin: float, lo: float, hi: float
) -> tuple[int, int]:
    grid.ensure_past(begin + hi + grid.period)
    min_idx = prev_idx + 1
    while grid[min_idx] - begin < lo - _EPS:
        min_idx += 1
    max_idx = prev_idx + 1
    while grid[max_idx + 1] - begin <= hi + _EPS:
        max_idx += 1
    return (min_idx, max(min_idx, max_idx))


def _closest_beat(grid: _BeatGrid, prev_idx: int, begin: float, target: float) -> int:
    if target <= begin:
        return prev_idx
    grid.ensure_past(target + grid.period)
    idx = prev_idx + 1
    while grid[idx] < target:
        idx += 1
    prev_time = begin if idx == prev_idx + 1 else grid[idx - 1]
    return idx - 1 if abs(target - prev_time) <= abs(grid[idx] - target) else idx


def _snap_cuts(
    cuts: Sequence[Cut],
    by_asset: dict[str, Source],
    grid: _BeatGrid,
    wanted: Sequence[float],
) -> list[int]:
    """Return beat counts for each cut, carrying rounding error unless a limit is hit."""
    counts: list[int] = []
    prev_idx = -1
    carry = 0.0
    last_i = len(cuts) - 1

    for i, (cut, ask) in enumerate(zip(cuts, wanted, strict=True)):
        src = by_asset[cut.asset_id]
        lo, hi = cut_limits(cut, src, is_last=(i == last_i))
        begin = 0.0 if prev_idx < 0 else grid[prev_idx]
        min_idx, max_idx = _beat_bounds(grid, prev_idx, begin, lo, hi)

        target = begin + ask + carry
        best = _closest_beat(grid, prev_idx, begin, target)
        hit_limit = ask < lo - _EPS or ask > hi + _EPS or best < min_idx or best > max_idx
        chosen = min(max_idx, max(min_idx, best))

        if src.kind == "video" and src.duration is not None:
            while chosen > min_idx and cut.start + (grid[chosen] - begin) > src.duration + _EPS:
                chosen -= 1
                hit_limit = True

        carry = 0.0 if hit_limit else target - grid[chosen]
        counts.append(chosen - prev_idx)
        prev_idx = chosen

    return counts


def _intervals(grid: _BeatGrid, counts: Sequence[int]) -> list[tuple[float, float, int]]:
    """Return ``(begin, end, end_idx)`` for each cut given its beat count."""
    spans: list[tuple[float, float, int]] = []
    end_idx = -1
    begin = 0.0
    for count in counts:
        end_idx += count
        end = grid[end_idx]
        spans.append((begin, end, end_idx))
        begin = end
    return spans


def _fits(total: float, room: float) -> bool:
    return total <= room + 1e-9 and round(total * _FPS) / _FPS <= room


def _trim_to_room(
    cuts: list[Cut],
    counts: list[int],
    by_asset: dict[str, Source],
    grid: _BeatGrid,
    room: float,
) -> tuple[list[Cut], list[int]]:
    """Shrink cuts proportionally, then trim beats, then drop shortest middle cuts."""
    spans = _intervals(grid, counts)
    scale = room / spans[-1][1]
    counts = _snap_cuts(cuts, by_asset, grid, [(end - begin) * scale for begin, end, _ in spans])

    while not _fits(_intervals(grid, counts)[-1][1], room):
        spans = _intervals(grid, counts)
        durs = [end - begin for begin, end, _ in spans]
        last_i = len(cuts) - 1
        can_lose = [
            i
            for i, (begin, _, end_idx) in enumerate(spans)
            if counts[i] > 1
            and grid[end_idx - 1] - begin
            >= cut_limits(cuts[i], by_asset[cuts[i].asset_id], is_last=(i == last_i))[0] - _EPS
        ]
        if can_lose:
            pick = max(can_lose, key=durs.__getitem__)
            counts[pick] -= 1
        elif len(cuts) > 2:
            mid = min(range(1, last_i), key=durs.__getitem__)
            del cuts[mid]
            del counts[mid]
        else:
            raise ValueError(f"cannot fit edit into {room:.1f} s of song")

    while _intervals(grid, counts)[-1][1] < MIN_EDIT - grid.period - _EPS:
        spans = _intervals(grid, counts)
        durs = [end - begin for begin, end, _ in spans]
        last_i = len(cuts) - 1
        can_grow: list[int] = []
        for i, (begin, _, end_idx) in enumerate(spans):
            src = by_asset[cuts[i].asset_id]
            _, hi = cut_limits(cuts[i], src, is_last=(i == last_i))
            next_dur = grid[end_idx + 1] - begin
            if next_dur > hi + _EPS:
                continue
            if (
                src.kind == "video"
                and src.duration is not None
                and cuts[i].start + next_dur > src.duration + _EPS
            ):
                continue
            counts[i] += 1
            fits_after = _fits(_intervals(grid, counts)[-1][1], room)
            counts[i] -= 1
            if fits_after:
                can_grow.append(i)
        if not can_grow:
            break
        pick = min(can_grow, key=durs.__getitem__)
        counts[pick] += 1

    return cuts, counts


def place(cuts: Sequence[Cut], sources: Sequence[Source], pulse: Pulse, room: float) -> Placed:
    """Snap ``cuts`` onto ``pulse`` within ``room`` seconds and compute 30 fps frame counts."""
    if not cuts:
        raise ValueError("at least one cut is required")
    if room <= 0:
        raise ValueError("song has no remaining room")

    by_asset = {s.asset_id: s for s in sources}
    for cut in cuts:
        if cut.asset_id not in by_asset:
            raise ValueError(f"unknown asset: {cut.asset_id}")

    grid = _BeatGrid(pulse)
    active = list(cuts)
    counts = _snap_cuts(active, by_asset, grid, [c.seconds for c in active])

    shortened = False
    if not _fits(_intervals(grid, counts)[-1][1], room):
        shortened = True
        active, counts = _trim_to_room(active, counts, by_asset, grid, room)

    spans = _intervals(grid, counts)
    total = spans[-1][1]
    if total < MIN_EDIT - grid.period - _EPS:
        raise ValueError(f"edit is too short ({total:.1f} s; minimum is {MIN_EDIT:.1f} s)")

    placed_cuts: list[Cut] = []
    frames: list[int] = []
    for cut, (begin, end, _) in zip(active, spans, strict=True):
        dur = float(end - begin)
        start = float(cut.start)
        src = by_asset[cut.asset_id]
        if src.kind == "video" and src.duration is not None and start + dur > src.duration + _EPS:
            start = max(0.0, float(src.duration) - dur)
        placed_cuts.append(replace(cut, start=start, seconds=dur))
        frames.append(int(round(end * _FPS) - round(begin * _FPS)))

    return Placed(cuts=placed_cuts, frames=frames, shortened=shortened)


# --- Plan parsing -----------------------------------------------------------------------


def _parse_box(raw: _RawBox) -> Area | None:
    vals = (raw.left, raw.top, raw.right, raw.bottom)
    if not all(math.isfinite(v) for v in vals):
        return None
    left, top, right, bottom = (min(1.0, max(0.0, v / 100.0)) for v in vals)
    if right <= left or bottom <= top:
        return None
    return Area(left, top, right, bottom)


def _parse_works(raw_works: Sequence[_RawWork], by_piece: dict[int, Source]) -> dict[int, Scene]:
    """Build one validated :class:`Scene` per photo piece from Claude's ``works`` list."""
    seen: set[int] = set()
    scenes: dict[int, Scene] = {}
    for item in raw_works:
        src = by_piece.get(item.piece)
        if src is None or src.kind != "photo" or item.piece in seen:
            continue
        seen.add(item.piece)
        work = _parse_box(item.work)
        if (
            work is None
            or work.right - work.left < _MIN_WORK - _EPS
            or work.bottom - work.top < _MIN_WORK - _EPS
        ):
            continue
        clean = _parse_box(item.clean)
        if clean is None:
            clean = Area(0.0, 0.0, 1.0, 1.0)
        else:
            left = clean.left + _CLEAN_INSET if clean.left > 0.0 else 0.0
            top = clean.top + _CLEAN_INSET if clean.top > 0.0 else 0.0
            right = clean.right - _CLEAN_INSET if clean.right < 1.0 else 1.0
            bottom = clean.bottom - _CLEAN_INSET if clean.bottom < 1.0 else 1.0
            clean = Area(
                min(left, work.left),
                min(top, work.top),
                max(right, work.right),
                max(bottom, work.bottom),
            )
        scenes[item.piece] = Scene(work, clean)
    return scenes


def _parse_zones(raw_zones: Sequence[_RawZone]) -> list[Spot]:
    """Convert raw percent zones into clamped fraction spots, dropping invalid ones."""
    spots: list[Spot] = []
    for z in raw_zones:
        if not (math.isfinite(z.x) and math.isfinite(z.y) and math.isfinite(z.width)):
            continue
        if z.width <= 0:
            continue
        x = min(1.0, max(0.0, z.x / 100.0))
        y = min(1.0, max(0.0, z.y / 100.0))
        w = min(1.0, z.width / 100.0)
        spots.append(Spot(x, y, w))
    return spots


def _photo_framing(
    view: str, spots: Sequence[Spot], source: Source, scene: Scene | None = None
) -> Framing:
    """Normalize a photo cut's requested view and spots into a valid :class:`Framing`."""
    if _is_small(source, scene) or view == "whole" or not spots:
        return Framing(scene=scene)
    if view == "detail" or len(spots) == 1:
        return Framing("detail", spots[0], scene=scene)
    return Framing("travel", spots[0], spots[1], scene=scene)


def _is_empty_framing(
    asset_id: str, framing: Framing, empty: Callable[[str, Spot], bool] | None
) -> bool:
    if empty is None:
        return False
    if framing.view == "detail" and framing.a is not None:
        return bool(empty(asset_id, framing.a))
    if framing.view == "travel" and framing.a is not None and framing.b is not None:
        return bool(empty(asset_id, framing.a) and empty(asset_id, framing.b))
    return False


def _merge_wholes(
    kept: Sequence[tuple[int, Cut]], by_piece: dict[int, Source]
) -> list[tuple[int, Cut]]:
    """Combine consecutive whole views of the same photo into one cut."""
    merged: list[tuple[int, Cut]] = []
    for piece, cut in kept:
        src = by_piece[piece]
        is_whole = src.kind == "photo" and (cut.framing is None or cut.framing.view == "whole")
        if merged and is_whole:
            prev_piece, prev_cut = merged[-1]
            prev_whole = prev_piece == piece and (
                prev_cut.framing is None or prev_cut.framing.view == "whole"
            )
            if prev_whole:
                _, hi = cut_limits(prev_cut, src, is_last=False)
                merged[-1] = (
                    piece,
                    replace(
                        prev_cut,
                        seconds=min(hi, prev_cut.seconds + cut.seconds),
                        finished=prev_cut.finished or cut.finished,
                        cover=prev_cut.cover or cut.cover,
                    ),
                )
                continue
        merged.append((piece, cut))
    return merged


def _merge_same_views(
    kept: Sequence[tuple[int, Cut]], by_piece: dict[int, Source]
) -> tuple[list[tuple[int, Cut]], list[int]]:
    """Combine consecutive views of the same photo that look the same into one cut."""
    merged: list[tuple[int, Cut]] = []
    joined: list[int] = []
    for piece, cut in kept:
        src = by_piece[piece]
        if (
            merged
            and merged[-1][0] == piece
            and src.kind == "photo"
            and src.size is not None
            and merged[-1][1].framing is not None
            and merged[-1][1].framing.view != "whole"
            and cut.framing is not None
            and cut.framing.view != "whole"
            and looks_the_same(merged[-1][1].framing, cut.framing, src.size)
        ):
            _, prev_cut = merged[-1]
            assert prev_cut.framing is not None
            base = (
                cut
                if cut.framing.view == "travel" and prev_cut.framing.view != "travel"
                else prev_cut
            )
            _, hi = cut_limits(base, src, is_last=False)
            merged[-1] = (
                piece,
                replace(
                    base,
                    seconds=min(hi, prev_cut.seconds + cut.seconds),
                    finished=prev_cut.finished or cut.finished,
                    cover=prev_cut.cover or cut.cover,
                ),
            )
            joined.append(piece)
            continue
        merged.append((piece, cut))
    return merged, joined


def _shorten(cut: Cut, source: Source, share: float) -> Cut:
    return replace(cut, seconds=max(cut_limits(cut, source)[0], cut.seconds * share))


def parse_plan(
    raw: Any,
    sources: Sequence[Source],
    pulse: Pulse,
    room: float,
    *,
    empty: Callable[[str, Spot], bool] | None = None,
    scene_of: Callable[[str], Scene | None] | None = None,
) -> EditPlan:
    """Validate Claude's JSON edit plan against ``sources``, ``pulse``, and ``room``."""
    parsed = _RawPlan.model_validate(raw)
    by_piece = {s.piece: s for s in sources}
    scenes = _parse_works(parsed.works, by_piece)
    checked_scenes: dict[str, Scene | None] = {}

    kept: list[tuple[int, Cut]] = []
    dropped_empty: list[int] = []
    seen_cover = False
    for row in parsed.cuts:
        src = by_piece.get(row.piece)
        if src is None or not math.isfinite(row.start) or row.start < 0:
            continue
        if src.kind == "video" and src.duration is not None and row.start >= src.duration:
            continue

        framing: Framing | None = None
        if src.kind == "photo":
            if scene_of is not None and row.piece not in scenes:
                if src.asset_id not in checked_scenes:
                    checked_scenes[src.asset_id] = scene_of(src.asset_id)
                found = checked_scenes[src.asset_id]
                if found is not None:
                    scenes[row.piece] = found
            spots = _parse_zones(row.zones)
            framing = _photo_framing(row.view, spots, src, scenes.get(row.piece))
            if _is_empty_framing(src.asset_id, framing, empty):
                dropped_empty.append(row.piece)
                continue

        is_cover = bool(row.cover) and not seen_cover
        if is_cover:
            seen_cover = True

        candidate = Cut(
            asset_id=src.asset_id,
            start=0.0 if src.kind == "photo" else float(row.start),
            seconds=0.0,
            shows=row.shows,
            why=row.why,
            finished=bool(row.finished),
            cover=is_cover,
            framing=framing,
        )
        lo, hi = cut_limits(candidate, src, is_last=False)
        seconds = float(min(hi, max(lo, row.beats * pulse.period)))
        kept.append((row.piece, replace(candidate, seconds=seconds)))

    empty_reasons = [
        f"piece {p}: nothing but bare paper in a zone" for p in dict.fromkeys(dropped_empty)
    ]
    if not kept:
        empty_note = f"; {'; '.join(empty_reasons)}" if empty_reasons else ""
        raise ValueError(f"edit plan has no usable cuts{empty_note}")

    kept = _merge_wholes(kept, by_piece)
    kept, joined_same = _merge_same_views(kept, by_piece)

    asked_total = sum(cut.seconds for _, cut in kept)
    last_piece, last_cut = kept[-1]
    last_src = by_piece[last_piece]
    if (
        last_src.kind == "photo"
        and last_cut.framing is not None
        and last_cut.framing.view != "whole"
    ):
        kept.append(
            (
                last_piece,
                Cut(
                    asset_id=last_src.asset_id,
                    start=0.0,
                    seconds=_TARGET_CLOSE,
                    shows="Obra completa",
                    finished=True,
                    framing=Framing(scene=scenes.get(last_piece)),
                ),
            )
        )

    total = sum(cut.seconds for _, cut in kept)
    if all(s.kind == "photo" for s in sources):
        longest = _ONE_PHOTO_MAX if len(sources) == 1 else _MULTI_PHOTO_MAX
        if asked_total > longest * _TOO_LONG + _EPS:
            raise ValueError(
                f"edit plan is too long ({asked_total:.1f} s; maximum is {longest:g} s)"
            )
        if total > longest:
            kept = [(p, _shorten(cut, by_piece[p], longest / total)) for p, cut in kept]
            total = sum(cut.seconds for _, cut in kept)
    if total < MIN_EDIT - _EPS:
        reasons = [
            *empty_reasons,
            *(
                f"piece {p}: views that look the same were joined"
                for p in dict.fromkeys(joined_same)
            ),
        ]
        note = f"; {'; '.join(reasons)}" if reasons else ""
        raise ValueError(
            f"edit plan is too short ({total:.1f} s; minimum is {MIN_EDIT:.1f} s){note}"
        )

    last_start: dict[int, float] = {}
    for idx, (piece, cut) in enumerate(kept):
        if idx == 0 or by_piece[piece].kind != "video":
            continue
        prev = last_start.get(piece)
        if prev is not None and cut.start < prev:
            raise ValueError(
                f"piece {piece} goes back in time ({cut.start:.1f} s after {prev:.1f} s)"
            )
        last_start[piece] = cut.start

    cuts = [cut for _, cut in kept]
    place(cuts, sources, pulse, room)
    return EditPlan(why=parsed.why.strip(), cuts=cuts)


# --- Fallback rule-based cuts -----------------------------------------------------------


def _photo_cap(source: Source, scene: Scene | None = None) -> float:
    return MAX_SMALL if _is_small(source, scene) else MAX_WHOLE


def _share_budget(
    sources: Sequence[Source],
    target: float,
    scenes: Mapping[str, Scene] | None = None,
) -> list[float]:
    """Share ``target`` seconds across ``sources`` by water-filling with a closing reserve."""
    caps = [
        _photo_cap(s, scenes.get(s.asset_id) if scenes else None)
        if s.kind == "photo" or s.duration is None
        else float(s.duration)
        for s in sources
    ]
    n = len(sources)
    floors = [0.0] * n
    last_cap = caps[-1]
    if sources[-1].kind == "photo":
        floors[-1] = min(last_cap, _TARGET_CLOSE)
    else:
        reserve = min(last_cap, _TARGET_CLOSE)
        if n > 1 and target - reserve < (n - 1) * MIN_CUT:
            reserve = min(last_cap, MIN_CLOSE)
        floors[-1] = min(reserve, target)

    alloc = list(floors)
    remaining = max(0.0, target - sum(alloc))
    while remaining > _EPS:
        free = [i for i in range(n) if alloc[i] < caps[i] - _EPS]
        if not free:
            break
        low = min(alloc[i] for i in free)
        at_low = [i for i in free if alloc[i] <= low + _EPS]
        next_level = min(
            [caps[i] for i in at_low] + [alloc[i] for i in free if alloc[i] > low + _EPS]
        )
        step = min(next_level - low, remaining / len(at_low))
        for i in at_low:
            alloc[i] += step
        remaining -= step * len(at_low)
    return alloc


def _pick_window(center: float, length: float, a: float, b: float, *, keep_capacity: bool) -> float:
    """Place a ``length`` window inside ``[a, b]`` near ``center`` without losing slot capacity."""
    start = min(b - length, max(a, center - length / 2))
    if not keep_capacity:
        return start
    cap = int((b - a + _EPS) // length)
    slack = (b - a) - cap * length
    offset = start - a
    q = int((offset + _EPS) // length)
    rem = offset - q * length
    if rem <= slack + _EPS:
        return start
    left = a + q * length + slack
    right = a + (q + 1) * length
    if right + length <= b + _EPS and abs(right - start) < abs(left - start):
        return right
    return max(a, left)


def _video_cuts(asset_id: str, span_end: float, budget: float, shots: Sequence[Shot]) -> list[Cut]:
    """Select non-overlapping ~2 s cuts inside ``[0, span_end]`` around the sharpest shots."""
    if span_end < MIN_CUT - _EPS or budget < MIN_CUT - _EPS:
        return []
    budget = min(budget, span_end)
    count = max(1, int(round(budget / _TARGET_CUT)), int(math.ceil(budget / MAX_CUT)))
    while count > 1 and budget / count < MIN_CUT - _EPS:
        count -= 1
    length = budget / count

    free: list[tuple[float, float]] = [(0.0, span_end)]
    starts: list[float] = []
    candidates = sorted(
        (s for s in shots if s.second is not None and 0.0 <= s.second <= span_end),
        key=lambda s: (-s.sharpness, -s.motion, s.second or 0.0),
    )

    for shot in candidates:
        if len(starts) >= count:
            break
        sec = float(shot.second)  # type: ignore[arg-type]
        slot = next(
            (i for i, (a, b) in enumerate(free) if a <= sec <= b and b - a >= length - _EPS),
            None,
        )
        if slot is None:
            continue
        a, b = free[slot]
        other_cap = sum(int((v - u + _EPS) // length) for j, (u, v) in enumerate(free) if j != slot)
        need_after = count - len(starts) - 1
        slot_cap = int((b - a + _EPS) // length)
        keep_cap = other_cap + slot_cap - 2 < need_after
        start = _pick_window(sec, length, a, b, keep_capacity=keep_cap)
        starts.append(start)
        replacement: list[tuple[float, float]] = []
        if start - a >= length - _EPS:
            replacement.append((a, start))
        if b - (start + length) >= length - _EPS:
            replacement.append((start + length, b))
        free[slot : slot + 1] = replacement

    missing = count - len(starts)
    if missing > 0:
        caps = [int((b - a + _EPS) // length) for a, b in free]
        for (a, b), cap in zip(free, caps, strict=True):
            take = min(missing, cap)
            if take <= 0:
                continue
            step = (b - a) / take
            for j in range(take):
                center = a + (j + 0.5) * step
                starts.append(min(b - length, max(a, center - length / 2)))
            missing -= take

    starts.sort()
    return [Cut(asset_id=asset_id, start=float(s), seconds=float(length)) for s in starts]


def _two_spots(
    source: Source,
    spots: Mapping[str, Sequence[Spot]] | None,
    scene: Scene | None = None,
) -> tuple[Spot, Spot]:
    """Where to travel in a photo: its busiest places, or calm ones along its long side."""
    given = list(spots.get(source.asset_id, ())) if spots else []
    calm = _CALM_SPOTS
    if scene is None:
        wide = source.size is not None and source.size[0] > source.size[1]
    else:
        w_span = scene.work.right - scene.work.left
        h_span = scene.work.bottom - scene.work.top
        wide = (
            w_span * source.size[0] > h_span * source.size[1]
            if source.size is not None
            else w_span > h_span
        )
    if wide:
        calm = (replace(calm[0], x=calm[0].y, y=0.5), replace(calm[1], x=calm[1].y, y=0.5))
    if scene is not None:
        work = scene.work
        w_span = work.right - work.left
        h_span = work.bottom - work.top
        calm = (
            Spot(
                work.left + calm[0].x * w_span,
                work.top + calm[0].y * h_span,
                calm[0].width * w_span,
            ),
            Spot(
                work.left + calm[1].x * w_span,
                work.top + calm[1].y * h_span,
                calm[1].width * w_span,
            ),
        )
    if len(given) >= 2:
        return (given[0], given[1])
    if len(given) == 1:
        first = given[0]
        other = max(
            calm,
            key=lambda c: (c.x - first.x) ** 2 + (c.y - first.y) ** 2,
        )
        return (first, other)
    return calm


def _allocate_photo_body(
    bounds: Sequence[tuple[float, float, float]], body_goal: float
) -> list[float]:
    """Allocate ``body_goal`` seconds across cuts with ``(lo, weight, hi)`` bounds."""
    durs = [lo for lo, _, _ in bounds]
    rem = body_goal - sum(durs)
    while rem > _EPS:
        free = [i for i, (_, _, hi) in enumerate(bounds) if durs[i] < hi - _EPS]
        if not free:
            break
        wsum = sum(bounds[i][1] for i in free)
        batch = rem
        given = 0.0
        for i in free:
            add = min(bounds[i][2] - durs[i], batch * bounds[i][1] / wsum)
            durs[i] += add
            given += add
        if given <= _EPS:
            break
        rem -= given
    return durs


def _photo_rule_cuts(
    sources: Sequence[Source],
    room: float,
    spots: Mapping[str, Sequence[Spot]] | None,
    scenes: Mapping[str, Scene] | None,
) -> list[Cut]:
    """Build fallback cuts for an edit made only of photos."""
    if len(sources) == 1:
        src = sources[0]
        scene = scenes.get(src.asset_id) if scenes else None
        whole = Framing(scene=scene)
        if _is_small(src, scene):
            return [
                Cut(
                    asset_id=src.asset_id,
                    start=0.0,
                    seconds=float(min(MAX_SMALL, float(room))),
                    shows="Obra completa",
                    finished=True,
                    framing=whole,
                )
            ]
        a, b = _two_spots(src, spots, scene)
        return [
            Cut(asset_id=src.asset_id, start=0.0, seconds=2.5, framing=whole),
            Cut(
                asset_id=src.asset_id,
                start=0.0,
                seconds=5.0,
                framing=Framing("travel", a, b, scene),
            ),
            Cut(
                asset_id=src.asset_id,
                start=0.0,
                seconds=_TARGET_CLOSE,
                shows="Obra completa",
                finished=True,
                framing=whole,
            ),
        ]

    target = min(_MULTI_PHOTO_MAX - 1.0, float(room))
    last_scene = scenes.get(sources[-1].asset_id) if scenes else None
    has_close = not _is_small(sources[-1], last_scene)
    close_sec = _TARGET_CLOSE if has_close else 0.0
    body_budget = max(0.0, target - close_sec)
    use_travel = body_budget >= len(sources) * 2.5 - _EPS

    framings: list[Framing] = []
    bounds: list[tuple[float, float, float]] = []
    for i, src in enumerate(sources):
        is_final = i == len(sources) - 1 and not has_close
        scene = scenes.get(src.asset_id) if scenes else None
        if _is_small(src, scene):
            framings.append(Framing(scene=scene))
            bounds.append((MIN_CLOSE if is_final else MIN_WHOLE, 4.5, MAX_SMALL))
        elif use_travel:
            a, b = _two_spots(src, spots, scene)
            framings.append(Framing("travel", a, b, scene))
            bounds.append((MIN_TRIP, 4.0, MAX_TRIP))
        else:
            a, _ = _two_spots(src, spots, scene)
            framings.append(Framing("detail", a, scene=scene))
            bounds.append((MIN_DETAIL, 2.0, MAX_DETAIL))

    min_total = min(target, _PHOTO_ONLY_MIN)
    desired_total = sum(w for _, w, _ in bounds) + close_sec
    goal_total = min(target, max(min_total, desired_total))
    durs = _allocate_photo_body(bounds, max(0.0, goal_total - close_sec))

    cuts: list[Cut] = []
    for i, (src, framing, dur) in enumerate(zip(sources, framings, durs, strict=True)):
        is_final = i == len(sources) - 1 and not has_close
        cuts.append(
            Cut(
                asset_id=src.asset_id,
                start=0.0,
                seconds=float(dur),
                shows="Obra completa" if is_final else "",
                finished=is_final,
                framing=framing,
            )
        )
    if has_close:
        cuts.append(
            Cut(
                asset_id=sources[-1].asset_id,
                start=0.0,
                seconds=_TARGET_CLOSE,
                shows="Obra completa",
                finished=True,
                framing=Framing(scene=last_scene),
            )
        )
    return cuts


def rule_cuts(
    sources: Sequence[Source],
    shots: Sequence[Shot],
    room: float,
    *,
    spots: Mapping[str, Sequence[Spot]] | None = None,
    scenes: Mapping[str, Scene] | None = None,
) -> list[Cut]:
    """Build a fallback edit in source order around the sharpest shots without Claude."""
    if not sources or room <= 0:
        return []

    if all(s.kind == "photo" for s in sources):
        return _photo_rule_cuts(sources, room, spots, scenes)

    target = min(_TARGET_EDIT, float(room), material(sources))
    alloc = _share_budget(sources, target, scenes)
    shots_by_piece: dict[int, list[Shot]] = {}
    for shot in shots:
        shots_by_piece.setdefault(shot.piece, []).append(shot)

    cuts: list[Cut] = []
    last_i = len(sources) - 1
    for i, (src, budget) in enumerate(zip(sources, alloc, strict=True)):
        scene = scenes.get(src.asset_id) if scenes else None
        if i == last_i:
            if src.kind == "photo" or src.duration is None:
                still = min(_photo_cap(src, scene), max(MIN_CLOSE, budget))
                cuts.append(
                    Cut(
                        asset_id=src.asset_id,
                        start=0.0,
                        seconds=float(still),
                        finished=True,
                        framing=Framing(scene=scene),
                    )
                )
                continue
            duration = float(src.duration)
            close_sec = min(_TARGET_CLOSE, duration, max(MIN_CLOSE, budget))
            pre_budget = max(0.0, budget - close_sec)
            if 0.0 < pre_budget < MIN_CUT and budget >= MIN_CLOSE + MIN_CUT and duration >= budget:
                close_sec = max(MIN_CLOSE, budget - MIN_CUT)
                pre_budget = budget - close_sec
            cuts.extend(
                _video_cuts(
                    src.asset_id,
                    duration - close_sec,
                    pre_budget,
                    shots_by_piece.get(src.piece, []),
                )
            )
            cuts.append(
                Cut(
                    asset_id=src.asset_id,
                    start=max(0.0, duration - close_sec),
                    seconds=float(close_sec),
                    finished=True,
                )
            )
        elif src.kind == "photo" or src.duration is None:
            still = min(_photo_cap(src, scene), max(_TARGET_CUT, budget))
            cuts.append(
                Cut(
                    asset_id=src.asset_id,
                    start=0.0,
                    seconds=float(still),
                    framing=Framing(scene=scene),
                )
            )
        else:
            duration = float(src.duration)
            use = min(duration, max(MIN_CUT, budget))
            cuts.extend(_video_cuts(src.asset_id, duration, use, shots_by_piece.get(src.piece, [])))

    return cuts
