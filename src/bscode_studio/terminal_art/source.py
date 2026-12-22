"""Read a reference (image, GIF or video) as small RGB frames, cropped to its busiest area."""

from __future__ import annotations

import io
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

from bscode_studio.terminal_art.spec import (
    ART_H,
    ART_W,
    COLS,
    FPS,
    ROWS,
    SAMPLE,
    SEARCH_SECONDS,
    TerminalArtError,
)
from bscode_studio.voice.clean import FFmpegError, run_ffmpeg
from bscode_studio.voice.clean import _resolve as resolve_binary

ASPECT = ART_W / ART_H
FOCUS_GRID = 64
STILL_SIZE = (COLS * SAMPLE * 2, ROWS * SAMPLE * 2)  # spare detail for the slow zoom
DECODE_TIMEOUT = 180
MAX_PIXELS = 60_000_000
UNREADABLE = "No pude leer el archivo: usa JPG, PNG, WebP, GIF, MP4, MOV o WebM"

Image.MAX_IMAGE_PIXELS = MAX_PIXELS


@dataclass(frozen=True)
class Reference:
    path: Path
    kind: Literal["still", "clip"]
    width: int
    height: int
    duration: float = 0.0
    has_audio: bool = False


def _probe_clip(path: Path) -> Reference:
    try:
        raw = run_ffmpeg(
            ["-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
            binary="ffprobe",
        )
        data = json.loads(raw)
    except (FFmpegError, ValueError) as exc:
        raise TerminalArtError(UNREADABLE) from exc
    streams = data.get("streams", [])
    video = next(
        (
            s
            for s in streams
            if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")
        ),
        None,
    )
    if video is None or not video.get("width") or not video.get("height"):
        raise TerminalArtError("El archivo no tiene imagen: sube un video, un GIF o una foto")
    width, height = int(video["width"]), int(video["height"])
    turn = next((d["rotation"] for d in video.get("side_data_list", []) if "rotation" in d), 0)
    if int(turn) % 180:  # phones store portrait video rotated; ffmpeg turns it back
        width, height = height, width
    seconds = data.get("format", {}).get("duration") or video.get("duration") or 0
    try:
        duration = float(seconds)
    except (TypeError, ValueError):
        duration = 0.0
    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    return Reference(path, "clip", width, height, duration, has_audio)


def probe_reference(path: Path) -> Reference:
    """What the file is. Raises :class:`TerminalArtError` when it cannot be drawn."""
    path = Path(path)
    try:
        with Image.open(path) as img:
            if not getattr(img, "is_animated", False):
                upright = ImageOps.exif_transpose(img)
                return Reference(path, "still", *upright.size)
            size = img.size
            if img.format != "GIF":  # ffmpeg cannot read every animated WebP/APNG
                total = 0.0
                for i in range(img.n_frames):
                    img.seek(i)
                    total += img.info.get("duration", 100) / 1000
                return Reference(path, "clip", *size, total, False)
    except UnidentifiedImageError:
        pass  # not an image: a video, or something ffprobe will refuse
    except Image.DecompressionBombError as exc:
        raise TerminalArtError("La imagen es demasiado grande (máximo 60 megapíxeles)") from exc
    except (OSError, ValueError, SyntaxError) as exc:
        raise TerminalArtError(UNREADABLE) from exc
    return _probe_clip(path)


def _decode(path: Path, vf: str, size: tuple[int, int], start: float, seconds: float) -> np.ndarray:
    w, h = size
    cmd = [resolve_binary("ffmpeg"), "-hide_banner", "-nostdin", "-loglevel", "error"]
    cmd += ["-ss", f"{start:.3f}", "-t", f"{seconds:.3f}", "-i", str(path), "-an", "-vf", vf]
    cmd += ["-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=DECODE_TIMEOUT, check=False)
    except subprocess.TimeoutExpired as exc:
        raise TerminalArtError("El video tardó demasiado en leerse") from exc
    count = len(proc.stdout) // (w * h * 3)
    if proc.returncode != 0 or count == 0:
        raise TerminalArtError("No hay imagen en ese momento del video: prueba otro segundo")
    return np.frombuffer(proc.stdout[: count * w * h * 3], np.uint8).reshape(count, h, w, 3)


def _pillow_frames(path: Path, size: tuple[int, int], box: tuple[float, ...] | None) -> np.ndarray:
    """Animated WebP/APNG at 30 fps, optionally cropped (``box`` in 0..1 fractions)."""
    out: list[np.ndarray] = []
    clock = 0.0
    with Image.open(path) as img:
        for i in range(img.n_frames):
            img.seek(i)
            clock += max(img.info.get("duration", 100), 10) / 1000
            frame = _flatten(img)
            if box is not None:
                fw, fh = frame.size
                px = (box[0] * fw, box[1] * fh, box[2] * fw, box[3] * fh)
                frame = frame.crop(tuple(round(v) for v in px))
            data = np.asarray(frame.resize(size, Image.Resampling.BOX))
            while len(out) < round(min(clock, SEARCH_SECONDS) * FPS):
                out.append(data)
            if clock >= SEARCH_SECONDS:
                break
    return np.stack(out)


def _flatten(img: Image.Image) -> Image.Image:
    """RGB over black: transparent areas stay empty in the terminal."""
    rgba = img.convert("RGBA")
    base = Image.new("RGBA", rgba.size, (0, 0, 0, 255))
    return Image.alpha_composite(base, rgba).convert("RGB")


def focus_crop(frames: np.ndarray, width: int, height: int) -> tuple[float, float, float, float]:
    """Best ``ASPECT`` window as fractions ``(x0, y0, x1, y1)``: most detail and motion inside,
    with a mild pull to the center. ``frames`` are full-frame thumbnails of any aspect."""
    gray = frames.astype(np.float32).mean(axis=3)
    energy = np.abs(np.diff(gray, axis=1, prepend=gray[:, :1])).mean(axis=0)
    energy += np.abs(np.diff(gray, axis=2, prepend=gray[:, :, :1])).mean(axis=0)
    if len(gray) > 1:
        energy += 2 * np.abs(np.diff(gray, axis=0)).mean(axis=0)
    energy += energy.mean() + 1e-6
    fw = min(1.0, height * ASPECT / width)
    fh = min(1.0, width / ASPECT / height)

    def best(profile: np.ndarray, frac: float) -> float:
        n = len(profile)
        size = max(1, round(frac * n))
        if size >= n:
            return 0.0
        sums = np.convolve(profile, np.ones(size), "valid")
        centers = np.linspace(-1, 1, len(sums))
        return int(np.argmax(sums * (1 - 0.12 * centers**2))) / (n - size) * (1 - frac)

    x0, y0 = best(energy.sum(axis=0), fw), best(energy.sum(axis=1), fh)
    return x0, y0, x0 + fw, y0 + fh


def load_clip(ref: Reference, start: float = 0.0) -> np.ndarray:
    """Up to ``SEARCH_SECONDS`` of the clip at 30 fps, ``SAMPLE`` pixels per character."""
    size = (COLS * SAMPLE, ROWS * SAMPLE)
    thumb = (FOCUS_GRID, FOCUS_GRID)
    animated_image = not ref.has_audio and ref.path.suffix.lower() in (".webp", ".png", ".apng")
    if animated_image:
        box = focus_crop(_pillow_frames(ref.path, thumb, None)[::6], ref.width, ref.height)
        return _pillow_frames(ref.path, size, box)
    if start and ref.duration and start >= ref.duration - 0.5:
        raise TerminalArtError(
            f"El video dura {ref.duration:.0f} s: elige un segundo de inicio menor"
        )
    small = _decode(
        ref.path, f"fps=5,scale={FOCUS_GRID}:{FOCUS_GRID}:flags=area", thumb, start, SEARCH_SECONDS
    )
    x0, y0, x1, y1 = focus_crop(small, ref.width, ref.height)
    crop = f"crop=iw*{x1 - x0:.5f}:ih*{y1 - y0:.5f}:iw*{x0:.5f}:ih*{y0:.5f}"
    vf = f"fps={FPS},{crop},scale={size[0]}:{size[1]}:flags=area"
    return _decode(ref.path, vf, size, start, SEARCH_SECONDS)


def load_still(ref: Reference) -> Image.Image:
    """The image upright, cropped to its busiest area and resized for the slow zoom."""
    with Image.open(ref.path) as img:
        frame = _flatten(ImageOps.exif_transpose(img))
    thumb = np.asarray(frame.resize((FOCUS_GRID, FOCUS_GRID), Image.Resampling.BOX))[None]
    x0, y0, x1, y1 = focus_crop(thumb, ref.width, ref.height)
    w, h = frame.size
    box = tuple(round(v) for v in (x0 * w, y0 * h, x1 * w, y1 * h))
    return frame.crop(box).resize(STILL_SIZE, Image.Resampling.LANCZOS)


def snapshot(ref: Reference, second: float = 0.0) -> bytes:
    """One frame as a small JPEG, for the author to look at."""
    try:
        with Image.open(ref.path) as img:
            frame = _flatten(ImageOps.exif_transpose(img))
    except (UnidentifiedImageError, OSError):
        cmd = [resolve_binary("ffmpeg"), "-hide_banner", "-nostdin", "-loglevel", "error"]
        cmd += ["-ss", f"{second:.3f}", "-i", str(ref.path), "-frames:v", "1"]
        cmd += ["-f", "image2pipe", "-c:v", "png", "-"]
        proc = subprocess.run(cmd, capture_output=True, timeout=DECODE_TIMEOUT, check=False)
        if proc.returncode != 0 or not proc.stdout:
            raise TerminalArtError(UNREADABLE) from None
        frame = Image.open(io.BytesIO(proc.stdout)).convert("RGB")
    frame.thumbnail((768, 768))
    out = io.BytesIO()
    frame.save(out, "JPEG", quality=85)
    return out.getvalue()
