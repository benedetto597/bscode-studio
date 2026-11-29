"""Final compose: mux silent video + cleaned voice and burn ASS captions. Needs ffmpeg."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from bscode_studio.brand import Brand
from bscode_studio.captions.ass import build_ass
from bscode_studio.render.compose import compose_final, grab_frame
from bscode_studio.voice.clean import run_ffmpeg
from bscode_studio.voice.transcribe import Word

pytestmark = pytest.mark.render


def _video(dst: Path, seconds: float) -> Path:
    run_ffmpeg(
        [
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc=size=1080x1920:rate=30:duration={seconds}",
            "-pix_fmt",
            "yuv420p",
            str(dst),
        ]
    )
    return dst


def _voice(dst: Path, seconds: float) -> Path:
    run_ffmpeg(
        [
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=f=300:sample_rate=48000:duration={seconds}",
            "-ac",
            "1",
            str(dst),
        ]
    )
    return dst


def _ass(dst: Path) -> Path:
    words = [
        Word("Hola", 0.2, 0.6, 1.0),
        Word("mundo", 0.6, 1.2, 1.0),
        Word("esto", 1.4, 1.8, 1.0),
        Word("funciona", 1.8, 2.6, 1.0),
    ]
    dst.write_text(build_ass(words, Brand()), encoding="utf-8")
    return dst


def _probe(path: Path) -> dict:
    out = run_ffmpeg(
        ["-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        binary="ffprobe",
    )
    return json.loads(out)


def _check(out: Path, seconds: float = 3.0) -> None:
    data = _probe(out)
    v = next(s for s in data["streams"] if s["codec_type"] == "video")
    a = next(s for s in data["streams"] if s["codec_type"] == "audio")
    assert (v["width"], v["height"], v["codec_name"], v["pix_fmt"]) == (
        1080,
        1920,
        "h264",
        "yuv420p",
    )
    assert v["r_frame_rate"] == "30/1"
    assert a["codec_name"] == "aac" and a["sample_rate"] == "48000"
    assert abs(float(data["format"]["duration"]) - seconds) <= 0.1


def test_compose_basic(tmp_path: Path) -> None:
    out = compose_final(
        _video(tmp_path / "v.mp4", 3),
        _voice(tmp_path / "a.wav", 3),
        _ass(tmp_path / "c.ass"),
        tmp_path / "final.mp4",
    )
    assert out == tmp_path / "final.mp4"
    _check(out)


@pytest.mark.skipif(sys.platform != "win32", reason="drive-letter paths are Windows only")
def test_compose_path_with_space_and_drive(tmp_path: Path) -> None:
    work = tmp_path / "with space"
    work.mkdir()
    out = compose_final(
        _video(work / "v.mp4", 3), _voice(work / "a.wav", 3), _ass(work / "c.ass"), work / "o.mp4"
    )
    _check(out)


def test_compose_ass_outside_out_dir_and_video_shorter(tmp_path: Path) -> None:
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    out = compose_final(
        _video(tmp_path / "v.mp4", 2),
        _voice(tmp_path / "a.wav", 3),
        _ass(tmp_path / "c.ass"),
        out_dir / "f.mp4",
    )
    _check(out)


def test_compose_video_longer_is_cut(tmp_path: Path) -> None:
    out = compose_final(
        _video(tmp_path / "v.mp4", 5),
        _voice(tmp_path / "a.wav", 3),
        _ass(tmp_path / "c.ass"),
        tmp_path / "f.mp4",
    )
    _check(out)


def test_compose_with_music(tmp_path: Path) -> None:
    music = tmp_path / "m.wav"
    run_ffmpeg(["-y", "-f", "lavfi", "-i", "sine=f=120:sample_rate=44100:duration=1", str(music)])
    out = compose_final(
        _video(tmp_path / "v.mp4", 3),
        _voice(tmp_path / "a.wav", 3),
        _ass(tmp_path / "c.ass"),
        tmp_path / "f.mp4",
        music=music,
    )
    _check(out)


def test_grab_frame(tmp_path: Path) -> None:
    png = grab_frame(_video(tmp_path / "v.mp4", 3), 1.0, tmp_path / "f.png")
    assert png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
