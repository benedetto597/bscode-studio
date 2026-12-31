"""Art publishing cadence: rhythm persistence, next free slot, and lateness."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from bscode_studio.publish.token_store import load_json, save_json_atomic

MIN_LEAD = timedelta(hours=1)
LATE_AFTER = timedelta(hours=3)
_RHYTHM_FILENAME = "art_rhythm.json"
_TIME_RE = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])")


@dataclass(frozen=True)
class Rhythm:
    """Weekly posting cadence in local time (Monday = 0, 24-hour HH:MM)."""

    days: tuple[int, ...] = (6, 1, 3)
    time: str = "19:00"

    def __post_init__(self) -> None:
        if not self.days:
            raise ValueError("Elige al menos un día")
        if any(isinstance(d, bool) or not isinstance(d, int) or not 0 <= d <= 6 for d in self.days):
            raise ValueError("Los días deben estar entre 0 y 6")
        if not isinstance(self.time, str) or not _TIME_RE.fullmatch(self.time):
            raise ValueError("La hora debe tener el formato HH:MM (00:00 a 23:59)")


def load_rhythm(data_dir: Path, key: str) -> Rhythm:
    """Return the saved rhythm for `key`, or the default when missing or damaged."""
    data = load_json(data_dir / _RHYTHM_FILENAME)
    if data is None:
        return Rhythm()
    entry = data.get(key)
    if not isinstance(entry, dict):
        return Rhythm()
    raw_days = entry.get("days")
    raw_time = entry.get("time")
    if not isinstance(raw_days, list) or not isinstance(raw_time, str):
        return Rhythm()
    try:
        return Rhythm(days=tuple(raw_days), time=raw_time)
    except ValueError:
        return Rhythm()


def save_rhythm(data_dir: Path, key: str, rhythm: Rhythm) -> None:
    """Persist `rhythm` under `key` in `art_rhythm.json`, keeping other accounts."""
    path = data_dir / _RHYTHM_FILENAME
    data_dir.mkdir(parents=True, exist_ok=True)
    data = dict(load_json(path) or {})
    data[key] = {"days": list(rhythm.days), "time": rhythm.time}
    save_json_atomic(path, data)


def next_free(now: datetime, taken: set[date], rhythm: Rhythm, tz: ZoneInfo) -> datetime:
    """First local slot in `rhythm` not in `taken` and at least `MIN_LEAD` after `now`."""
    earliest = now.astimezone(UTC) + MIN_LEAD
    allowed = set(rhythm.days)
    hour, minute = (int(part) for part in rhythm.time.split(":"))
    day = now.astimezone(tz).date()
    while True:
        if day.weekday() in allowed and day not in taken:
            slot = datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz).astimezone(UTC)
            if slot >= earliest:
                return slot
        day += timedelta(days=1)


def is_late(scheduled_at: datetime, now: datetime) -> bool:
    """Whether `now` is more than `LATE_AFTER` past `scheduled_at`."""
    return now - scheduled_at > LATE_AFTER
