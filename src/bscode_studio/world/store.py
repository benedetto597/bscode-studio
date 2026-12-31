"""The world of one draft on disk: ``world.json`` in its media folder."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from pydantic import ValidationError

from bscode_studio.world.kit import load_kit
from bscode_studio.world.schema import World

log = logging.getLogger(__name__)

WORLD_JSON = "world.json"


def load_world(mdir: Path) -> World | None:
    """None when the draft has no world, or when it can no longer be drawn."""
    path = Path(mdir) / WORLD_JSON
    try:
        world = World.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValidationError, ValueError) as exc:
        log.warning("ignoring unreadable %s: %s", path, type(exc).__name__)
        return None
    if any(t.model is not None and t.model not in load_kit() for t in world.things):
        log.warning("ignoring %s: it uses a model that no longer exists", path)
        return None
    return world


def save_world(mdir: Path, world: World) -> None:
    mdir = Path(mdir)
    mdir.mkdir(parents=True, exist_ok=True)
    part = mdir / f"{WORLD_JSON}.part"
    raw = world.model_dump(mode="json", exclude_none=True, exclude_defaults=True)
    part.write_text(json.dumps(raw, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(part, mdir / WORLD_JSON)


def drop_world(mdir: Path) -> None:
    (Path(mdir) / WORLD_JSON).unlink(missing_ok=True)
