"""Acceptance tests for the HTML render engine (Task 3). Protected: do not edit."""

from __future__ import annotations

import json
import logging
import subprocess
from importlib import resources
from pathlib import Path

import pytest

from bscode_studio.brand import DEFAULT_BRAND_DIR
from bscode_studio.pipeline.services import load_storyboard
from bscode_studio.render.engine import RenderError, RenderPreset, render_storyboard
from bscode_studio.render.html.capture import capture

pytestmark = pytest.mark.browser

DURS = [1.5, 2.0, 1.2, 1.0, 1.3]


def _fake():
    raw = (
        resources.files("bscode_studio.authoring")
        .joinpath("fake_storyboard.json")
        .read_text(encoding="utf-8")
    )
    return load_storyboard(raw)


def _probe(path: Path) -> tuple[int, int, int, str, str]:
    out = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-count_frames",
            "-show_entries",
            "stream=width,height,nb_read_frames,r_frame_rate,pix_fmt",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    s = json.loads(out)["streams"][0]
    return s["width"], s["height"], int(s["nb_read_frames"]), s["r_frame_rate"], s["pix_fmt"]


def _framemd5(path: Path) -> list[str]:
    out = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-f", "framemd5", "-"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [ln.split(",")[-1].strip() for ln in out.splitlines() if ln and not ln.startswith("#")]


def test_render_exact_frames_and_size(tmp_path):
    out = render_storyboard(
        _fake(), DURS, tmp_path / "v.mp4", RenderPreset.test, {}, DEFAULT_BRAND_DIR
    )
    assert out == (tmp_path / "v.mp4").resolve()
    assert _probe(out) == (270, 480, sum(round(d * 10) for d in DURS), "10/1", "yuv420p")


def test_preview_preset_size(tmp_path):
    durs = [0.4, 0.4, 0.4, 0.4, 0.4]
    out = render_storyboard(
        _fake(), durs, tmp_path / "p.mp4", RenderPreset.preview, {}, DEFAULT_BRAND_DIR
    )
    assert _probe(out)[:4] == (540, 960, sum(round(d * 15) for d in durs), "15/1")


def test_render_is_deterministic(tmp_path):
    a = render_storyboard(
        _fake(), DURS, tmp_path / "a.mp4", RenderPreset.test, {}, DEFAULT_BRAND_DIR
    )
    b = render_storyboard(
        _fake(), DURS, tmp_path / "b.mp4", RenderPreset.test, {}, DEFAULT_BRAND_DIR
    )
    assert _framemd5(a) == _framemd5(b)


def test_words_are_accepted(tmp_path):
    from bscode_studio.voice.transcribe import Word

    words = [Word("Dos", 1.6, 1.8, 0.9), Word("punteros", 1.8, 2.2, 0.9)]
    out = render_storyboard(
        _fake(), DURS, tmp_path / "w.mp4", RenderPreset.test, {}, DEFAULT_BRAND_DIR, words=words
    )
    assert out.is_file()


def test_capture_blocks_network(tmp_path, caplog):
    html = (
        "<!doctype html><html><body style='margin:0;background:#000'>"
        "<img src='https://example.com/x.png'>"
        "<script>window.__ready = Promise.resolve(); window.__seek = () => {};</script>"
        "</body></html>"
    )
    caplog.set_level(logging.WARNING, logger="bscode_studio.render.html.capture")
    out = capture(
        html,
        DEFAULT_BRAND_DIR,
        tmp_path / "n.mp4",
        width=270,
        height=480,
        fps=10,
        frames=3,
        timeout=60,
    )
    assert out.is_file() and _probe(out)[2] == 3
    assert any("example.com" in r.getMessage() for r in caplog.records)


def test_timeout_raises_render_error_without_out_file(tmp_path):
    out = tmp_path / "t.mp4"
    with pytest.raises(RenderError, match="timeout"):
        render_storyboard(
            _fake(), [3, 3, 3, 3, 3], out, RenderPreset(270, 480, 10, 1), {}, DEFAULT_BRAND_DIR
        )
    assert not out.exists()
