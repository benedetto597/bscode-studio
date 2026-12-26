"""Small helpers for files that the panel may be sending while they are made again."""

from __future__ import annotations

import os
import shutil
from pathlib import Path


def put_in_place(part: Path, out: Path) -> None:
    """Move ``part`` over ``out``.

    Windows refuses while anyone has ``out`` open, and a browser with the draft page open keeps
    its video open for as long as it likes. Writing over it is allowed, so that is the fallback:
    only that old player notices, and its page reloads when the job ends."""
    try:
        os.replace(part, out)
    except PermissionError:
        shutil.copyfile(part, out)
        Path(part).unlink(missing_ok=True)
