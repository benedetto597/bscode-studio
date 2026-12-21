"""Render engine end to end: real subprocess worker, headless Chromium and ffmpeg."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from importlib import resources
from pathlib import Path

import pytest

from bscode_studio.brand import DEFAULT_BRAND_DIR
from bscode_studio.render.engine import RenderPreset, render_storyboard
from bscode_studio.storyboard.schema import Storyboard

pytestmark = pytest.mark.render


def _ffprobe() -> str:
    found = shutil.which("ffprobe")
    if found:
        return found
    winget = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/WinGet/Links/ffprobe.exe"
    if winget.is_file():  # R7: winget's Links dir may be missing from older shells' PATH
        return str(winget)
    pytest.fail("ffprobe not found on PATH")


def probe(path: Path) -> tuple[float, int]:
    out = subprocess.run(
        [
            _ffprobe(),
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "format=duration:stream=nb_frames",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    data = json.loads(out)
    return float(data["format"]["duration"]), int(data["streams"][0]["nb_frames"])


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
    # JSON, not CSV: some ffprobe builds append an empty side-data column ("270,480,").
    probed = subprocess.run(
        [
            _ffprobe(),
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height",
            "-of",
            "json",
            str(out),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    stream = json.loads(probed)["streams"][0]
    assert (stream["width"], stream["height"]) == (270, 480)
    assert (tmp_path / "draft" / "job-video.json").is_file()


def test_custom_beat_uses_fallback_and_keeps_exact_frames(tmp_path):
    data = fake_storyboard().model_dump(mode="json")
    data["beats"][1] = {
        **data["beats"][1],
        "id": "wave",
        "kind": "custom",
        "params": {"description": "circle"},
    }
    sb = Storyboard.model_validate(data)
    out = tmp_path / "draft" / "video.mp4"
    out.parent.mkdir()
    render_storyboard(sb, [2, 2, 2, 2, 2], out, RenderPreset.test, {}, DEFAULT_BRAND_DIR)
    assert probe(out)[1] == 100
