"""HTML scene render worker: ``python -m bscode_studio.render.html.worker <job.json>``."""

from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path

from bscode_studio.brand import load_brand
from bscode_studio.flat.schema import Mural
from bscode_studio.pipeline.services import load_storyboard
from bscode_studio.render.html.document import build_document
from bscode_studio.render.html.world_view import FlatView, WorldView
from bscode_studio.voice.transcribe import Word
from bscode_studio.world.schema import World


def run(job_path: Path) -> Path:
    job = json.loads(Path(job_path).read_text(encoding="utf-8"))

    browsers_path = job.get("browsers_path")
    if browsers_path:
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(browsers_path)

    # Import after PLAYWRIGHT_BROWSERS_PATH is configured.
    from bscode_studio.render.html.capture import Backdrop, capture, print_progress

    brand_dir = Path(job["brand_dir"])
    brand = load_brand(brand_dir / "brand.toml")
    sb = load_storyboard(json.dumps(job["storyboard"]))
    durations = [float(d) for d in job["durations"]]
    preset = job["preset"]
    width = int(preset["width"])
    height = int(preset["height"])
    fps = int(preset["fps"])
    # Engine enforces the hard subprocess timeout; give capture a generous fallback ceiling.
    timeout = float(preset.get("timeout", 1800)) + 30.0
    raw_words = job.get("words")
    words = [Word(**w) for w in raw_words] if raw_words is not None else None
    custom_code = job.get("custom_code") or None

    frames = sum(round(d * fps) for d in durations)
    backdrops = {
        beat_id: Backdrop(
            Path(b["source"]),
            int(b["frames"]),
            int(b["fps"]),
            travel=bool(b.get("travel", False)),
            sway=bool(b.get("sway", False)),
        )
        for beat_id, b in (job.get("backdrops") or {}).items()
    }
    raw_world = job.get("world")
    world = (
        WorldView(
            World.model_validate(raw_world["world"]),
            frozenset(raw_world["beats"]),
            int(raw_world["samples"]),
            float(raw_world["scale"]),
        )
        if raw_world
        else None
    )
    raw_flat = job.get("flat")
    flat = (
        FlatView(
            Mural.model_validate(raw_flat["world"]),
            frozenset(raw_flat["beats"]),
            float(raw_flat["scale"]),
        )
        if raw_flat
        else None
    )
    html = build_document(
        sb,
        durations,
        brand,
        fps=fps,
        words=words,
        custom_html=custom_code,
        backdrops=backdrops,
        world=world,
        flat=flat,
    )

    return capture(
        html,
        brand_dir,
        Path(job["out"]),
        width=width,
        height=height,
        fps=fps,
        frames=frames,
        timeout=timeout,
        on_frame=print_progress,
        logo=brand.logo,
        backdrops=backdrops,
        world=world is not None,
    )


if __name__ == "__main__":
    try:
        run(Path(sys.argv[1]))
    except Exception:
        traceback.print_exc()
        sys.exit(1)
