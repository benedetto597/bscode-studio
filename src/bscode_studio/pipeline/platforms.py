"""Active and paused publishing platforms stored in ``data_dir/paused_platforms.json``."""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from collections.abc import Iterable
from pathlib import Path

from sqlalchemy import select

from bscode_studio.db.models import Draft, Publication
from bscode_studio.domain.enums import DraftState, Platform, PubStatus
from bscode_studio.pipeline.services import Services

log = logging.getLogger(__name__)

PAUSED_FILE = "paused_platforms.json"
_LOCK = threading.Lock()


def _paused_path(svc: Services) -> Path:
    return svc.settings.data_dir / PAUSED_FILE


def _read_paused(path: Path) -> set[Platform]:
    if not path.exists():
        return set()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        log.warning("ignoring unreadable %s: %s", path, type(exc).__name__)
        return set()
    if not isinstance(raw, list):
        log.warning("ignoring malformed %s: expected a JSON list", path)
        return set()
    result: set[Platform] = set()
    for item in raw:
        if not isinstance(item, str):
            log.warning("ignoring invalid entry in %s: %r", path, item)
            continue
        try:
            result.add(Platform(item))
        except ValueError:
            log.warning("ignoring unknown platform in %s: %r", path, item)
    return result


def _write_paused(path: Path, platforms: Iterable[Platform]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(sorted(p.value for p in platforms), ensure_ascii=False)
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


def paused_platforms(svc: Services) -> frozenset[Platform]:
    """Enabled platforms currently paused; a missing or broken file pauses nothing."""
    with _LOCK:  # Windows cannot replace a file while another thread is reading it
        paused = _read_paused(_paused_path(svc))
    return frozenset(paused & set(svc.publishers))


def active_platforms(svc: Services) -> frozenset[Platform]:
    """Enabled platforms that are not paused."""
    return frozenset(svc.publishers) - paused_platforms(svc)


def _drafts_to_reresolve(svc: Services) -> list[str]:
    with svc.session_factory() as session:
        stmt = (
            select(Draft.id)
            .join(Publication, Publication.draft_id == Draft.id)
            .where(
                Draft.state == DraftState.ready_for_review,
                Publication.status != PubStatus.rejected,
            )
            .distinct()
        )
        return list(session.scalars(stmt))


def set_paused(svc: Services, platform: Platform, paused: bool) -> None:
    """Pause or resume one enabled platform (idempotent).

    Refuses unknown/disabled platforms and pausing the last active platform.
    After pausing, re-resolves ``ready_for_review`` drafts that already have a
    non-rejected publication so they can become ``approved``.
    """
    platform = Platform(platform)
    if platform not in svc.publishers:
        raise ValueError(f"platform {platform.value} is not enabled")
    path = _paused_path(svc)
    with _LOCK:
        current = _read_paused(path) & set(svc.publishers)
        updated = (current | {platform}) if paused else (current - {platform})
        if paused and not (set(svc.publishers) - updated):
            raise ValueError("cannot pause the last active platform")
        _write_paused(path, updated)
    if paused:
        from bscode_studio.pipeline.approval import resolve_draft

        for draft_id in _drafts_to_reresolve(svc):
            resolve_draft(svc, draft_id, allow_reject=False)
