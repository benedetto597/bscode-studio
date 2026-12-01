"""Shared atomic JSON store for OAuth tokens. Contents are never logged."""

from __future__ import annotations

import contextlib
import json
import os
import uuid
from pathlib import Path


def save_json_atomic(path: Path, data: dict) -> None:
    """Atomic write: temp file in the same dir (0600 where supported), then os.replace."""
    payload = json.dumps(data)  # before touching disk: a failure leaves the old file intact
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            fh = os.fdopen(fd, "w", encoding="utf-8")
        except BaseException:
            os.close(fd)
            raise
        with fh:
            fh.write(payload)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise


def load_json(path: Path) -> dict | None:
    """Return the stored dict, or None if missing, unreadable or not a JSON object."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None
