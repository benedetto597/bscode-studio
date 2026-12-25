"""Which snapshots to keep: the last days, then one per week, then one per month."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import datetime

DAILY, WEEKLY, MONTHLY = 7, 4, 6


def keep(
    stamps: Iterable[datetime],
    *,
    daily: int = DAILY,
    weekly: int = WEEKLY,
    monthly: int = MONTHLY,
) -> set[datetime]:
    """Newest snapshot of each of the last ``daily`` days, ``weekly`` weeks and ``monthly`` months.

    Periods count only when they have a snapshot, so a long time without backups never empties
    the disk: the newest one always stays.
    """
    newest_first = sorted(stamps, reverse=True)
    rules: tuple[tuple[int, Callable[[datetime], object]], ...] = (
        (daily, lambda d: d.date()),
        (weekly, lambda d: d.isocalendar()[:2]),
        (monthly, lambda d: (d.year, d.month)),
    )
    kept: set[datetime] = set()
    for limit, period_of in rules:
        seen: set[object] = set()
        for stamp in newest_first:
            period = period_of(stamp)
            if period in seen:
                continue
            if len(seen) == limit:
                break
            seen.add(period)
            kept.add(stamp)
    return kept
