"""Prepare artwork photos and videos for publishing without cropping or leaking metadata."""

from __future__ import annotations

import io
import math
import uuid
from pathlib import Path

from PIL import Image, ImageOps

from bscode_studio.art.intake import (
    HDR_TONEMAP,
    PAPER,
    PAPER_RGB,
    ArtError,
    extract_video_frame,
    open_photo,
    probe_video,
)
from bscode_studio.files import put_in_place
from bscode_studio.voice.clean import FFmpegError, run_ffmpeg

REEL_SIZE = (1080, 1920)
REEL_MIN = 3.0
REEL_MAX = 90.0
CAROUSEL_VIDEO_MAX = 55.0  # checked with Instagram: 55 s is accepted and 75 s is not
MAX_PHOTO_BYTES = 8_000_000

_MIN_RATIO = 0.8
_MAX_RATIO = 1.91
_MIN_PHOTO_WIDTH = 1080
_MAX_PHOTO_WIDTH = 1440
_ENCODE_TIMEOUT = 1200
_VIDEO_ENCODE = (
    "-c:v libx264 -preset veryfast -crf 19 -maxrate 10M -bufsize 20M -pix_fmt yuv420p "
    "-color_primaries bt709 -color_trc bt709 -colorspace bt709 -color_range tv "
    "-fps_mode cfr -r 30 -g 60 -keyint_min 60 -sc_threshold 0 -flags +cgop"
).split()
_AUDIO_ENCODE = "-c:a aac -ar 48000 -ac 2 -b:a 192k".split()
_MP4_CLEAN = "-movflags +faststart -map_metadata -1 -map_chapters -1 -dn -sn -f mp4".split()


def _part_path(out: Path) -> Path:
    return out.with_name(f"{out.name}.{uuid.uuid4().hex[:8]}.part")


def frame_ratio(width: int, height: int) -> float:
    """Return ``width / height`` clamped to Instagram's feed aspect range (0.8 .. 1.91)."""
    if width <= 0 or height <= 0:
        raise ArtError("Las dimensiones deben ser mayores que cero")
    return max(_MIN_RATIO, min(_MAX_RATIO, width / height))


def frame_size(ratio: float, width: int) -> tuple[int, int]:
    """Return even ``(width, height)`` near ``width`` whose ratio stays within 0.8 .. 1.91."""
    clamped = max(_MIN_RATIO, min(_MAX_RATIO, float(ratio)))
    w = max(2, width - (width % 2))
    min_h = max(2, math.ceil((w / _MAX_RATIO) / 2) * 2)
    max_h = max(min_h, math.floor((w / _MIN_RATIO) / 2) * 2)
    h = round((w / clamped) / 2) * 2
    return w, max(min_h, min(max_h, h))


def _encode_jpeg(image: Image.Image) -> bytes:
    """Encode ``image`` as 4:4:4 JPEG without metadata, stepping quality down to fit the limit."""
    image.info.clear()
    for quality in (*range(92, 9, -4), 6, 3, 1):
        buf = io.BytesIO()
        image.save(buf, format="JPEG", quality=quality, subsampling=0)
        data = buf.getvalue()
        if len(data) <= MAX_PHOTO_BYTES:
            return data
    raise ArtError("No pude ajustar el tamaño de la foto")


def fit_photo(src: Path, out: Path, ratio: float, *, crop: bool = False) -> Path:
    """Write a clean sRGB JPEG fitted into ``ratio`` with ``PAPER`` margins unless cropped."""
    image = open_photo(src)
    clamped = max(_MIN_RATIO, min(_MAX_RATIO, float(ratio)))
    ideal_w = round(
        min(image.width, image.height * clamped)
        if crop
        else max(image.width, image.height * clamped)
    )
    target_w = max(_MIN_PHOTO_WIDTH, min(_MAX_PHOTO_WIDTH, ideal_w))
    fw, fh = frame_size(clamped, target_w)

    if crop:
        canvas = ImageOps.fit(image, (fw, fh), method=Image.Resampling.LANCZOS)
    else:
        scale = min(fw / image.width, fh / image.height)
        new_w = max(1, min(fw, round(image.width * scale)))
        new_h = max(1, min(fh, round(image.height * scale)))
        fitted = image.resize((new_w, new_h), Image.Resampling.LANCZOS)
        canvas = Image.new("RGB", (fw, fh), PAPER_RGB)
        canvas.paste(fitted, ((fw - new_w) // 2, (fh - new_h) // 2))

    data = _encode_jpeg(canvas)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    part = _part_path(out)
    try:
        part.write_bytes(data)
        put_in_place(part, out)
    except Exception:
        part.unlink(missing_ok=True)
        raise
    return out


def _video_filter(size: tuple[int, int], *, crop: bool, hdr: bool) -> str:
    w, h = size
    pad_color = f"0x{PAPER.lstrip('#')}"
    steps = ["fps=30"]
    if crop:
        steps.append(
            f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,crop={w}:{h}"
        )
    else:
        steps.append(
            f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos"
        )
    if hdr:
        steps.append(HDR_TONEMAP)
    if not crop:
        steps.append(f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color={pad_color}")
    steps.append(
        "setsar=1,format=yuv420p,"
        "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"
    )
    return ",".join(steps)


def fit_video(
    src: Path,
    out: Path,
    size: tuple[int, int],
    *,
    crop: bool = False,
    start: float = 0.0,
    end: float | None = None,
    limit: float = REEL_MAX,
) -> float:
    """Transcode ``src`` into a publish-ready H.264/AAC MP4 and return its duration in seconds."""
    src = Path(src)
    info = probe_video(src)
    duration = info["duration"]
    stop = duration if end is None else min(float(end), duration)
    span = min(stop - float(start), float(limit))
    if start < 0 or start >= duration or span < REEL_MIN:
        raise ArtError("El tramo elegido debe durar al menos 3 segundos")

    vf = _video_filter(size, crop=crop, hdr=info["hdr"])
    args = ["-y", *(["-ss", f"{start:.6f}"] if start > 0 else []), "-i", str(src)]
    if info["has_audio"]:
        af = (
            f"aformat=sample_rates=48000:channel_layouts=stereo,"
            f"apad=whole_dur={span:.6f},atrim=0:{span:.6f},asetpts=PTS-STARTPTS"
        )
        args += ["-filter_complex", f"[0:v]{vf}[v];[0:a]{af}[a]", "-map", "[v]", "-map", "[a]"]
    else:
        args += ["-f", "lavfi", "-t", f"{span:.6f}", "-i", "anullsrc=r=48000:cl=stereo"]
        args += ["-filter_complex", f"[0:v]{vf}[v]", "-map", "[v]", "-map", "1:a"]

    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    part = _part_path(out)
    args += ["-t", f"{span:.6f}", *_VIDEO_ENCODE, *_AUDIO_ENCODE, *_MP4_CLEAN, str(part)]
    try:
        run_ffmpeg(args, timeout=_ENCODE_TIMEOUT)
        put_in_place(part, out)
    except FFmpegError as exc:
        part.unlink(missing_ok=True)
        raise ArtError("No pude convertir el video") from exc
    except Exception:
        part.unlink(missing_ok=True)
        raise
    return span


def video_frame(src: Path, out: Path, second: float) -> Path:
    """Write an upright JPEG of the frame at ``second`` (or the last frame past the end)."""
    src = Path(src)
    info = probe_video(src)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    part = _part_path(out)
    try:
        extract_video_frame(src, part, second, info["duration"], hdr=info["hdr"])
        put_in_place(part, out)
    except Exception:
        part.unlink(missing_ok=True)
        raise
    return out
