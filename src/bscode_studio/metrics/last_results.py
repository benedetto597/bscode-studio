"""Last metrics collection outcome per account, stored in ``data_dir/metrics_status.json``."""

from __future__ import annotations

import threading
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from bscode_studio.publish.token_store import load_json, save_json_atomic

STATUS_FILE = "metrics_status.json"
DETAIL_LIMIT = 300
_LOCK = threading.Lock()


class _ResultLike(Protocol):
    @property
    def key(self) -> str: ...

    @property
    def status(self) -> str: ...

    @property
    def detail(self) -> str: ...


@dataclass(frozen=True)
class LastResult:
    at: datetime
    status: str
    detail: str


def _parse_dt(raw: object) -> datetime | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)


def _read_locked(path: Path) -> dict[str, LastResult]:
    raw = load_json(path)
    if not raw:
        return {}
    out: dict[str, LastResult] = {}
    for key, entry in raw.items():
        if not isinstance(key, str) or not key or not isinstance(entry, dict):
            continue
        at = _parse_dt(entry.get("at"))
        status = entry.get("status")
        detail = entry.get("detail", "")
        if at is None or not isinstance(status, str) or not status or not isinstance(detail, str):
            continue
        out[key] = LastResult(at=at, status=status, detail=detail)
    return out


def load_results(data_dir: Path) -> dict[str, LastResult]:
    """Return the last known result per account; missing or damaged files give ``{}``."""
    with _LOCK:
        return _read_locked(data_dir / STATUS_FILE)


def save_results(data_dir: Path, results: Sequence[_ResultLike], now: datetime) -> None:
    """Merge ``results`` by account key into ``metrics_status.json`` atomically."""
    if not results:
        return
    when = now.astimezone(UTC) if now.tzinfo else now.replace(tzinfo=UTC)
    path = data_dir / STATUS_FILE
    with _LOCK:
        stored = {
            key: {"at": item.at.isoformat(), "status": item.status, "detail": item.detail}
            for key, item in _read_locked(path).items()
        }
        for res in results:
            stored[res.key] = {
                "at": when.isoformat(),
                "status": res.status,
                "detail": (res.detail or "")[:DETAIL_LIMIT],
            }
        data_dir.mkdir(parents=True, exist_ok=True)
        save_json_atomic(path, stored)
