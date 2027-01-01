"""Stills of a world: ``python -m bscode_studio.world.worker <job.json>``.

Runs in its own process like every other Chromium job (see ``render/engine.py``)."""

from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path

from PIL import Image

from bscode_studio.brand import load_brand
from bscode_studio.flat.schema import Mural
from bscode_studio.pipeline.services import load_storyboard
from bscode_studio.render.html.document import build_document
from bscode_studio.render.html.world_view import FlatView, WorldView
from bscode_studio.world.canvas import CANVASES, SPACE

COLUMNS = 4


def sheet(pictures: list[Path], out: Path, width: int = 270) -> None:
    """All the stills in one picture, in order, from left to right and top to bottom."""
    height = width * 16 // 9
    rows = -(-len(pictures) // COLUMNS)
    page = Image.new("RGB", (min(COLUMNS, len(pictures)) * width, rows * height))
    for i, path in enumerate(pictures):
        with Image.open(path) as img:
            small = img.convert("RGB").resize((width, height), Image.Resampling.LANCZOS)
        page.paste(small, ((i % COLUMNS) * width, (i // COLUMNS) * height))
    page.save(out, quality=88)


def run(job_path: Path) -> None:
    job = json.loads(Path(job_path).read_text(encoding="utf-8"))
    if job.get("browsers_path"):
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(job["browsers_path"])

    from bscode_studio.render.html.capture import stills

    brand_dir = Path(job["brand_dir"])
    brand = load_brand(brand_dir / "brand.toml")
    sb = load_storyboard(json.dumps(job["storyboard"]))
    durations = [float(d) for d in job["durations"]]
    canvas = CANVASES[job.get("look", SPACE.look)]
    scenery = canvas.model.model_validate(job["world"])
    beats = frozenset(s.beat_id for s in scenery.shots)
    views = (
        {"flat": FlatView(scenery, beats, scale=1.0)}
        if isinstance(scenery, Mural)
        else {"world": WorldView(scenery, beats, samples=20)}
    )
    html = build_document(sb, durations, brand, fps=30, **views)
    shots = [(float(s["t"]), Path(s["out"])) for s in job["shots"]]
    size = {"width": 540, "height": 960}
    more = {"timeout": job["timeout"], "logo": brand.logo, "world": canvas is SPACE}
    facts = stills(html, brand_dir, shots, **size, **more)
    Path(job["facts"]).write_text(json.dumps(facts), encoding="utf-8")
    sheet([out for _, out in shots], Path(job["out"]))


if __name__ == "__main__":
    try:
        run(Path(sys.argv[1]))
    except Exception:
        traceback.print_exc()
        sys.exit(1)
