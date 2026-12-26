"""Beat kinds group C: stat, compare, list.

Each kind is a template under ``templates/kinds/`` plus a ``plan`` function; styles go in
``static/kinds/kinds_c.css``. Register every kind in ``KINDS``.
"""

from __future__ import annotations

import math
import unicodedata
from collections.abc import Sequence
from typing import Any

from bscode_studio.render.html.art import resting
from bscode_studio.render.html.kind_spec import KindSpec
from bscode_studio.render.html.schedule import StepSpec, schedule
from bscode_studio.render.html.textwidth import display_width
from bscode_studio.storyboard.schema import (
    Beat,
    CompareParams,
    CompareRow,
    ListParams,
    StatParams,
)
from bscode_studio.voice.transcribe import Word

_WARN_TAG_TERMS = frozenset(
    {
        "alerta",
        "alto",
        "bug",
        "cuidado",
        "critico",
        "error",
        "evitar",
        "falla",
        "fallo",
        "lento",
        "mal",
        "no",
        "nunca",
        "obligatorio",
        "peligro",
        "riesgo",
        "trampa",
        "warn",
    }
)


def _count_decimals(value: float) -> int:
    """Significant fractional digits in ``value``, capped at 2."""
    rounded = round(value, 2)
    if rounded == int(rounded):
        return 0
    frac = f"{rounded:.2f}".split(".")[1].rstrip("0")
    return len(frac)


def _format_target(value: float, decimals: int) -> str:
    """Plain decimal string for ``data-to`` (never scientific notation)."""
    if decimals == 0:
        return str(round(value))
    return f"{value:.{decimals}f}"


def _formatted_num_len(value: float, decimals: int) -> int:
    """Character length of ``value`` formatted with Spanish separators (e.g. ``976.919``)."""
    sign = 1 if value < 0 else 0
    abs_val = abs(value)
    int_part = round(abs_val) if decimals == 0 else int(abs_val)
    int_str = f"{int_part:,}".replace(",", ".")
    return sign + len(int_str) + (1 + decimals if decimals > 0 else 0)


def _parse_cell(text: str) -> dict[str, Any]:
    """Classify a compare cell by its leading ✓ / ✗ marker."""
    stripped = text.lstrip()
    if stripped.startswith("✓"):
        rest = stripped[1:].lstrip()
        return {"tone": "ok", "mark": "✓", "text": rest, "solo": not rest}
    if stripped.startswith("✗"):
        rest = stripped[1:].lstrip()
        return {"tone": "warn", "mark": "✗", "text": rest, "solo": not rest}
    return {"tone": "neutral", "mark": "", "text": text, "solo": False}


def _winner_side(rows: Sequence[CompareRow]) -> str | None:
    """Column with strictly more ✓ cells, or ``None`` on a tie / zero checks."""
    left_ok = sum(1 for r in rows if r.left.lstrip().startswith("✓"))
    right_ok = sum(1 for r in rows if r.right.lstrip().startswith("✓"))
    if left_ok > right_ok:
        return "left"
    if right_ok > left_ok:
        return "right"
    return None


def _tag_tone(tag: str) -> str:
    """Choose ``warn`` or ``ok`` (accent-2) tint for a list item tag."""
    folded = unicodedata.normalize("NFKD", tag.casefold())
    plain = "".join(ch for ch in folded if not unicodedata.combining(ch)).strip()
    if plain.startswith(("✗", "!")):
        return "warn"
    tokens = {tok.strip(".,:;!?()[]") for tok in plain.split()}
    return "warn" if tokens & _WARN_TAG_TERMS else "ok"


def plan_stat(
    beat: Beat,
    start: float,
    duration: float,
    fps: int,
    words: Sequence[Word] | None = None,
) -> dict[str, Any]:
    """Plan stacked stat cards with count-ups and optional glowing progress bars."""
    params = beat.typed_params
    assert isinstance(params, StatParams)
    specs = [StepSpec(weight=1.0, max_anim=1.35, anchor=item.label) for item in params.items]
    steps = schedule(specs, start, duration, fps, words)

    count = len(params.items)
    base_num = 98 if count == 1 else (76 if count == 2 else 58)
    inner_w = 410 if count == 1 else (418 if count == 2 else 426)

    art_size = 104 if count == 1 else (88 if count == 2 else 60)

    planned: list[dict[str, Any]] = []
    for item, step in zip(params.items, steps, strict=True):
        decimals = _count_decimals(item.value)
        fmt_len = max(_formatted_num_len(item.value, decimals), 1)
        num_size = max(
            36,
            min(
                base_num,
                math.floor((inner_w - (art_size + 16 if item.art else 0)) / (0.62 * fmt_len)),
            ),
        )
        card_dur = min(0.38, step.dur)
        count_delay = min(0.10, step.dur * 0.2)
        count_start = step.start + count_delay
        count_dur = max(0.0, step.dur - count_delay)
        planned.append(
            {
                "art": resting(item.art),
                "art_size": art_size,
                "to": _format_target(item.value, decimals),
                "decimals": decimals,
                "num_size": num_size,
                "unit": item.unit,
                "label": item.label,
                "bar": item.bar,
                "bar_pct": round(item.bar * 100.0, 2) if item.bar is not None else None,
                "card_start": step.start,
                "card_dur": card_dur,
                "count_start": count_start,
                "count_dur": count_dur,
            }
        )
    return {"cards": planned, "count": count, "steps": steps}


def plan_compare(
    beat: Beat,
    start: float,
    duration: float,
    fps: int,
    words: Sequence[Word] | None = None,
) -> dict[str, Any]:
    """Plan an A vs B comparison table with ✓/✗ tinting and final winner glow."""
    params = beat.typed_params
    assert isinstance(params, CompareParams)
    winner = _winner_side(params.rows)
    specs: list[StepSpec] = [StepSpec(weight=1.0, max_anim=0.55)]
    specs.extend(StepSpec(weight=1.0, max_anim=0.45, anchor=row.label) for row in params.rows)
    if winner is not None:
        specs.append(StepSpec(weight=0.7, max_anim=0.45))

    steps = schedule(specs, start, duration, fps, words)
    header_step = steps[0]
    row_steps = steps[1 : 1 + len(params.rows)]
    winner_step = steps[-1] if winner is not None else None

    planned_rows = [
        {
            "label": row.label,
            "left": _parse_cell(row.left),
            "right": _parse_cell(row.right),
            "step": step,
        }
        for row, step in zip(params.rows, row_steps, strict=True)
    ]
    n_rows = len(planned_rows)
    dense = n_rows >= 5
    max_head = max(display_width(params.left), display_width(params.right), 1)
    head_max = 28 if n_rows <= 3 else (26 if n_rows == 4 else 24)
    head_size = max(22, min(head_max, math.floor(196 / (0.55 * max_head))))

    text_widths = [
        display_width(cell["text"]) + (2 if cell["mark"] else 0)
        for row in planned_rows
        for cell in (row["left"], row["right"])
        if cell["text"]
    ]
    max_cell = max(text_widths, default=1)
    cell_max = 26 if n_rows <= 3 else (24 if n_rows == 4 else 21)
    cell_size = max(20, min(cell_max, math.floor(210 / (0.56 * max_cell))))

    return {
        "left": params.left,
        "right": params.right,
        "rows": planned_rows,
        "dense": dense,
        "head_size": head_size,
        "cell_size": cell_size,
        "winner": winner,
        "header_step": header_step,
        "winner_step": winner_step,
        "steps": steps,
    }


def plan_list(
    beat: Beat,
    start: float,
    duration: float,
    fps: int,
    words: Sequence[Word] | None = None,
) -> dict[str, Any]:
    """Plan a numbered ranking/recap list on the CSS-3D perspective floor."""
    params = beat.typed_params
    assert isinstance(params, ListParams)
    specs: list[StepSpec] = [StepSpec(weight=0.8, max_anim=0.45)]
    specs.extend(StepSpec(weight=1.0, max_anim=0.45, anchor=item.label) for item in params.items)
    steps = schedule(specs, start, duration, fps, words)

    planned_items = [
        {
            "num": f"{idx:02d}",
            "label": item.label,
            "tag": item.tag,
            "tag_tone": _tag_tone(item.tag) if item.tag else "",
            "step": step,
        }
        for idx, (item, step) in enumerate(zip(params.items, steps[1:], strict=True), start=1)
    ]
    n_items = len(planned_items)
    title_max = 40 if n_items <= 3 else (36 if n_items == 4 else 34)
    title_size = max(
        30, min(title_max, math.floor(468 / (0.56 * max(display_width(params.title), 1))))
    )
    return {
        "title": params.title,
        "title_size": title_size,
        "title_step": steps[0],
        "entries": planned_items,
        "count": n_items,
        "dense": n_items >= 5,
        "steps": steps,
    }


KINDS: dict[str, KindSpec] = {
    "stat": KindSpec("kinds/stat.html.j2", plan_stat),
    "compare": KindSpec("kinds/compare.html.j2", plan_compare),
    "list": KindSpec("kinds/list.html.j2", plan_list),
}
