"""Claude writes the world of a video, looks at its frames and corrects it once."""

from __future__ import annotations

import logging
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from bscode_studio.storyboard.schema import Beat, Storyboard
from bscode_studio.visuals.spec import WORLD_KINDS, VisualError
from bscode_studio.world.kit import check_world, tidy
from bscode_studio.world.schema import World
from bscode_studio.world.stills import WorldStills

log = logging.getLogger(__name__)

# A different picture of the same scene, when nobody says how it should change.
ANOTHER = "show it in a clearly different way: other things, other actions or another angle"
ADDED = "Show what its narration says with the things of this world, or with new ones."

Check = Callable[[World], list[str]]
Keep = Callable[[World, WorldStills], None]


class WorldAuthor(Protocol):
    def write_world(self, sb: Storyboard, beats: list[Beat], check: Check) -> World: ...

    def review_world(
        self,
        sb: Storyboard,
        beats: list[Beat],
        world: World,
        sheet: bytes,
        check: Check,
        problems: list[str],
        request: str | None = None,
    ) -> World | None: ...


class Photographer(Protocol):
    def shoot(self, world: World, sb: Storyboard, folder: Path) -> WorldStills: ...


def world_beats(sb: Storyboard) -> list[Beat]:
    """The scenes that the world can carry alone."""
    return [b for b in sb.beats if b.kind in WORLD_KINDS]


@dataclass
class WorldMaker:
    photographer: Photographer

    def make(
        self, author: WorldAuthor, sb: Storyboard, keep: Keep, beats: list[Beat] | None = None
    ) -> None:
        """``keep`` gets the final world while its stills still exist. ``beats``: the scenes that
        are the world; None = all it can carry."""
        beats = world_beats(sb) if beats is None else beats
        if not beats:
            raise VisualError("Este guion no tiene escenas para una maqueta.")
        with tempfile.TemporaryDirectory(prefix="bscode-world-", ignore_cleanup_errors=True) as tmp:
            world = tidy(self._ask(lambda: author.write_world(sb, beats, _checker(beats))))
            stills = self._shoot(world, sb, Path(tmp) / "first")
            try:
                better = self._look(author, sb, beats, world, stills, None)
                if better is not None:
                    again = self._shoot(better, sb, Path(tmp) / "second")
                    if len(again.problems) <= len(stills.problems):
                        world, stills = better, again
            except VisualError:  # the first one can already be shown
                log.warning("the world stays as it was first written")
            keep(world, stills)

    def change(
        self,
        author: WorldAuthor,
        sb: Storyboard,
        world: World,
        beat_id: str,
        request: str,
        keep: Keep,
        beats: list[Beat] | None = None,
    ) -> None:
        """The same world with one scene changed as asked, or added if it had no shot."""
        beats = world_beats(sb) if beats is None else beats
        wish = f"in scene {beat_id}, {request.strip() or ANOTHER}. Leave the other scenes alone."
        if beat_id not in {s.beat_id for s in world.shots}:
            wish = f"scene {beat_id} has no shot yet: add one. {request.strip() or ADDED}"
        with tempfile.TemporaryDirectory(prefix="bscode-world-", ignore_cleanup_errors=True) as tmp:
            stills = self._shoot(world, sb, Path(tmp) / "before")
            better = self._look(author, sb, beats, world, stills, wish)
            if better is None:
                raise VisualError("Claude no cambió la escena. Prueba con otra indicación.")
            keep(better, self._shoot(better, sb, Path(tmp) / "after"))

    def _look(
        self,
        author: WorldAuthor,
        sb: Storyboard,
        beats: list[Beat],
        world: World,
        stills: WorldStills,
        wish: str | None,
    ) -> World | None:
        sheet, check = stills.sheet.read_bytes(), _checker(beats)
        better = self._ask(
            lambda: author.review_world(
                sb, beats, world, sheet, check, stills.problems, request=wish
            )
        )
        return None if better is None else tidy(better)

    def _ask(self, call: Callable[[], World | None]) -> World | None:
        try:
            return call()
        except Exception as exc:  # whatever fails, the draft goes on without the world
            log.warning("claude could not make the world: %s", str(exc)[:300])
            raise VisualError("Claude no pudo escribir la maqueta.") from exc

    def _shoot(self, world: World, sb: Storyboard, folder: Path) -> WorldStills:
        folder.mkdir(parents=True, exist_ok=True)
        try:
            return self.photographer.shoot(world, sb, folder)
        except Exception as exc:
            log.warning("the world could not be drawn: %s", str(exc)[:300])
            raise VisualError("La maqueta no se pudo dibujar.") from exc


def _checker(beats: list[Beat]) -> Check:
    ids = [b.id for b in beats]
    return lambda world: check_world(world, ids)
