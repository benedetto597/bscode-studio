"""Render engine end to end: real subprocess worker, Manim and ffmpeg."""

from __future__ import annotations

import json
from dataclasses import replace
from importlib import resources

import pytest
from test_kinds import _ffprobe, probe  # noqa: F401

from bscode_studio.brand import DEFAULT_BRAND_DIR
from bscode_studio.render.engine import RenderError, RenderPreset, render_storyboard
from bscode_studio.storyboard.schema import Storyboard

pytestmark = pytest.mark.render


def fake_storyboard() -> Storyboard:
    text = (
        resources.files("bscode_studio.authoring")
        .joinpath("fake_storyboard.json")
        .read_text(encoding="utf-8")
    )
    return Storyboard.model_validate(json.loads(text))


def test_renders_five_beats_to_exact_length_and_size(tmp_path):
    out = tmp_path / "draft" / "video.mp4"
    out.parent.mkdir()
    path = render_storyboard(
        fake_storyboard(), [2, 2, 2, 2, 2], out, RenderPreset.test, {}, DEFAULT_BRAND_DIR
    )
    assert path == out and out.is_file()
    seconds, frames = probe(out)
    assert abs(seconds - 10) <= 0.3
    assert frames == 100
    import subprocess

    dims = subprocess.run(
        [
            _ffprobe(),
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height",
            "-of",
            "csv=p=0",
            str(out),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert dims == "270,480"
    assert (tmp_path / "draft" / "job.json").is_file()


def test_infinite_custom_scene_hits_timeout(tmp_path):
    sb = fake_storyboard()
    data = sb.model_dump(mode="json")
    data["beats"][1] = {
        **data["beats"][1],
        "id": "loop",
        "kind": "custom",
        "params": {"description": "loops"},
    }
    sb = Storyboard.model_validate(data)
    code = "from manim import *\n\n\ndef build(scene, duration):\n    while True:\n        pass\n"
    out = tmp_path / "draft" / "video.mp4"
    out.parent.mkdir()
    preset = replace(RenderPreset.test, timeout=10)
    with pytest.raises(RenderError, match="timeout") as ei:
        render_storyboard(sb, [2, 2, 2, 2, 2], out, preset, {"loop": code}, DEFAULT_BRAND_DIR)
    assert isinstance(ei.value.log_tail, str)


def test_custom_scene_with_real_animation_keeps_exact_frames(tmp_path):
    data = fake_storyboard().model_dump(mode="json")
    data["beats"][1] = {
        **data["beats"][1],
        "id": "wave",
        "kind": "custom",
        "params": {"description": "circle"},
    }
    sb = Storyboard.model_validate(data)
    code = (
        "from manim import *\n\n\n"
        "def build(scene, duration):\n"
        "    scene.play(Create(Circle()), run_time=0.5)\n"
    )
    out = tmp_path / "draft" / "video.mp4"
    out.parent.mkdir()
    render_storyboard(
        sb, [2, 2, 2, 2, 2], out, RenderPreset.test, {"wave": code}, DEFAULT_BRAND_DIR
    )
    assert probe(out)[1] == 100
