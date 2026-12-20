"""Real ffmpeg integration tests for external footage import, normalization, and compose."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image

from bscode_studio.brand import Brand
from bscode_studio.db.models import Draft
from bscode_studio.domain.enums import DraftState
from bscode_studio.pipeline.batch import regenerate
from bscode_studio.pipeline.footage import import_footage_draft
from bscode_studio.pipeline.services import FINAL, FOOTAGE, PREVIEW, load_storyboard
from bscode_studio.pipeline.voice_job import process_voice
from bscode_studio.render.compose import grab_frame
from bscode_studio.render.engine import render_storyboard
from bscode_studio.render.footage import FootageError, normalize_footage, probe_video
from bscode_studio.voice.clean import run_ffmpeg
from bscode_studio.voice.transcribe import Word

pytestmark = pytest.mark.render

SCRIPT_TEXT = """\
Hoy te muestro cómo funciona nuestra nueva aplicación en menos de un minuto.

Abres el panel principal y eliges el proyecto que quieres analizar.

La herramienta procesa los datos al instante y muestra el resultado en pantalla.

Prueba la demo en el enlace y sígueme para ver más productos.
"""


def _make_video(
    dst: Path, width: int, height: int, seconds: float, *, with_audio: bool = True
) -> Path:
    args = [
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c=#3fb950:size={width}x{height}:rate=24:duration={seconds}",
    ]
    if with_audio:
        args += ["-f", "lavfi", "-i", f"sine=f=440:sample_rate=44100:duration={seconds}"]
    args += ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
    if with_audio:
        args += ["-c:a", "aac"]
    args.append(str(dst))
    run_ffmpeg(args)
    return dst


def _make_audio(dst: Path, seconds: float) -> Path:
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


def _ffprobe(path: Path) -> dict:
    out = run_ffmpeg(
        ["-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        binary="ffprobe",
    )
    return json.loads(out)


def _stub_thumbnail(title, frame, out, brand, brand_dir, **kw):
    Path(out).write_bytes(b"\x89PNG\r\n\x1a\n")
    return Path(out)


def test_footage_validation_with_real_ffmpeg_clips(tmp_path: Path):
    # Audio-only clip has no video stream
    audio_only = _make_audio(tmp_path / "audio_only.wav", 6.0)
    with pytest.raises(FootageError, match="no video stream"):
        probe_video(audio_only)

    # Too short (< 5 s)
    short = _make_video(tmp_path / "short.mp4", 320, 240, 2.0, with_audio=False)
    with pytest.raises(FootageError, match="too short"):
        probe_video(short)

    # Valid 6 s clip passes
    ok = _make_video(tmp_path / "ok.mp4", 640, 360, 6.0, with_audio=True)
    info = probe_video(ok)
    assert info.width == 640 and info.height == 360
    assert 5.5 <= info.duration <= 6.5


def test_footage_normalization_scales_pads_brand_bg_and_strips_audio(tmp_path: Path):
    brand = Brand()  # bg = #0d1117 -> RGB (13, 17, 23)
    # Landscape 16:9 clip WITH audio
    src = _make_video(tmp_path / "landscape.mp4", 640, 360, 5.5, with_audio=True)
    dst = normalize_footage(src, tmp_path / "norm.mp4", brand)

    data = _ffprobe(dst)
    v_streams = [s for s in data["streams"] if s["codec_type"] == "video"]
    a_streams = [s for s in data["streams"] if s["codec_type"] == "audio"]
    assert len(v_streams) == 1
    assert a_streams == []  # original audio stripped
    v = v_streams[0]
    assert (v["width"], v["height"], v["codec_name"], v["pix_fmt"]) == (
        1080,
        1920,
        "h264",
        "yuv420p",
    )
    assert v["r_frame_rate"] == "30/1"

    # Verify top padding is brand bg (#0d1117 ~ (13,17,23)) and center is green (#3fb950)
    frame = grab_frame(dst, 1.0, tmp_path / "frame.png")
    with Image.open(frame) as img:
        rgb = img.convert("RGB")
        top_px = rgb.getpixel((540, 20))
        mid_px = rgb.getpixel((540, 960))
    assert all(abs(c - e) <= 12 for c, e in zip(top_px, (13, 17, 23), strict=True))
    assert mid_px[1] > mid_px[0] + 50 and mid_px[1] > mid_px[2] + 50  # green video in center


def test_footage_normalization_tall_portrait_pads_horizontally(tmp_path: Path):
    brand = Brand()
    # Ultra-tall aspect ratio (360x960 -> narrower than 9:16)
    src = _make_video(tmp_path / "tall.mp4", 360, 960, 5.5, with_audio=False)
    dst = normalize_footage(src, tmp_path / "norm_tall.mp4", brand)

    data = _ffprobe(dst)
    v = next(s for s in data["streams"] if s["codec_type"] == "video")
    assert (v["width"], v["height"], v["codec_name"]) == (1080, 1920, "h264")

    frame = grab_frame(dst, 1.0, tmp_path / "tall_frame.png")
    with Image.open(frame) as img:
        rgb = img.convert("RGB")
        left_px = rgb.getpixel((10, 960))
        mid_px = rgb.getpixel((540, 960))
    assert all(abs(c - e) <= 12 for c, e in zip(left_px, (13, 17, 23), strict=True))
    assert mid_px[1] > mid_px[0] + 50


def test_footage_import_and_voice_compose_holds_last_frame_and_trims(make_svc, tmp_path: Path):
    svc = make_svc()
    svc.render = render_storyboard
    svc.thumbnail = _stub_thumbnail

    # Footage is 6 s; original file must stay untouched
    src = _make_video(tmp_path / "demo.mp4", 540, 960, 6.0, with_audio=True)
    orig_size = src.stat().st_size
    script = tmp_path / "script.txt"
    script.write_text(SCRIPT_TEXT, encoding="utf-8")

    draft_id = import_footage_draft(svc, src, "Demo Real", script, content_line="productos")
    assert src.stat().st_size == orig_size

    with svc.session_factory() as s:
        draft = s.get(Draft, draft_id)
        assert draft.state == DraftState.awaiting_voice
        sb = load_storyboard(draft.storyboard_json)

    def make_transcribe(seconds: float):
        words_list = [w for b in sb.beats for w in b.narration_es.split()]
        step = (seconds - 0.6) / len(words_list)
        return lambda path: [
            Word(w, 0.3 + i * step, 0.3 + (i + 1) * step, 0.95) for i, w in enumerate(words_list)
        ]

    # Case 1: Voice (8 s) longer than footage (6 s) -> holds last frame to ~8 s
    svc.transcribe = make_transcribe(8.0)
    process_voice(svc, draft_id, _make_audio(tmp_path / "voice8.wav", 8.0))

    mdir = svc.media_dir(draft_id)
    with svc.session_factory() as s:
        assert s.get(Draft, draft_id).state == DraftState.ready_for_review
    final_probe = _ffprobe(mdir / FINAL)
    assert abs(float(final_probe["format"]["duration"]) - 8.0) <= 0.25
    v = next(s for s in final_probe["streams"] if s["codec_type"] == "video")
    assert (v["width"], v["height"], v["codec_name"]) == (1080, 1920, "h264")
    assert (mdir / "thumb.png").is_file()
    assert (mdir / "captions.es.srt").is_file()
    assert (mdir / "captions.en.srt").is_file()

    # Case 2: Re-record with shorter voice (5.2 s) than footage (6 s) -> trims to ~5.2 s
    svc.transcribe = make_transcribe(5.2)
    process_voice(svc, draft_id, _make_audio(tmp_path / "voice5.wav", 5.2))
    trimmed_probe = _ffprobe(mdir / FINAL)
    assert abs(float(trimmed_probe["format"]["duration"]) - 5.2) <= 0.25

    # Case 3: Regenerate keeps footage and never invokes LLM authors
    svc.author.write_storyboard = lambda *a, **kw: (_ for _ in ()).throw(
        AssertionError("author must not be called")
    )
    regenerate(svc, draft_id, "re-render")
    with svc.session_factory() as s:
        assert s.get(Draft, draft_id).state == DraftState.awaiting_voice
    assert (mdir / FOOTAGE).is_file()
    assert (mdir / PREVIEW).is_file()
