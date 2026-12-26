"""Google AI plan (Pro vs Plus) and per-draft visual limits."""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from enum import StrEnum
from pathlib import Path

from bscode_studio.visuals.spec import Engine

log = logging.getLogger(__name__)

PLAN_FILE = "google_plan.json"
MAX_PIECES = 3
_LOCK = threading.Lock()


class GooglePlan(StrEnum):
    pro = "pro"
    plus = "plus"


def _plan_path(data_dir: Path) -> Path:
    return Path(data_dir) / PLAN_FILE


def load_plan(data_dir: Path) -> GooglePlan:
    """Return the saved plan; a missing or unreadable file defaults to Pro."""
    path = _plan_path(data_dir)
    with _LOCK:  # Windows cannot replace a file while another thread is reading it
        if not path.exists():
            return GooglePlan.pro
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            log.warning("ignoring unreadable %s: %s", path, type(exc).__name__)
            return GooglePlan.pro
    if not isinstance(raw, dict):
        log.warning("ignoring malformed %s: expected a JSON object", path)
        return GooglePlan.pro
    value = raw.get("plan")
    if not isinstance(value, str):
        log.warning("ignoring malformed %s: missing plan", path)
        return GooglePlan.pro
    try:
        return GooglePlan(value)
    except ValueError:
        log.warning("ignoring unknown plan in %s: %r", path, value)
        return GooglePlan.pro


def save_plan(data_dir: Path, plan: GooglePlan) -> None:
    """Persist ``plan`` atomically in ``data_dir/google_plan.json``."""
    plan = GooglePlan(plan)
    path = _plan_path(data_dir)
    payload = json.dumps({"plan": plan.value}, ensure_ascii=False)
    with _LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
            os.replace(tmp_path, path)
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise


def limits(plan: GooglePlan, engines: frozenset[Engine]) -> tuple[int, int]:
    """Return ``(pieces_per_draft, max_from_gemini)`` for ``plan`` and ``engines``."""
    if not engines:
        return (0, 0)
    if Engine.gemini not in engines:
        return (MAX_PIECES, 0)
    if plan is GooglePlan.pro:
        return (MAX_PIECES, MAX_PIECES)
    if Engine.huggingface in engines:
        return (MAX_PIECES, 1)
    return (1, 1)
