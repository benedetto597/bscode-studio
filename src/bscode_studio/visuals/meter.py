"""What a draft costs: its time and the quota of each engine.

The one who starts the work opens a :func:`metered` block; whoever spends something reports it
with :func:`spend`, which does nothing outside of one."""

from __future__ import annotations

import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from typing import Any


@dataclass
class Cost:
    seconds: float = 0
    claude_calls: int = 0
    claude_in: int = 0  # tokens read, cached ones included
    claude_out: int = 0  # tokens written
    gemini_pictures: int = 0
    hf_pictures: int = 0
    hf_clips: int = 0

    def payload(self) -> dict[str, float | int]:
        return asdict(self) | {"seconds": round(self.seconds, 1)}


_OPEN: ContextVar[Cost | None] = ContextVar("bscode_cost", default=None)


@contextmanager
def metered() -> Iterator[Cost]:
    """Everything spent inside, also when it ends with an error."""
    cost, start = Cost(), time.monotonic()
    token = _OPEN.set(cost)
    try:
        yield cost
    finally:
        _OPEN.reset(token)
        cost.seconds = time.monotonic() - start


def spend(**amounts: int) -> None:
    cost = _OPEN.get()
    if cost is not None:
        for name, amount in amounts.items():
            setattr(cost, name, getattr(cost, name) + amount)


def spend_tokens(usage: Any) -> None:
    """``usage`` as the ``claude`` CLI reports it; anything else counts as a call."""
    usage = usage if isinstance(usage, Mapping) else {}

    def total(*names: str) -> int:
        return sum(v for n in names if type(v := usage.get(n)) is int)

    spend(
        claude_calls=1,
        claude_in=total("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"),
        claude_out=total("output_tokens"),
    )
