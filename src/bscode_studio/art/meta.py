"""Shared value objects and Meta Graph helpers for art publishing."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from bscode_studio.publish.base import PublishError
from bscode_studio.publish.meta_auth import MetaToken
from bscode_studio.publish.meta_graph import GraphClient

CLOCK_SKEW = timedelta(minutes=2)


@dataclass(frozen=True)
class ArtFile:
    """Single media file belonging to an art post."""

    asset_id: str
    kind: str  # photo | video
    path: Path
    alt_text: str = ""


@dataclass
class ArtJob:
    """Publishing inputs, persistent state dict, and clock for one art post."""

    files: list[ArtFile]
    caption: str
    cover_second: float
    state: dict
    save: Callable[[dict], None]
    now: Callable[[], datetime]  # aware UTC


def parse_timestamp(raw: object) -> datetime | None:
    """Parse an ISO-8601 timestamp (including Meta's ``+0000``) as aware UTC."""
    if not isinstance(raw, str) or not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _collapse(text: object) -> str:
    return " ".join(text.split()) if isinstance(text, str) else ""


def hide_photo(client: GraphClient, token: MetaToken, file: Path) -> str:
    """Upload an unpublished temporary photo to the Page and return its photo id."""
    resp = client.post_file(
        f"{token.page_id}/photos",
        file,
        data={"published": "false", "temporary": "true"},
    )
    return str(resp["id"])


def photo_link(client: GraphClient, photo_id: str) -> str:
    """Return the widest image URL for a hidden Page photo."""
    info = client.get(photo_id, fields="images")
    images = info.get("images")
    candidates = [
        img for img in (images if isinstance(images, list) else []) if isinstance(img, dict)
    ]
    candidates = [img for img in candidates if img.get("source")]
    if not candidates:
        raise PublishError("Meta no devolvió la URL de la foto temporal", retryable=True)
    widest = max(candidates, key=lambda img: int(img.get("width") or 0))
    return str(widest["source"])


def same_post(
    items: Iterable[dict],
    text_field: str,
    time_field: str,
    caption: str,
    since: datetime,
) -> dict | None:
    """Return the newest item matching ``caption`` and timestamp at or after ``since - 2 min``."""
    target = _collapse(caption)
    cutoff = since.astimezone(UTC) - CLOCK_SKEW
    best: dict | None = None
    best_time: datetime | None = None
    for item in items:
        if not isinstance(item, dict):
            continue
        if _collapse(item.get(text_field)) != target:
            continue
        when = parse_timestamp(item.get(time_field))
        if when is None or when < cutoff:
            continue
        if best_time is None or when > best_time:
            best = item
            best_time = when
    return best
