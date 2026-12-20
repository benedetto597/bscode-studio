"""``KindSpec``: how one beat kind is planned and rendered."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from bscode_studio.storyboard.schema import Beat
from bscode_studio.voice.transcribe import Word

PlanFn = Callable[[Beat, float, float, int, Sequence[Word] | None], dict[str, Any]]


@dataclass(frozen=True)
class KindSpec:
    template: str
    plan: PlanFn
