"""External footage probing, validation, and normalization to the brand 1080x1920@30 canvas."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from bscode_studio.brand import Brand
from bscode_studio.storyboard.schema import Storyboard
from bscode_studio.voice.clean import FFmpegError, run_ffmpeg

MIN_FOOTAGE_SECONDS = 5.0
MAX_FOOTAGE_SECONDS = 180.0
CANVAS_WIDTH = 1080
CANVAS_HEIGHT = 1920
CANVAS_FPS = 30


class FootageError(Exception):
    """Imported footage or script failed validation."""


@dataclass(frozen=True)
class VideoInfo:
    duration: float
    width: int
    height: int
    codec: str


def _decoded_video_duration(path: Path) -> float:
    """Fallback duration by decoding video to null when container headers omit duration."""
    err = run_ffmpeg(["-i", str(path), "-an", "-f", "null", "-"])
    times = re.findall(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)", err)
    if not times:
        raise ValueError("no duration")
    h, m, s = times[-1]
    return int(h) * 3600 + int(m) * 60 + float(s)


def probe_video(path: Path) -> VideoInfo:
    """Validate that ``path`` exists, has a video stream, and lasts 5-180 seconds."""
    path = Path(path)
    if not path.is_file():
        raise FootageError(f"video file not found: {path}")
    try:
        out = run_ffmpeg(
            ["-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
            binary="ffprobe",
        )
        data = json.loads(out)
    except (FFmpegError, ValueError) as exc:
        raise FootageError(f"could not read video file: {path}") from exc

    stream = next(
        (
            s
            for s in data.get("streams", [])
            if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")
        ),
        None,
    )
    if stream is None:
        raise FootageError(f"no video stream found in {path}")

    width = int(stream.get("width") or 0)
    height = int(stream.get("height") or 0)
    if width <= 0 or height <= 0:
        raise FootageError(f"invalid video dimensions ({width}x{height}) in {path}")

    raw = data.get("format", {}).get("duration") or stream.get("duration")
    try:
        duration = float(raw) if raw not in (None, "N/A") else _decoded_video_duration(path)
    except (ValueError, FFmpegError) as exc:
        raise FootageError(f"could not determine video duration: {path}") from exc

    if duration < MIN_FOOTAGE_SECONDS:
        raise FootageError(f"video too short ({duration:.1f} s; minimum {MIN_FOOTAGE_SECONDS:g} s)")
    if duration > MAX_FOOTAGE_SECONDS:
        raise FootageError(f"video too long ({duration:.1f} s; maximum {MAX_FOOTAGE_SECONDS:g} s)")

    return VideoInfo(
        duration=duration,
        width=width,
        height=height,
        codec=str(stream.get("codec_name", "")),
    )


def normalize_footage(
    src: Path,
    dst: Path,
    brand: Brand,
    *,
    width: int = CANVAS_WIDTH,
    height: int = CANVAS_HEIGHT,
    fps: int = CANVAS_FPS,
) -> Path:
    """Scale ``src`` to fit ``width``x``height`` without stretching, pad with ``brand.bg``,
    encode H.264 30 fps yuv420p, and strip original audio."""
    src = Path(src)
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    bg_color = "0x" + brand.bg.lstrip("#")
    vf = (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease:flags=lanczos,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color={bg_color},"
        f"setsar=1,fps={fps},format=yuv420p"
    )
    run_ffmpeg(
        [
            "-y",
            "-i",
            str(src),
            "-map",
            "0:v:0",
            "-an",
            "-vf",
            vf,
            "-r",
            str(fps),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "medium",
            "-crf",
            "20",
            "-movflags",
            "+faststart",
            str(dst),
        ]
    )
    return dst


def resolve_footage_path(mdir: Path, sb: Storyboard, *, must_exist: bool = True) -> Path:
    """Resolve ``sb.footage_path`` safely inside ``mdir``."""
    if not sb.footage_path:
        raise FootageError("storyboard has no footage_path")
    root = Path(mdir).resolve()
    resolved = (root / sb.footage_path).resolve()
    if not resolved.is_relative_to(root):
        raise FootageError(f"footage_path escapes media directory: {sb.footage_path!r}")
    if must_exist and not resolved.is_file():
        raise FileNotFoundError(f"footage file missing: {resolved}")
    return resolved
