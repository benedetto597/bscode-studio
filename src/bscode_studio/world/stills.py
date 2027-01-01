"""Pictures of a world before the video is rendered: to review it and to show it in the panel."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from bscode_studio.render.engine import effective_browsers_path, run_worker
from bscode_studio.storyboard.schema import Storyboard
from bscode_studio.world.canvas import canvas_of
from bscode_studio.world.schema import Scenery

TIMEOUT = 300
SHEET = "world-sheet.jpg"
FACTS = "world-facts.json"
HIDDEN = 45  # percent of a thing behind another
SMALL = 9  # percent of the frame, its longer side


@dataclass(frozen=True)
class WorldStills:
    sheet: Path  # two moments of every scene, in order
    scenes: dict[str, Path]  # the end of each scene, by beat id
    problems: list[str]  # measured: what is hidden or too small to be seen


def seen_problems(facts: Sequence[Mapping[str, Any]]) -> list[str]:
    out = []
    for f in facts:
        where = f"scene {f['beat_id']}: {f['id']}"
        if f["hidden"] >= HIDDEN and f["by"]:
            out.append(f"{where} is {f['hidden']}% behind {f['by']}")
        if max(f["width"], f["height"]) < SMALL:
            out.append(f"{where} is tiny on screen; look at fewer things or bring them closer")
    return out


@dataclass
class WorldPhotographer:
    brand_dir: Path
    browsers_path: Path | None = None

    def shoot(self, world: Scenery, sb: Storyboard, folder: Path) -> WorldStills:
        """Raises ``RenderError`` when the scenery cannot be drawn."""
        folder = Path(folder)
        durations = [b.est_seconds for b in sb.beats]
        wanted = {s.beat_id for s in world.shots}
        shots: list[tuple[float, Path]] = []
        scenes: dict[str, Path] = {}
        cursor = 0.0
        for beat, dur in zip(sb.beats, durations, strict=True):
            if beat.id in wanted:
                scenes[beat.id] = folder / f"{beat.id}-end.png"
                shots.append((cursor + 0.45 * dur, folder / f"{beat.id}-mid.png"))
                shots.append((cursor + dur - 0.1, scenes[beat.id]))
            cursor += dur
        out = self._run(world, sb, durations, shots, folder)
        facts = json.loads((folder / FACTS).read_text(encoding="utf-8"))
        return WorldStills(out, scenes, seen_problems(facts))

    def _run(
        self,
        world: Scenery,
        sb: Storyboard,
        durations: Sequence[float],
        shots: Sequence[tuple[float, Path]],
        folder: Path,
    ) -> Path:
        job = {
            "look": canvas_of(world).look,
            "world": world.model_dump(mode="json"),
            "storyboard": sb.model_dump(mode="json"),
            "durations": list(durations),
            "shots": [{"t": t, "out": str(p)} for t, p in shots],
            "out": str((folder / SHEET).resolve()),
            "facts": str((folder / FACTS).resolve()),
            "brand_dir": str(Path(self.brand_dir).resolve()),
            "browsers_path": effective_browsers_path(self.browsers_path),
            "timeout": TIMEOUT - 20,
        }
        module = "bscode_studio.world.worker"
        return run_worker(module, job, folder / SHEET, timeout=TIMEOUT)
