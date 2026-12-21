"""Lyrics video render worker: ``python -m bscode_studio.render.html.lyrics_worker <job.json>``."""

from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path

from bscode_studio.lyrics.code import LyricsCode
from bscode_studio.lyrics.fragment import Fragment
from bscode_studio.lyrics.source import LyricLine
from bscode_studio.render.lyrics import capture_lyrics_video


def run(job_path: Path) -> Path:
    job = json.loads(Path(job_path).read_text(encoding="utf-8"))
    if job["browsers_path"]:
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = job["browsers_path"]
    frag = job["fragment"]
    return capture_lyrics_video(
        LyricsCode.model_validate(job["code"]),
        Fragment(frag["start"], frag["end"], [LyricLine(**line) for line in frag["lines"]]),
        job["style"],
        Path(job["out"]),
        artist=job["artist"],
        title=job["title"],
        language=job["language"],
        handle=job["handle"],
        brand_dir=Path(job["brand_dir"]),
        fps=job["fps"],
        poster=Path(job["poster"]) if job["poster"] else None,
        # The engine enforces the hard timeout; capture's own one is only a fallback.
        timeout=job["timeout"] + 30.0,
    )


if __name__ == "__main__":
    try:
        run(Path(sys.argv[1]))
    except Exception:
        traceback.print_exc()
        sys.exit(1)
