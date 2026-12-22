"""Beat kinds group B: code_reveal, terminal, array_steps.

Each kind is a template under ``templates/kinds/`` plus a ``plan`` function; styles go in
``static/kinds/kinds_b.css``. Register every kind in ``KINDS``.
"""

from __future__ import annotations

import math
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

_ZONE_W = 468
_ZONE_H = 528
_BOARD_MAX_W = 436
_TOP_PAD = 34
_PTR_LANE_H = 34
_IDX_H = 22
_ROW_GAP = 28
_SWAP_APEX = 24.0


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
    n_lines = len(raw_lines)
    compact = n_lines > 14

    max_cols = max((display_width(line) for line in raw_lines), default=1)
    avail_w = 412.0 if compact else 404.0
    lh_ratio = 1.55 if n_lines <= 5 else (1.34 if compact else 1.46)
    titlebar_h = 36 if compact else 42
    body_pad_v = 16 if compact else 28
    note_h = (48 if compact else 56) if params.note else 0
    avail_h = float(_ZONE_H - titlebar_h - body_pad_v - 2 - note_h)
    code_fs = round(
        max(
            15.0,
            min(
                30.0,
                avail_w / (0.60 * max(max_cols, 1)),
                avail_h / (max(n_lines, 1) * lh_ratio),
            ),
        ),
        2,
    )
    code_lh = round(code_fs * lh_ratio, 2)
    tab_size = 16 if display_width(filename) <= 22 else 15
    note_size = 18 if (not params.note or display_width(params.note) <= 26) else 16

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
        "code_fs": code_fs,
        "code_lh": code_lh,
        "tab_size": tab_size,
        "note_size": note_size,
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

    compact = n_rows > 8
    max_cols = max(
        (display_width(e["text"]) + (2 if e["kind"] == "cmd" else 0) for e in entries),
        default=1,
    )
    cmd_gaps = sum(1 for r in rows if r["gap_before"])
    avail_w = 434.0 if compact else 426.0
    lh_ratio = 1.38 if compact else 1.48
    row_gap = 4 if compact else 6
    titlebar_h = 38 if compact else 42
    body_pad_v = 24 if compact else 36
    avail_h = float(
        _ZONE_H - titlebar_h - body_pad_v - 2 - max(0, n_rows - 1) * row_gap - cmd_gaps * 6
    )
    term_fs = round(
        max(
            15.0,
            min(
                30.0,
                avail_w / (0.60 * max(max_cols, 1)),
                avail_h / (max(n_rows, 1) * lh_ratio),
            ),
        ),
        2,
    )
    term_lh = round(term_fs * lh_ratio, 2)
    title_size = 16 if display_width(params.title) <= 24 else 15

    win_dur, win_ease = _css_ease(min(0.36, max(0.15, duration * 0.10)))
    return {
        "title": params.title,
        "title_size": title_size,
        "rows": rows,
        "compact": compact,
        "term_fs": term_fs,
        "term_lh": term_lh,
        "window_anim": f"rise {win_dur:.4f}s {win_ease} {start:.4f}s both",
        "steps": steps,
    }


def _array_geometry(
    n: int,
    max_chars: int,
) -> dict[str, Any]:
    """Compute pure deterministic cell coordinates inside the card board width."""
    rows_count = 1 if (n <= 5 or (n == 6 and max_chars <= 3)) else 2
    cols = n if rows_count == 1 else (n + 1) // 2
    gap_x = 12 if cols <= 4 else 8
    cell_w = min(88, (_BOARD_MAX_W - gap_x * (cols - 1)) // cols)
    cell_h = 84 if rows_count == 1 else 68

    max_font = int((cell_w - 10) / max(max_chars, 1) / 0.62)
    val_font = max(15, min(36 if rows_count == 1 else 26, max_font))

    board_w = cols * cell_w + (cols - 1) * gap_x

    def row_y(row: int) -> int:
        return _TOP_PAD + row * (cell_h + _IDX_H + _PTR_LANE_H + _ROW_GAP)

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

    board_h = row_y(rows_count - 1) + cell_h + _IDX_H + _PTR_LANE_H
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


def _swap_keyframe(
    name: str,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    apex: float,
    z_during: int,
) -> str:
    """Build a smooth 9-stop CSS ``@keyframes`` arc from ``(x0, y0)`` to ``(x1, y1)``."""
    stops: list[str] = []
    for s in range(9):
        pct = s * 12.5
        u = s / 8.0
        p = u * u * (3.0 - 2.0 * u)
        x = x0 + (x1 - x0) * p
        y = y0 + (y1 - y0) * p + apex * math.sin(math.pi * p)
        z_part = f" z-index: {z_during};" if 0 < s < 8 else ""
        pct_str = f"{int(pct)}%" if pct.is_integer() else f"{pct:.1f}%"
        stops.append(f"{pct_str} {{ transform: translate({x:.1f}px, {y:.1f}px);{z_part} }}")
    return f"@keyframes {name} {{ " + " ".join(stops) + " }"


def _chip_shift(cx: float, label: str, board_w: int, font_px: int = 16) -> float:
    """Keep a chip centered on ``cx`` clamped inside ``[0, board_w]``."""
    est_w = max(40.0, display_width(label) * font_px * 0.64 + 24.0)
    clamped_left = max(0.0, min(float(board_w) - est_w, cx - est_w / 2.0))
    return (clamped_left + est_w / 2.0) - cx


def _version_anim(ver: dict[str, Any]) -> str:
    """CSS animation list for one value version inside an array cell."""
    parts: list[str] = []
    if ver["kind"] == "set":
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
    """Plan index-labelled array cells inside a focus card with arcs, compares, and pointers."""
    params = beat.typed_params
    assert isinstance(params, ArrayStepsParams)

    n = len(params.values)
    all_ints = list(params.values) + [op.value for op in params.ops if op.value is not None]
    max_chars = max(len(str(v)) for v in all_ints)

    geom = _array_geometry(n, max_chars)
    coords = geom["coords"]
    board_w = int(geom["board_w"])
    cell_h = int(geom["cell_h"])
    dense = int(geom["rows_count"]) > 1
    ptr_font = 15 if dense else 17
    title_size = (
        max(30, min(40, math.floor(_BOARD_MAX_W / (0.58 * max(display_width(params.title), 1)))))
        if params.title
        else 40
    )
    tagline_size = (
        max(24, min(28, math.floor(_BOARD_MAX_W / (0.52 * max(display_width(params.tagline), 1)))))
        if params.tagline
        else 28
    )

    has_heading = params.title is not None
    specs: list[StepSpec] = []
    if has_heading:
        specs.append(StepSpec(weight=1.0, max_anim=0.45, anchor=params.title))
    specs.extend(
        StepSpec(
            weight=1.25 if op.op == "swap" else 1.0,
            max_anim=0.65 if op.op == "swap" else 0.55,
            anchor=op.label,
        )
        for op in params.ops
    )
    all_steps = schedule(specs, start, duration, fps, words)
    step_heading: Timed | None = all_steps[0] if has_heading else None
    op_steps = all_steps[1:] if has_heading else all_steps

    prefix = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in beat.id) or "b"
    cur_vals = list(params.values)
    slot_owner = list(range(n))
    card_pos: list[tuple[float, float]] = [(0.0, 0.0) for _ in range(n)]
    card_moves: list[list[str]] = [[] for _ in range(n)]
    swap_keyframes: list[str] = []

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
    cell_compares: list[list[dict[str, Any]]] = [[] for _ in range(n)]
    active_compares: list[tuple[int, dict[str, Any]]] = []
    cell_flashes: list[list[str]] = [[] for _ in range(n)]

    pointer_tracks: dict[str, list[dict[str, Any]]] = {}
    highlight_badges: list[dict[str, Any]] = []
    step_states: list[list[int]] = []

    def _clear_compares(at: float, fade_dur: float) -> None:
        hdur = min(0.16, fade_dur) if fade_dur > 0.001 else 0.0
        for _, comp in active_compares:
            if comp["hide_at"] is None:
                comp["hide_at"] = at
                comp["hide_dur"] = hdur
        active_compares.clear()

    def _clear_hl_badges(at: float, fade_dur: float) -> None:
        hdur = min(0.14, fade_dur) if fade_dur > 0.001 else 0.0
        for hb in highlight_badges:
            if hb["hide_at"] is None:
                hb["hide_at"] = at
                hb["hide_dur"] = hdur

    for k, (op, step) in enumerate(zip(params.ops, op_steps, strict=True)):
        if op.op == "pointer":
            _clear_compares(step.start, step.dur)
            _clear_hl_badges(step.start, step.dur)
            label = op.label or f"i={op.i}"
            key = op.label if op.label is not None else f"__ptr_{op.i}_{k}"
            target = coords[op.i]
            x, y, cx = float(target["x"]), float(target["y"]), float(target["cx"])
            track = pointer_tracks.setdefault(key, [])
            if track:
                prev = track[-1]
                prev["hide_at"] = step.start
                dx = prev["cx"] - cx
                dy = prev["chip_top"] - (y + cell_h + _IDX_H + 2.0)
                moved = True
            else:
                dx, dy, moved = 0.0, 0.0, False
            track.append(
                {
                    "label": label,
                    "x": x,
                    "y": y,
                    "cx": cx,
                    "chip_top": y + cell_h + _IDX_H + 2.0,
                    "chip_shift": _chip_shift(cx, label, board_w, ptr_font),
                    "dx": dx,
                    "dy": dy,
                    "moved": moved,
                    "start": step.start,
                    "dur": step.dur,
                    "hide_at": None,
                }
            )

        elif op.op == "highlight":
            _clear_compares(step.start, step.dur)
            _clear_hl_badges(step.start, step.dur)

            targets = [op.i]
            if op.j is not None and op.j != op.i:
                targets.append(op.j)
            for slot_idx in targets:
                card_id = slot_owner[slot_idx]
                comp_rec: dict[str, Any] = {
                    "start": step.start,
                    "dur": step.dur,
                    "hide_at": None,
                    "hide_dur": 0.0,
                }
                cell_compares[card_id].append(comp_rec)
                active_compares.append((card_id, comp_rec))

            if op.label:
                target = coords[op.i]
                cx, y = float(target["cx"]), float(target["y"])
                bdur, bease = _css_ease(step.dur, "var(--spring)")
                highlight_badges.append(
                    {
                        "slot": op.i,
                        "label": op.label,
                        "cx": cx,
                        "top": max(0.0, y - 32.0),
                        "chip_shift": _chip_shift(cx, op.label, board_w, 15),
                        "start": step.start,
                        "dur": bdur,
                        "ease": bease,
                        "hide_at": None,
                        "hide_dur": 0.0,
                    }
                )

        elif op.op == "swap":
            assert op.j is not None
            _clear_hl_badges(step.start, step.dur)
            active_cids = {cid for cid, comp in active_compares if comp["hide_at"] is None}
            swap_cids = {slot_owner[op.i], slot_owner[op.j]}
            if active_cids and active_cids != swap_cids:
                _clear_compares(step.start, step.dur)
            if op.i != op.j:
                ci, cj = coords[op.i], coords[op.j]
                if (float(ci["x"]), op.i) < (float(cj["x"]), op.j):
                    left_slot, right_slot = op.i, op.j
                else:
                    left_slot, right_slot = op.j, op.i

                left_card = slot_owner[left_slot]
                right_card = slot_owner[right_slot]

                lx0, ly0 = card_pos[left_card]
                lx1 = float(coords[right_slot]["x"]) - float(coords[left_card]["x"])
                ly1 = float(coords[right_slot]["y"]) - float(coords[left_card]["y"])

                rx0, ry0 = card_pos[right_card]
                rx1 = float(coords[left_slot]["x"]) - float(coords[right_card]["x"])
                ry1 = float(coords[left_slot]["y"]) - float(coords[right_card]["y"])

                kf_l = f"as-arc-{prefix}-{k}-L"
                kf_r = f"as-arc-{prefix}-{k}-R"
                swap_keyframes.append(
                    _swap_keyframe(kf_l, lx0, ly0, lx1, ly1, -_SWAP_APEX, z_during=4)
                )
                swap_keyframes.append(
                    _swap_keyframe(kf_r, rx0, ry0, rx1, ry1, _SWAP_APEX, z_during=2)
                )

                if step.dur <= 0.001:
                    anim_l = f"{kf_l} 0.001s steps(1, start) {step.start:.4f}s forwards"
                    anim_r = f"{kf_r} 0.001s steps(1, start) {step.start:.4f}s forwards"
                else:
                    anim_l = f"{kf_l} {step.dur:.4f}s linear {step.start:.4f}s forwards"
                    anim_r = f"{kf_r} {step.dur:.4f}s linear {step.start:.4f}s forwards"

                card_moves[left_card].append(anim_l)
                card_moves[right_card].append(anim_r)
                card_pos[left_card] = (lx1, ly1)
                card_pos[right_card] = (rx1, ry1)
                slot_owner[left_slot], slot_owner[right_slot] = right_card, left_card
                cur_vals[op.i], cur_vals[op.j] = cur_vals[op.j], cur_vals[op.i]

        elif op.op == "set":
            assert op.value is not None
            _clear_compares(step.start, step.dur)
            _clear_hl_badges(step.start, step.dur)
            card_id = slot_owner[op.i]
            if step.dur <= 0.001:
                t_change, out_dur, in_dur = step.start, 0.0, 0.0
            else:
                t_change = step.start + step.dur * 0.22
                out_dur = step.dur * 0.36
                in_dur = step.dur * 0.78
            versions[card_id][-1]["hide_at"] = t_change
            versions[card_id][-1]["hide_dur"] = out_dur
            versions[card_id].append(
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
            cell_flashes[card_id].append(f"b-warn-flash {fdur:.4f}s {fease} {step.start:.4f}s both")

        step_states.append(list(cur_vals))

    for hb in highlight_badges:
        anim = f"pop {hb['dur']:.4f}s {hb['ease']} {hb['start']:.4f}s both"
        if hb["hide_at"] is not None:
            hdur, hease = _css_ease(hb["hide_dur"], "ease-out")
            anim += f", b-val-out {hdur:.4f}s {hease} {hb['hide_at']:.4f}s forwards"
        hb["anim"] = anim

    # Build final pointer chips and green target rings with CSS animations.
    pointers: list[dict[str, Any]] = []
    pointer_rings: list[dict[str, Any]] = []
    for track in pointer_tracks.values():
        for seg in track:
            if seg["moved"]:
                gdur, gease = _css_ease(seg["dur"])
                chip_anim = (
                    f"b-caret-on 0.001s steps(1, start) {seg['start']:.4f}s both, "
                    f"b-ptr-glide {gdur:.4f}s {gease} {seg['start']:.4f}s both"
                )
            else:
                pdur, pease = _css_ease(seg["dur"], "var(--spring)")
                chip_anim = f"pop {pdur:.4f}s {pease} {seg['start']:.4f}s both"
            rdur, rease = _css_ease(seg["dur"])
            ring_anim = f"fadeIn {rdur:.4f}s {rease} {seg['start']:.4f}s both"
            if seg["hide_at"] is not None:
                chip_anim += f", b-caret-off 0.001s steps(1, start) {seg['hide_at']:.4f}s forwards"
                ring_anim += f", b-caret-off 0.14s ease-out {seg['hide_at']:.4f}s forwards"
            pointers.append({**seg, "anim": chip_anim})
            pointer_rings.append({"x": seg["x"], "y": seg["y"], "anim": ring_anim})

    enter_dur, enter_ease = _css_ease(min(0.34, max(0.14, duration * 0.10)))
    heading_anim = ""
    if step_heading is not None:
        hdur, hease = _css_ease(step_heading.dur)
        heading_anim = f"rise {hdur:.4f}s {hease} {step_heading.start:.4f}s both"

    slots: list[dict[str, Any]] = [
        {"index": idx, "x": coords[idx]["x"], "y": float(coords[idx]["y"]) + cell_h + 4.0}
        for idx in range(n)
    ]

    cells: list[dict[str, Any]] = []
    for idx in range(n):
        c = coords[idx]
        cell_versions = [
            {"text": v["text"], "kind": v["kind"], "anim": _version_anim(v)} for v in versions[idx]
        ]
        compare_entries: list[dict[str, Any]] = []
        for comp in cell_compares[idx]:
            cdur, cease = _css_ease(comp["dur"])
            anim = f"fadeIn {cdur:.4f}s {cease} {comp['start']:.4f}s both"
            if comp["hide_at"] is not None:
                hdur, hease = _css_ease(comp["hide_dur"], "ease-out")
                anim += f", b-caret-off {hdur:.4f}s {hease} {comp['hide_at']:.4f}s forwards"
            compare_entries.append(
                {
                    "start": comp["start"],
                    "dur": comp["dur"],
                    "hide_at": comp["hide_at"],
                    "hide_dur": comp["hide_dur"],
                    "anim": anim,
                }
            )
        cells.append(
            {
                "index": idx,
                "x": c["x"],
                "y": c["y"],
                "versions": cell_versions,
                "compares": compare_entries,
                "flashes": cell_flashes[idx],
                "move_anim": ", ".join(card_moves[idx]),
            }
        )

    return {
        "title": params.title,
        "tagline": params.tagline,
        "title_size": title_size,
        "tagline_size": tagline_size,
        "step_heading": step_heading,
        "heading_anim": heading_anim,
        "card_anim": f"rise {enter_dur:.4f}s {enter_ease} {start:.4f}s both",
        "dense": dense,
        "slots": slots,
        "cells": cells,
        "pointers": pointers,
        "pointer_rings": pointer_rings,
        "highlight_badges": highlight_badges,
        "swap_css": "\n".join(swap_keyframes),
        "board_w": board_w,
        "board_h": int(geom["board_h"]),
        "cell_w": int(geom["cell_w"]),
        "cell_h": cell_h,
        "val_font": int(geom["val_font"]),
        "final_values": list(cur_vals),
        "step_states": step_states,
        "steps": all_steps,
    }


KINDS: dict[str, KindSpec] = {
    "code_reveal": KindSpec("kinds/code_reveal.html.j2", plan_code_reveal),
    "terminal": KindSpec("kinds/terminal.html.j2", plan_terminal),
    "array_steps": KindSpec("kinds/array_steps.html.j2", plan_array_steps),
}
