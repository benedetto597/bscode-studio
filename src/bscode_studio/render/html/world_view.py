"""A 3D world or a mural inside the video: the canvas behind everything and the headline over it."""

from __future__ import annotations

import math
import re
import shutil
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

from bscode_studio.flat.schema import Mural
from bscode_studio.render.html.schedule import StepSpec, schedule
from bscode_studio.render.html.textwidth import sans_em
from bscode_studio.storyboard.schema import Beat, KeywordParams, StatParams, TitleCardParams
from bscode_studio.voice.transcribe import Word
from bscode_studio.world.schema import World

WORLD_TEMPLATE = "world_beat.html.j2"
FILES = ("three.min.js", "world.js", "LICENSE-three.txt")
FOLDER = "world"
_TOP = 128  # under the section pill
_FLOOR = 640  # over the captions
_WIDE = 468
_LINE = 1.1
_STAT_PX = 74


@dataclass(frozen=True)
class WorldView:
    """``beats``: scenes that are only the world and a headline; the rest go over it, dimmed.
    ``samples`` renders are averaged in every frame, at ``scale`` times 540 x 960."""

    world: World
    beats: frozenset[str] = field(default_factory=frozenset)
    samples: int = 12
    scale: float = 1.0


@dataclass(frozen=True)
class FlatView:
    """A mural, and the scenes that are only it and a headline."""

    mural: Mural
    beats: frozenset[str] = field(default_factory=frozenset)
    scale: float = 1.0


def stage_world(root: Path) -> None:
    """Copy the scripts the document loads next to it."""
    folder = root / FOLDER
    folder.mkdir(exist_ok=True)
    static = resources.files("bscode_studio.render.html").joinpath("static", "world")
    for name in FILES:
        with resources.as_file(static.joinpath(name)) as src:
            shutil.copy2(src, folder / name)


def _token(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text.casefold())
    return re.sub(r"[^0-9a-z]", "", "".join(c for c in folded if not unicodedata.combining(c)))


def _lines(words: Sequence[str], px: int) -> int:
    """Lines the words take at ``px``, broken as the browser does."""
    lines, used = 1, 0.0
    for word in words:
        w = sans_em(word) * px
        if used and used + 0.27 * px + w > _WIDE:
            lines, used = lines + 1, w
        else:
            used += (0.27 * px if used else 0) + w
    return lines


def _fit(words: Sequence[str], sizes: range, max_lines: int) -> tuple[int, int]:
    """The largest size whose words fit the width and the number of lines."""
    for px in sizes:
        if max(sans_em(w) for w in words) * px <= _WIDE and _lines(words, px) <= max_lines:
            return px, _lines(words, px)
    return sizes[-1], _lines(words, sizes[-1])


def plan_headline(
    beat: Beat, start: float, duration: float, fps: int, words: Sequence[Word] | None = None
) -> dict[str, Any]:
    """The text of a world scene. ``free`` is the part of the frame the world has for itself."""
    params = beat.typed_params
    hook = isinstance(params, TitleCardParams)
    text = params.text if isinstance(params, TitleCardParams) else beat.on_screen_text
    keys: set[str] = set()
    if isinstance(params, TitleCardParams):
        keys = {_token(t) for e in params.emphasis for t in e.split()}
    elif isinstance(params, KeywordParams):
        keys = {_token(t) for t in params.word.split()}
    tokens = text.split() or [beat.on_screen_text or "·"]
    px, lines = _fit(tokens, range(64, 33, -2) if hook else range(46, 27, -2), 3 if hook else 2)

    opening = start <= 0
    shown = [
        {
            "text": tok,
            "key": _token(tok) in keys and _token(tok) != "",
            "at": start if opening else start + 0.08 + 0.045 * i,
        }
        for i, tok in enumerate(tokens)
    ]
    bottom = _TOP + lines * px * _LINE
    stats: list[dict[str, Any]] = []
    if isinstance(params, StatParams):
        specs = [StepSpec(weight=1.0, max_anim=1.1) for _ in params.items]
        for item, step in zip(
            params.items, schedule(specs, start, duration, fps, words), strict=True
        ):
            decimals = 0 if float(item.value).is_integer() else 1
            stats.append(
                {"to": item.value, "unit": item.unit, "label": item.label, "decimals": decimals,
                 "start": step.start, "dur": max(step.dur, 1 / fps)}
            )  # fmt: skip
        bottom += 12 + _STAT_PX + 26
    stat_px = min(_STAT_PX, *(_stat_px(s, len(stats)) for s in stats)) if stats else 0
    return {
        "hook": hook,
        "opening": opening,
        "words": shown,
        "px": px,
        "stats": stats,
        "stat_px": stat_px,
        "free": [round(bottom + 26), _FLOOR],
    }


def _stat_px(stat: dict[str, Any], n: int) -> int:
    room = (_WIDE - 18 * (n - 1)) / n
    digits = f"{stat['to']:,.{stat['decimals']}f}{stat['unit']}"
    return math.floor(room / max(1.0, sans_em(digits)))
