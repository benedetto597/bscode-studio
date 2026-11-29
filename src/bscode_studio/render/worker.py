"""Render worker: ``python -m bscode_studio.render.worker job.json``.

One Manim scene renders all beats in order. Beat ``i`` (i > 0) first fades out the previous
beat's mobjects over a few frames taken from its own budget, then its builder gets the
remaining frames, so the total is exactly ``sum(round(d * fps))``.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

from manim import FadeOut, Scene, tempconfig

from bscode_studio.brand import Brand, load_brand, register_fonts
from bscode_studio.render.fonts import scope_fonts
from bscode_studio.render.kinds import custom
from bscode_studio.render.kinds._timing import anim_seconds
from bscode_studio.render.registry import KINDS
from bscode_studio.storyboard.schema import Storyboard

FADE_FRAMES = 3


def _fade_out(scene: Scene, frames: int, fps: float) -> int:
    """Fade the previous beat out; return the frames actually played (0 if nothing to fade)."""
    played = 0
    if scene.mobjects and frames > 0:
        scene.play(*[FadeOut(m) for m in scene.mobjects], run_time=anim_seconds(frames, fps))
        played = frames
    scene.clear()
    return played


def make_scene(job: dict, brand: Brand) -> type[Scene]:
    sb = Storyboard.model_validate(job["storyboard"])
    durations: list[float] = job["durations"]
    fps: int = job["preset"]["fps"]
    custom_code: dict[str, str] = job.get("custom_code", {})

    class StudioScene(Scene):
        def construct(self) -> None:
            for i, (beat, dur) in enumerate(zip(sb.beats, durations, strict=True)):
                total = max(1, round(dur * fps))
                fade = min(FADE_FRAMES, total // 3) if i > 0 else 0
                if i > 0:
                    fade = _fade_out(self, fade, fps)
                budget = (total - fade) / fps
                if beat.kind == "custom":
                    code = custom_code.get(beat.id) or getattr(beat.typed_params, "code", None)
                    if not code:
                        raise ValueError(f"no code for custom beat {beat.id!r}")
                    custom.build(self, code, budget, brand)
                else:
                    KINDS[beat.kind](self, beat.typed_params, budget, brand)

    return StudioScene


def run(job_path: Path) -> None:
    job = json.loads(job_path.read_text(encoding="utf-8"))
    brand_dir = Path(job["brand_dir"])
    brand = load_brand(brand_dir / "brand.toml")
    register_fonts(brand_dir)  # R17
    scope_fonts(brand_dir)  # per-Text font registration: much faster on Windows
    out = Path(job["out"])
    preset = job["preset"]
    cfg = {
        "pixel_width": preset["width"],
        "pixel_height": preset["height"],
        "frame_rate": preset["fps"],
        "frame_width": 9,
        "frame_height": 16,
        "media_dir": str(out.parent / "manim_media"),
        "output_file": out.stem,
        "background_color": brand.bg,
        "disable_caching": True,
        "verbosity": "WARNING",
        "progress_bar": "none",
    }
    with tempconfig(cfg):
        scene = make_scene(job, brand)()
        scene.render()
        produced = Path(scene.renderer.file_writer.movie_file_path)
    shutil.move(str(produced), str(out))


if __name__ == "__main__":
    run(Path(sys.argv[1]))
