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
from bscode_studio.world.canvas import SPACE, Canvas, canvas_of
from bscode_studio.world.schema import Scenery
from bscode_studio.world.stills import WorldStills

log = logging.getLogger(__name__)

# A different picture of the same scene, when nobody says how it should change.
ANOTHER = "show it in a clearly different way: other things, other actions or another angle"
ADDED = "Show what its narration says with the things of this world, or with new ones."

Check = Callable[[Scenery], list[str]]
Keep = Callable[[Scenery, WorldStills], None]


class WorldAuthor(Protocol):
    def write_world(
        self,
        sb: Storyboard,
        beats: list[Beat],
        check: Check,
        error: str | None = None,
        canvas: Canvas = SPACE,
    ) -> Scenery: ...

    def review_world(
        self,
        sb: Storyboard,
        beats: list[Beat],
        world: Scenery,
        sheet: bytes,
        check: Check,
        problems: list[str],
        request: str | None = None,
    ) -> Scenery | None: ...


class Photographer(Protocol):
    def shoot(self, world: Scenery, sb: Storyboard, folder: Path) -> WorldStills: ...


def world_beats(sb: Storyboard) -> list[Beat]:
    """The scenes that a world or mural can carry alone."""
    return [b for b in sb.beats if b.kind in WORLD_KINDS]


@dataclass
class WorldMaker:
    photographer: Photographer

    def make(
        self,
        author: WorldAuthor,
        sb: Storyboard,
        keep: Keep,
        beats: list[Beat] | None = None,
        canvas: Canvas = SPACE,
    ) -> None:
        """``keep`` gets the final scenery while its stills still exist. ``beats``: the scenes
        drawn here; None = all it can carry."""
        beats = world_beats(sb) if beats is None else beats
        if not beats:
            noun = canvas.name.removeprefix("La ")
            raise VisualError(f"Este guion no tiene escenas para una {noun}.")
        with tempfile.TemporaryDirectory(prefix="bscode-world-", ignore_cleanup_errors=True) as tmp:
            world = canvas.tidy(
                self._ask(
                    lambda: author.write_world(sb, beats, _checker(beats, canvas), canvas=canvas),
                    canvas,
                )
            )
            stills = self._shoot(world, sb, Path(tmp) / "first", canvas)
            try:
                better = self._look(author, sb, beats, world, stills, None, canvas)
                if better is not None:
                    again = self._shoot(better, sb, Path(tmp) / "second", canvas)
                    if len(again.problems) <= len(stills.problems):
                        world, stills = better, again
            except VisualError:  # the first one can already be shown
                log.warning("the scenery stays as it was first written")
            keep(world, stills)

    def change(
        self,
        author: WorldAuthor,
        sb: Storyboard,
        world: Scenery,
        beat_id: str,
        request: str,
        keep: Keep,
        beats: list[Beat] | None = None,
    ) -> None:
        """The same scenery with one scene changed as asked, or added if it had no shot."""
        canvas = canvas_of(world)
        beats = world_beats(sb) if beats is None else beats
        wish = f"in scene {beat_id}, {request.strip() or ANOTHER}. Leave the other scenes alone."
        if beat_id not in {s.beat_id for s in world.shots}:
            wish = f"scene {beat_id} has no shot yet: add one. {request.strip() or ADDED}"
        with tempfile.TemporaryDirectory(prefix="bscode-world-", ignore_cleanup_errors=True) as tmp:
            stills = self._shoot(world, sb, Path(tmp) / "before", canvas)
            better = self._look(author, sb, beats, world, stills, wish, canvas)
            if better is None:
                raise VisualError("Claude no cambió la escena. Prueba con otra indicación.")
            keep(better, self._shoot(better, sb, Path(tmp) / "after", canvas))

    def _look(
        self,
        author: WorldAuthor,
        sb: Storyboard,
        beats: list[Beat],
        world: Scenery,
        stills: WorldStills,
        wish: str | None,
        canvas: Canvas,
    ) -> Scenery | None:
        sheet, check = stills.sheet.read_bytes(), _checker(beats, canvas)
        better = self._ask(
            lambda: author.review_world(
                sb, beats, world, sheet, check, stills.problems, request=wish
            ),
            canvas,
        )
        return None if better is None else canvas.tidy(better)

    def _ask(self, call: Callable[[], Scenery | None], canvas: Canvas) -> Scenery | None:
        try:
            return call()
        except Exception as exc:  # whatever fails, the draft goes on without the scenery
            log.warning("claude could not make the scenery: %s", str(exc)[:300])
            raise VisualError(f"Claude no pudo escribir {canvas.name.lower()}.") from exc

    def _shoot(self, world: Scenery, sb: Storyboard, folder: Path, canvas: Canvas) -> WorldStills:
        folder.mkdir(parents=True, exist_ok=True)
        try:
            return self.photographer.shoot(world, sb, folder)
        except Exception as exc:
            log.warning("the scenery could not be drawn: %s", str(exc)[:300])
            raise VisualError(f"{canvas.name} no se pudo dibujar.") from exc


def _checker(beats: list[Beat], canvas: Canvas) -> Check:
    ids = [b.id for b in beats]
    return lambda world: canvas.check(world, ids)
