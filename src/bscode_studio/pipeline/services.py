"""Dependency bundle injected into every pipeline function (tests replace members)."""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import update
from sqlalchemy.orm import Session, sessionmaker

from bscode_studio.authoring.base import Author
from bscode_studio.brand import DEFAULT_BRAND_DIR, Brand
from bscode_studio.config import Settings
from bscode_studio.db.models import Draft
from bscode_studio.domain.enums import DraftState, Platform
from bscode_studio.examples.repo import ExamplesRepo
from bscode_studio.ideas.radar import RadarRepo
from bscode_studio.publish.base import Publisher
from bscode_studio.render.engine import RenderPreset, render_storyboard
from bscode_studio.render.html.probe import check_custom_fragment
from bscode_studio.storyboard.schema import Storyboard
from bscode_studio.thumbnail.render import render_thumbnail
from bscode_studio.visuals.make import VisualMaker
from bscode_studio.voice.transcribe import transcribe
from bscode_studio.world.make import WorldMaker

# Media layout: settings.media_dir/<draft_id>/<name>
STORYBOARD = "storyboard.json"
CUSTOM_CODE = "custom_code.json"
FOOTAGE = "footage.mp4"
PREVIEW = "preview.mp4"
VOICE_CLEAN = "voice_clean.wav"
ALIGNMENT = "alignment.json"
SILENT = "silent.mp4"
FINAL = "final.mp4"
BURN_ASS = "burn.ass"
THUMB = "thumb.png"
FRAME = "frame.png"
CAPTIONS = {
    "es": ("captions.es.srt", "captions.es.vtt"),
    "en": ("captions.en.srt", "captions.en.vtt"),
}
TERMINAL_REQUEST = "terminal_request.json"
# What a network added later and the draft page still need; the rest can be rebuilt or is done.
KEEP_AFTER_CLEANUP = (
    FINAL,
    THUMB,
    STORYBOARD,
    TERMINAL_REQUEST,
    *(name for names in CAPTIONS.values() for name in names),
)


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(kw_only=True)
class Services:
    settings: Settings
    session_factory: sessionmaker[Session]
    author: Author
    radar: RadarRepo
    publishers: dict[Platform, Publisher]
    examples: ExamplesRepo
    render: Callable[..., Path] = render_storyboard
    transcribe: Callable[..., list] = transcribe
    thumbnail: Callable[..., Path] = render_thumbnail
    # Accepts or refuses an LLM ``custom`` fragment (raises with the reasons).
    probe_custom: Callable[..., None] = check_custom_fragment
    # Draws the AI backdrops; None = no engine set up (tests)
    visual_maker: VisualMaker | None = None
    # Draws the 3D world that Claude writes; None = not set up (tests)
    world_maker: WorldMaker | None = None
    brand: Brand = field(default_factory=Brand)
    brand_dir: Path = DEFAULT_BRAND_DIR
    preview_preset: RenderPreset = RenderPreset.preview
    final_preset: RenderPreset = RenderPreset.final
    test_preset: RenderPreset = RenderPreset.test
    clock: Callable[[], datetime] = utc_now
    # Rebuilds one platform's publisher from the current settings and tokens (cli.build_services)
    publisher_factory: Callable[[Platform], Publisher] | None = None

    def refresh_publishers(self, *platforms: Platform) -> None:
        """Swap in freshly built publishers (e.g. right after an OAuth connect): the api/manual
        mode is decided again without restarting the panel. A no-op without a factory."""
        if self.publisher_factory is None:
            return
        for platform in platforms:
            if platform in self.publishers:
                self.publishers[platform] = self.publisher_factory(platform)

    def media_dir(self, draft_id: str) -> Path:
        return self.settings.media_dir / draft_id

    @property
    def enabled_platforms(self) -> set[Platform]:
        return set(self.publishers)


def load_storyboard(raw: str) -> Storyboard:
    return Storyboard.model_validate_json(raw)


def write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def clear_dir(path: Path, keep: Iterable[str] = ()) -> bool:
    """Delete everything under ``path`` except the named entries; True if anything was removed."""
    removed = False
    if not path.is_dir():
        return False
    for child in path.iterdir():
        if child.name in keep:
            continue
        if child.is_dir():
            shutil.rmtree(child, ignore_errors=True)
        else:
            child.unlink(missing_ok=True)
        removed = True
    return removed


def claim_draft(
    session: Session, draft_id: str, from_states: Iterable[DraftState], to: DraftState
) -> bool:
    """Atomic state change: True only for the caller whose UPDATE matched the row."""
    res = session.execute(
        update(Draft)
        .where(Draft.id == draft_id, Draft.state.in_(list(from_states)))
        .values(state=to, error=None)
    )
    session.commit()
    return res.rowcount == 1
