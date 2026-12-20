"""Beat kinds group B: code_reveal, terminal, array_steps.

Each kind is a template under ``templates/kinds/`` plus a ``plan`` function; styles go in
``static/kinds/kinds_b.css``. Register every kind in ``KINDS``.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from bscode_studio.render.html.kind_spec import KindSpec
from bscode_studio.render.html.schedule import StepSpec, Timed, schedule
from bscode_studio.render.html.syntax import LANG_EXTENSIONS, LANG_LABELS, tokenize_lines
from bscode_studio.render.html.textwidth import display_width
from bscode_studio.storyboard.schema import (
    ArrayStepsParams,
    Beat,
    CodeRevealParams,
    TerminalParams,
)
from bscode_studio.voice.transcribe import Word

_POINTER_TONES = ("accent", "accent2", "warn")
_BOARD_MAX_W = 452
_PTR_LANE_H = 44
_IDX_H = 20
_ROW_GAP = 38


def _css_ease(dur: float, easing: str = "var(--ease)") -> tuple[float, str]:
    """Return a safe CSS duration and timing function (instant jump when dur == 0)."""
    if dur <= 0.001:
        return 0.001, "steps(1, start)"
    return dur, easing


def _type_anim(step: Timed, chars: int) -> str:
    """CSS animation shorthand for a line-typing reveal using base.css ``type``."""
    if chars <= 0 or step.dur <= 0.001:
        return f"type 0.001s steps(1, start) {step.start:.4f}s both"
    return f"type {step.dur:.4f}s steps({chars}, end) {step.start:.4f}s both"


def _caret_anim(start: float, end: float, *, is_last: bool) -> str:
    """CSS animation for a typing caret that always ends in a defined state."""
    if is_last:
        return (
            f"b-caret-on 0.001s steps(1, start) {start:.4f}s both, "
            f"blink 0.70s steps(1) {end:.4f}s 4 forwards"
        )
    return (
        f"b-caret-on 0.001s steps(1, start) {start:.4f}s both, "
        f"b-caret-off 0.001s steps(1, start) {end:.4f}s forwards"
    )


def _out_tone(text: str) -> str:
    """Classify a terminal output line into ok / err / muted."""
    stripped = text.lstrip()
    if stripped.startswith("✓"):
        return "ok"
    if stripped.startswith("✗") or stripped.casefold().startswith("error"):
        return "err"
    return "muted"


def plan_code_reveal(
    beat: Beat,
    start: float,
    duration: float,
    fps: int,
    words: Sequence[Word] | None = None,
) -> dict[str, Any]:
    """Plan an editor-window typing reveal with syntax tokens, highlights, and note."""
    params = beat.typed_params
    assert isinstance(params, CodeRevealParams)

    raw_lines = params.code.splitlines()
    token_rows = tokenize_lines(params.code, params.language)
    highlight_set = set(params.highlight_lines)
    filename = params.filename or f"main.{LANG_EXTENSIONS[params.language]}"
    compact = len(raw_lines) > 14

    specs: list[StepSpec] = [
        StepSpec(
            weight=float(max(len(line), 4)),
            max_anim=min(0.85, max(0.16, len(line) * 0.032)),
            anchor=None,
        )
        for line in raw_lines
    ]
    has_hl = bool(params.highlight_lines or params.note)
    if has_hl:
        avg_len = sum(max(len(line), 4) for line in raw_lines) / max(1, len(raw_lines))
        specs.append(
            StepSpec(
                weight=max(10.0, avg_len * 0.9),
                max_anim=0.55,
                anchor=params.note,
            )
        )

    steps = schedule(specs, start, duration, fps, words)
    line_steps = steps[: len(raw_lines)]
    hl_step = steps[len(raw_lines)] if has_hl else None

    lines: list[dict[str, Any]] = []
    n_lines = len(raw_lines)
    for idx, (raw, tokens, step) in enumerate(zip(raw_lines, token_rows, line_steps, strict=True)):
        chars = display_width(raw)
        is_last = idx == n_lines - 1
        caret_end = step.start + step.dur if is_last else line_steps[idx + 1].start
        num_anim = f"fadeIn 0.14s ease-out {step.start:.4f}s both"
        if (idx + 1) in highlight_set and hl_step is not None:
            hdur, hease = _css_ease(hl_step.dur)
            num_anim += f", b-gutter-hl {hdur:.4f}s {hease} {hl_step.start:.4f}s forwards"
        lines.append(
            {
                "number": idx + 1,
                "raw": raw,
                "tokens": tokens,
                "chars": chars,
                "highlighted": (idx + 1) in highlight_set,
                "step": step,
                "type_anim": _type_anim(step, chars),
                "num_anim": num_anim,
                "caret_anim": _caret_anim(step.start, caret_end, is_last=is_last),
                "is_last": is_last,
            }
        )

    hl_bar_anim = ""
    note_anim = ""
    if hl_step is not None:
        hdur, hease = _css_ease(hl_step.dur)
        hl_bar_anim = f"fill {hdur:.4f}s {hease} {hl_step.start:.4f}s both"
        ndur, nease = _css_ease(hl_step.dur, "var(--spring)")
        note_anim = f"pop {ndur:.4f}s {nease} {hl_step.start:.4f}s both"

    win_dur, win_ease = _css_ease(min(0.36, max(0.15, duration * 0.10)))
    return {
        "language": params.language,
        "lang_label": LANG_LABELS[params.language],
        "filename": filename,
        "compact": compact,
        "lines": lines,
        "note": params.note,
        "hl_step": hl_step,
        "hl_bar_anim": hl_bar_anim,
        "note_anim": note_anim,
        "window_anim": f"rise {win_dur:.4f}s {win_ease} {start:.4f}s both",
        "steps": steps,
    }


def plan_terminal(
    beat: Beat,
    start: float,
    duration: float,
    fps: int,
    words: Sequence[Word] | None = None,
) -> dict[str, Any]:
    """Plan a terminal window where commands type in and output lines appear after."""
    params = beat.typed_params
    assert isinstance(params, TerminalParams)

    entries: list[dict[str, str]] = []
    for item in params.lines:
        if item.cmd is not None:
            entries.append({"kind": "cmd", "text": item.cmd, "tone": "cmd"})
        if item.out is not None:
            entries.append({"kind": "out", "text": item.out, "tone": _out_tone(item.out)})

    specs: list[StepSpec] = []
    for entry in entries:
        if entry["kind"] == "cmd":
            text = entry["text"]
            specs.append(
                StepSpec(
                    weight=float(max(len(text), 6)) * 1.4,
                    max_anim=min(0.85, max(0.20, len(text) * 0.030)),
                    anchor=text,
                )
            )
        else:
            specs.append(StepSpec(weight=5.0, max_anim=0.05, anchor=None))

    steps = schedule(specs, start, duration, fps, words)

    rows: list[dict[str, Any]] = []
    n_rows = len(entries)
    for idx, (entry, step) in enumerate(zip(entries, steps, strict=True)):
        text = entry["text"]
        chars = display_width(text)
        is_last = idx == n_rows - 1
        gap_before = idx > 0 and entry["kind"] == "cmd" and entries[idx - 1]["kind"] == "out"
        if entry["kind"] == "cmd":
            caret_end = step.start + step.dur if is_last else steps[idx + 1].start
            rows.append(
                {
                    "kind": "cmd",
                    "text": text,
                    "tone": "cmd",
                    "chars": chars,
                    "gap_before": gap_before,
                    "step": step,
                    "prompt_anim": f"fadeIn 0.001s steps(1, start) {step.start:.4f}s both",
                    "type_anim": _type_anim(step, chars),
                    "caret_anim": _caret_anim(step.start, caret_end, is_last=is_last),
                }
            )
        else:
            rows.append(
                {
                    "kind": "out",
                    "text": text,
                    "tone": entry["tone"],
                    "chars": chars,
                    "gap_before": False,
                    "step": step,
                    "appear_anim": f"fadeIn 0.001s steps(1, start) {step.start:.4f}s both",
                }
            )

    win_dur, win_ease = _css_ease(min(0.36, max(0.15, duration * 0.10)))
    return {
        "title": params.title,
        "rows": rows,
        "compact": n_rows > 10,
        "window_anim": f"rise {win_dur:.4f}s {win_ease} {start:.4f}s both",
        "steps": steps,
    }


def _array_geometry(
    n: int,
    max_chars: int,
    has_bottom_arc: bool,
) -> dict[str, Any]:
    """Compute pure deterministic cell coordinates inside the 452 px board width."""
    rows_count = 1 if (n <= 5 or (n == 6 and max_chars <= 3)) else 2
    cols = n if rows_count == 1 else (n + 1) // 2
    gap_x = 12 if cols <= 4 else (10 if cols == 5 and rows_count == 1 else 8)
    cell_w = min(92, (_BOARD_MAX_W - gap_x * (cols - 1)) // cols)
    cell_h = 68 if rows_count == 1 else 54

    max_font = int((cell_w - 12) / max(max_chars, 1) / 0.62)
    val_font = max(13, min(26 if rows_count == 1 else 21, max_font))

    board_w = cols * cell_w + (cols - 1) * gap_x
    bottom_pad = 34 if has_bottom_arc else 10

    def row_y(row: int) -> int:
        return _PTR_LANE_H + row * (cell_h + _IDX_H + _ROW_GAP + _PTR_LANE_H)

    coords: list[dict[str, float | int]] = []
    for idx in range(n):
        row = 0 if idx < cols else 1
        col = idx if row == 0 else idx - cols
        row_count = cols if row == 0 else n - cols
        row_w = row_count * cell_w + (row_count - 1) * gap_x
        x0 = (board_w - row_w) / 2.0
        x = x0 + col * (cell_w + gap_x)
        y = float(row_y(row))
        coords.append(
            {
                "index": idx,
                "row": row,
                "col": col,
                "x": x,
                "y": y,
                "cx": x + cell_w / 2.0,
                "cy": y + cell_h / 2.0,
            }
        )

    last_row_bottom = row_y(rows_count - 1) + cell_h + _IDX_H
    board_h = last_row_bottom + bottom_pad
    return {
        "rows_count": rows_count,
        "cols": cols,
        "cell_w": cell_w,
        "cell_h": cell_h,
        "val_font": val_font,
        "board_w": board_w,
        "board_h": board_h,
        "coords": coords,
    }


def _swap_arc_path(
    c_i: dict[str, float | int],
    c_j: dict[str, float | int],
    cell_h: int,
    pointer_cells: set[int],
) -> tuple[str, tuple[float, float], tuple[float, float]]:
    """Build an SVG Bezier path and endpoint dots connecting swapped cells ``i`` and ``j``."""
    cx_i, y_i, r_i = float(c_i["cx"]), float(c_i["y"]), int(c_i["row"])
    cx_j, r_j = float(c_j["cx"]), int(c_j["row"])
    if r_i == r_j:
        y_base = y_i + cell_h + _IDX_H + 3.0
        dip = min(28.0, 16.0 + abs(cx_j - cx_i) * 0.04)
        cy = y_base + dip
        mid_x = (cx_i + cx_j) / 2.0
        d = f"M {cx_i:.1f} {y_base:.1f} Q {mid_x:.1f} {cy:.1f} {cx_j:.1f} {y_base:.1f}"
        return d, (cx_i, y_base), (cx_j, y_base)

    top, bot = (c_i, c_j) if r_i < r_j else (c_j, c_i)
    x1, y1 = float(top["cx"]), float(top["y"]) + cell_h + _IDX_H + 3.0
    x2, y2 = float(bot["cx"]), float(bot["y"]) - 3.0
    if int(bot["index"]) in pointer_cells:
        # Land slightly toward the inner shoulder so the arc never touches the pointer arrow.
        x2 += -18.0 if x1 < x2 else 18.0
    mid_y = y1 + (_ROW_GAP * 0.55)
    d = f"M {x1:.1f} {y1:.1f} C {x1:.1f} {mid_y:.1f} {x2:.1f} {mid_y:.1f} {x2:.1f} {y2:.1f}"
    return d, (x1, y1), (x2, y2)


def _chip_shift(cx: float, label: str, board_w: int) -> float:
    """Keep a chip centered on ``cx`` clamped inside ``[0, board_w]``."""
    est_w = max(28.0, len(label) * 7.2 + 18.0)
    clamped_left = max(0.0, min(float(board_w) - est_w, cx - est_w / 2.0))
    return (clamped_left + est_w / 2.0) - cx


def _version_anim(ver: dict[str, Any]) -> str:
    """CSS animation list for one value version inside an array cell."""
    parts: list[str] = []
    if ver["kind"] == "swap":
        sdur, sease = _css_ease(ver["show_dur"])
        parts.append(f"b-val-swap-in {sdur:.4f}s {sease} {ver['show_at']:.4f}s both")
    elif ver["kind"] == "set":
        sdur, sease = _css_ease(ver["show_dur"], "var(--spring)")
        parts.append(f"pop {sdur:.4f}s {sease} {ver['show_at']:.4f}s both")

    if ver["hide_at"] is not None:
        hdur, hease = _css_ease(ver["hide_dur"], "ease-out")
        parts.append(f"b-val-out {hdur:.4f}s {hease} {ver['hide_at']:.4f}s forwards")
    return ", ".join(parts)


def plan_array_steps(
    beat: Beat,
    start: float,
    duration: float,
    fps: int,
    words: Sequence[Word] | None = None,
) -> dict[str, Any]:
    """Plan index-labelled array cells with animated pointers, highlights, swaps, and sets."""
    params = beat.typed_params
    assert isinstance(params, ArrayStepsParams)

    n = len(params.values)
    all_ints = list(params.values) + [op.value for op in params.ops if op.value is not None]
    max_chars = max(len(str(v)) for v in all_ints)

    rows_preview = 1 if (n <= 5 or (n == 6 and max_chars <= 3)) else 2
    cols_preview = n if rows_preview == 1 else (n + 1) // 2
    has_bottom_arc = any(
        op.op == "swap"
        and op.j is not None
        and op.i != op.j
        and ((rows_preview == 1) or (op.i >= cols_preview and op.j >= cols_preview))
        for op in params.ops
    )
    geom = _array_geometry(n, max_chars, has_bottom_arc=has_bottom_arc)
    coords = geom["coords"]
    board_w = int(geom["board_w"])
    cell_h = int(geom["cell_h"])

    specs = [
        StepSpec(
            weight=1.25 if op.op == "swap" else 1.0,
            max_anim=0.65 if op.op == "swap" else 0.55,
            anchor=op.label,
        )
        for op in params.ops
    ]
    steps = schedule(specs, start, duration, fps, words)

    cur_vals = list(params.values)
    versions: list[list[dict[str, Any]]] = [
        [
            {
                "text": str(v),
                "show_at": start,
                "show_dur": 0.0,
                "hide_at": None,
                "hide_dur": 0.0,
                "kind": "init",
            }
        ]
        for v in cur_vals
    ]
    cell_highlights: list[list[str]] = [[] for _ in range(n)]
    cell_flashes: list[list[str]] = [[] for _ in range(n)]
    pointer_cells = {op.i for op in params.ops if op.op == "pointer"}

    pointer_tones: dict[str, str] = {}
    pointer_tracks: dict[str, list[dict[str, Any]]] = {}
    highlight_badges: list[dict[str, Any]] = []
    swap_arcs: list[dict[str, Any]] = []
    op_banners: list[dict[str, Any]] = []
    step_states: list[list[int]] = []

    for k, (op, step) in enumerate(zip(params.ops, steps, strict=True)):
        next_start = steps[k + 1].start if k + 1 < len(steps) else None

        if op.op == "pointer":
            label = op.label or f"i={op.i}"
            key = op.label if op.label is not None else f"__ptr_{op.i}_{k}"
            if key not in pointer_tones:
                pointer_tones[key] = _POINTER_TONES[len(pointer_tones) % len(_POINTER_TONES)]
            tone = pointer_tones[key]
            target = coords[op.i]
            cx, y = float(target["cx"]), float(target["y"])
            track = pointer_tracks.setdefault(key, [])
            if track:
                prev = track[-1]
                prev["hide_at"] = step.start
                dx = prev["cx"] - cx
                dy = prev["y"] - y
                moved = True
            else:
                dx, dy, moved = 0.0, 0.0, False
            track.append(
                {
                    "label": label,
                    "tone": tone,
                    "cx": cx,
                    "y": y,
                    "top": y - _PTR_LANE_H,
                    "chip_shift": _chip_shift(cx, label, board_w),
                    "dx": dx,
                    "dy": dy,
                    "moved": moved,
                    "start": step.start,
                    "dur": step.dur,
                    "hide_at": None,
                }
            )

        elif op.op == "highlight":
            hdur, hease = _css_ease(step.dur)
            cell_highlights[op.i].append(f"fadeIn {hdur:.4f}s {hease} {step.start:.4f}s both")
            if op.label and op.i not in pointer_cells:
                target = coords[op.i]
                cx, y = float(target["cx"]), float(target["y"])
                bdur, bease = _css_ease(step.dur, "var(--spring)")
                highlight_badges.append(
                    {
                        "label": op.label,
                        "cx": cx,
                        "top": y - 34.0,
                        "chip_shift": _chip_shift(cx, op.label, board_w),
                        "anim": f"pop {bdur:.4f}s {bease} {step.start:.4f}s both",
                    }
                )

        elif op.op == "swap":
            assert op.j is not None
            if op.i != op.j:
                if step.dur <= 0.001:
                    t_mid, fade_dur = step.start, 0.0
                else:
                    t_mid = step.start + step.dur * 0.42
                    fade_dur = step.dur * 0.58
                vi, vj = cur_vals[op.i], cur_vals[op.j]
                versions[op.i][-1]["hide_at"] = t_mid
                versions[op.i][-1]["hide_dur"] = fade_dur
                versions[op.i].append(
                    {
                        "text": str(vj),
                        "show_at": t_mid,
                        "show_dur": fade_dur,
                        "hide_at": None,
                        "hide_dur": 0.0,
                        "kind": "swap",
                    }
                )
                versions[op.j][-1]["hide_at"] = t_mid
                versions[op.j][-1]["hide_dur"] = fade_dur
                versions[op.j].append(
                    {
                        "text": str(vi),
                        "show_at": t_mid,
                        "show_dur": fade_dur,
                        "hide_at": None,
                        "hide_dur": 0.0,
                        "kind": "swap",
                    }
                )
                cur_vals[op.i], cur_vals[op.j] = vj, vi

                d, p1, p2 = _swap_arc_path(coords[op.i], coords[op.j], cell_h, pointer_cells)
                adur, aease = _css_ease(step.dur * 0.72 if step.dur > 0.001 else 0.0)
                path_anim = f"draw {adur:.4f}s {aease} {step.start:.4f}s both"
                dot_anim = f"fadeIn {min(0.18, adur):.4f}s {aease} {step.start:.4f}s both"
                if next_start is not None:
                    path_anim += f", b-arc-dim 0.25s ease-out {next_start:.4f}s forwards"
                    dot_anim += f", b-arc-dim 0.25s ease-out {next_start:.4f}s forwards"
                swap_arcs.append(
                    {
                        "d": d,
                        "x1": p1[0],
                        "y1": p1[1],
                        "x2": p2[0],
                        "y2": p2[1],
                        "path_anim": path_anim,
                        "dot_anim": dot_anim,
                    }
                )

        elif op.op == "set":
            assert op.value is not None
            if step.dur <= 0.001:
                t_change, out_dur, in_dur = step.start, 0.0, 0.0
            else:
                t_change = step.start + step.dur * 0.22
                out_dur = step.dur * 0.36
                in_dur = step.dur * 0.78
            versions[op.i][-1]["hide_at"] = t_change
            versions[op.i][-1]["hide_dur"] = out_dur
            versions[op.i].append(
                {
                    "text": str(op.value),
                    "show_at": t_change,
                    "show_dur": in_dur,
                    "hide_at": None,
                    "hide_dur": 0.0,
                    "kind": "set",
                }
            )
            cur_vals[op.i] = op.value
            fdur, fease = _css_ease(step.dur)
            cell_flashes[op.i].append(f"b-warn-flash {fdur:.4f}s {fease} {step.start:.4f}s both")

        if op.label:
            bdur, bease = _css_ease(min(0.35, step.dur) if step.dur > 0.001 else 0.0)
            op_banners.append(
                {
                    "op": op.op,
                    "label": op.label,
                    "start": step.start,
                    "dur": bdur,
                    "ease": bease,
                    "hide_at": None,
                }
            )
        step_states.append(list(cur_vals))

    # Each banner fades out as soon as the next labeled op arrives.
    for idx in range(len(op_banners) - 1):
        op_banners[idx]["hide_at"] = op_banners[idx + 1]["start"]
    for b in op_banners:
        anim = f"rise {b['dur']:.4f}s {b['ease']} {b['start']:.4f}s both"
        if b["hide_at"] is not None:
            anim += f", b-val-out 0.16s ease-out {b['hide_at']:.4f}s forwards"
        b["anim"] = anim

    # Build final pointer segments with CSS animations.
    pointers: list[dict[str, Any]] = []
    for track in pointer_tracks.values():
        for seg in track:
            if seg["moved"]:
                gdur, gease = _css_ease(seg["dur"])
                anim = (
                    f"b-caret-on 0.001s steps(1, start) {seg['start']:.4f}s both, "
                    f"b-ptr-glide {gdur:.4f}s {gease} {seg['start']:.4f}s both"
                )
            else:
                pdur, pease = _css_ease(seg["dur"], "var(--spring)")
                anim = f"pop {pdur:.4f}s {pease} {seg['start']:.4f}s both"
            if seg["hide_at"] is not None:
                anim += f", b-caret-off 0.001s steps(1, start) {seg['hide_at']:.4f}s forwards"
            pointers.append({**seg, "anim": anim})

    enter_dur, enter_ease = _css_ease(min(0.34, max(0.14, duration * 0.10)))
    cells: list[dict[str, Any]] = []
    for idx in range(n):
        c = coords[idx]
        cell_versions = [
            {"text": v["text"], "kind": v["kind"], "anim": _version_anim(v)} for v in versions[idx]
        ]
        cells.append(
            {
                "index": idx,
                "x": c["x"],
                "y": c["y"],
                "versions": cell_versions,
                "highlights": cell_highlights[idx],
                "flashes": cell_flashes[idx],
                "enter_anim": f"rise {enter_dur:.4f}s {enter_ease} {start:.4f}s both",
            }
        )

    return {
        "cells": cells,
        "pointers": pointers,
        "highlight_badges": highlight_badges,
        "swap_arcs": swap_arcs,
        "op_banners": op_banners,
        "board_w": board_w,
        "board_h": int(geom["board_h"]),
        "cell_w": int(geom["cell_w"]),
        "cell_h": cell_h,
        "val_font": int(geom["val_font"]),
        "final_values": list(cur_vals),
        "step_states": step_states,
        "steps": steps,
    }


KINDS: dict[str, KindSpec] = {
    "code_reveal": KindSpec("kinds/code_reveal.html.j2", plan_code_reveal),
    "terminal": KindSpec("kinds/terminal.html.j2", plan_terminal),
    "array_steps": KindSpec("kinds/array_steps.html.j2", plan_array_steps),
}
