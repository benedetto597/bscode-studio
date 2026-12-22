"""Terminal art render worker: ``python -m bscode_studio.terminal_art.worker <job.json>``."""

from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path

from bscode_studio.render.html.capture import print_progress
from bscode_studio.terminal_art.audio import AudioCut
from bscode_studio.terminal_art.render import capture


def run(job_path: Path) -> Path:
    job = json.loads(Path(job_path).read_text(encoding="utf-8"))
    audio = job["audio"]
    return capture(
        Path(job["script"]),
        Path(job["out"]),
        brand_dir=Path(job["brand_dir"]),
        poster=Path(job["poster"]) if job["poster"] else None,
        audio=AudioCut(Path(audio["path"]), audio["start"]) if audio else None,
        on_frame=print_progress,
    )


if __name__ == "__main__":
    try:
        run(Path(sys.argv[1]))
    except Exception:
        traceback.print_exc()
        sys.exit(1)
