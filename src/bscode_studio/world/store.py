"""The world of one draft on disk: ``world.json`` in its media folder."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from pydantic import ValidationError

from bscode_studio.world.canvas import SPACE, Canvas, canvas_of
from bscode_studio.world.kit import load_kit
from bscode_studio.world.schema import Scenery, World

log = logging.getLogger(__name__)

WORLD_JSON = SPACE.file


def load_world(mdir: Path, canvas: Canvas = SPACE) -> Scenery | None:
    """None when the draft has no scenery for ``canvas``, or when it can no longer be drawn."""
    path = Path(mdir) / canvas.file
    try:
        scenery = canvas.model.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValidationError, ValueError) as exc:
        log.warning("ignoring unreadable %s: %s", path, type(exc).__name__)
        return None
    if isinstance(scenery, World) and any(
        t.model is not None and t.model not in load_kit() for t in scenery.things
    ):
        log.warning("ignoring %s: it uses a model that no longer exists", path)
        return None
    return scenery


def save_world(mdir: Path, scenery: Scenery) -> None:
    mdir = Path(mdir)
    mdir.mkdir(parents=True, exist_ok=True)
    name = canvas_of(scenery).file
    part = mdir / f"{name}.part"
    raw = scenery.model_dump(mode="json", exclude_none=True, exclude_defaults=True)
    part.write_text(json.dumps(raw, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(part, mdir / name)


def drop_world(mdir: Path, canvas: Canvas = SPACE) -> None:
    (Path(mdir) / canvas.file).unlink(missing_ok=True)
