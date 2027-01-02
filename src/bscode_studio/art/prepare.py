"""Prepare artwork photos and videos for publishing without cropping or leaking metadata."""

from __future__ import annotations

import io
import math
import uuid
from collections import deque
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np
from PIL import Image, ImageOps

from bscode_studio.art.framing import Framing, scales, settle, windows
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
from bscode_studio.voice.clean import FFmpegError, run_ffmpeg, stream_ffmpeg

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
_FPS = 30
_EDIT_ERROR = "No pude armar el edit"
_FRAME_WORKERS = 4
_IN_FLIGHT = _FRAME_WORKERS * 2
_WINDOW_OVERSAMPLE = 1.25
_REDUCING_GAP = 3.0
_WHOLE_PAD = 2
_SENTINEL = object()
_BT709_PARAMS = "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"
_BT709_TAIL = f"setsar=1,scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,{_BT709_PARAMS}"
_HDR_TAIL = f"setsar=1,format=yuv420p,{_BT709_PARAMS}"
_VIDEO_FORMAT = (
    "-pix_fmt yuv420p "
    "-color_primaries bt709 -color_trc bt709 -colorspace bt709 -color_range tv "
    f"-fps_mode cfr -r {_FPS}"
).split()
_VIDEO_ENCODE = [
    *"-c:v libx264 -preset veryfast -crf 19 -maxrate 10M -bufsize 20M".split(),
    *_VIDEO_FORMAT,
    *"-g 60 -keyint_min 60 -sc_threshold 0 -flags +cgop".split(),
]
_TAKE_ENCODE = [
    *"-c:v libx264 -preset veryfast -crf 12 -bf 0".split(),
    *_VIDEO_FORMAT,
    *"-video_track_timescale 30000 -an -f mp4".split(),
]
_AUDIO_ENCODE = "-c:a aac -ar 48000 -ac 2 -b:a 192k".split()
_MP4_CLEAN = "-movflags +faststart -map_metadata -1 -map_chapters -1 -dn -sn -f mp4".split()


@dataclass(frozen=True)
class Take:
    """One clip or photo slice to cut and join into an edited reel."""

    src: Path
    kind: Literal["photo", "video"]
    start: float  # seconds into the clip; ignored for a photo
    frames: int  # at 30 per second
    crop: bool = False
    framing: Framing | None = None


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


def _video_filter(
    size: tuple[int, int], *, crop: bool, hdr: bool = False, unlabeled_hd: bool = False
) -> str:
    w, h = size
    pad_color = f"0x{PAPER.lstrip('#')}"
    steps = ["fps=30"]
    if unlabeled_hd:
        steps.append("setparams=colorspace=bt709")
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
    steps.append(_HDR_TAIL if hdr else _BT709_TAIL)
    return ",".join(steps)


def _run_to_out(args: list[str], out: Path, error: str) -> None:
    """Run ffmpeg into a temporary ``.part`` beside ``out``, then move it into place."""
    out.parent.mkdir(parents=True, exist_ok=True)
    part = _part_path(out)
    try:
        run_ffmpeg([*args, str(part)], timeout=_ENCODE_TIMEOUT)
        put_in_place(part, out)
    except FFmpegError as exc:
        part.unlink(missing_ok=True)
        raise ArtError(error) from exc
    except Exception:
        part.unlink(missing_ok=True)
        raise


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

    vf = _video_filter(size, crop=crop, hdr=info["hdr"], unlabeled_hd=info["unlabeled_hd"])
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

    args += ["-t", f"{span:.6f}", *_VIDEO_ENCODE, *_AUDIO_ENCODE, *_MP4_CLEAN]
    _run_to_out(args, Path(out), "No pude convertir el video")
    return span


def _take_args(input_args: list[str], vf: str, frames: int, dst: Path) -> list[str]:
    """Build ffmpeg arguments to encode one intermediate take of ``frames`` frames."""
    return [
        "-y",
        "-abort_on",
        "empty_output",
        *input_args,
        "-vf",
        vf,
        "-frames:v",
        str(frames),
        *_TAKE_ENCODE,
        str(dst),
    ]


def _render_take(input_args: list[str], vf: str, frames: int, dst: Path) -> None:
    """Encode one intermediate take of ``frames`` frames into ``dst``."""
    run_ffmpeg(_take_args(input_args, vf, frames, dst), timeout=_ENCODE_TIMEOUT)


def _iter_frames[T](items: Sequence[T], render: Callable[[T], bytes]) -> Iterator[bytes]:
    """Render frames in order on a small thread pool with bounded in-flight memory."""
    if not items:
        return
    workers = min(_FRAME_WORKERS, len(items))
    if workers <= 1:
        for item in items:
            yield render(item)
        return
    pending: deque[Future[bytes]] = deque()
    it = iter(items)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        try:
            for _ in range(min(_IN_FLIGHT, len(items))):
                pending.append(pool.submit(render, next(it)))
            while pending:
                fut = pending.popleft()
                nxt = next(it, _SENTINEL)
                if nxt is not _SENTINEL:
                    pending.append(pool.submit(render, nxt))  # type: ignore[arg-type]
                yield fut.result()
        finally:
            for fut in pending:
                fut.cancel()


def _window_frames(
    image: Image.Image,
    size: tuple[int, int],
    boxes: Sequence[tuple[float, float, float, float]],
) -> Iterator[bytes]:
    """Yield RGB24 frames cropped and scaled from ``image`` along float ``boxes``."""
    min_box_w = min((right - left for left, _, right, _ in boxes), default=0.0)
    scale = min(1.0, (size[0] * _WINDOW_OVERSAMPLE) / min_box_w) if min_box_w > 0 else 1.0
    if scale < 0.95:
        work_w = max(1, round(image.width * scale))
        work_h = max(1, round(image.height * scale))
        source = image.resize((work_w, work_h), Image.Resampling.LANCZOS)
        sx = source.width / image.width
        sy = source.height / image.height
    else:
        source, sx, sy = image, 1.0, 1.0
    source.load()

    def _draw(box: tuple[float, float, float, float]) -> bytes:
        left, top, right, bottom = box
        scaled = (left * sx, top * sy, right * sx, bottom * sy)
        return source.resize(
            size,
            Image.Resampling.LANCZOS,
            box=scaled,
            reducing_gap=_REDUCING_GAP,
        ).tobytes()

    return _iter_frames(boxes, _draw)


def _whole_frames(
    image: Image.Image, size: tuple[int, int], factors: Sequence[float]
) -> Iterator[bytes]:
    """Yield RGB24 frames of the whole photo centered on PAPER at sub-pixel ``factors``."""
    out_w, out_h = size
    fit_scale = min(out_w / image.width, out_h / image.height)
    fit_w = image.width * fit_scale
    fit_h = image.height * fit_scale
    base_w = min(image.width, max(1, round(fit_w)))
    base_h = min(image.height, max(1, round(fit_h)))
    base = (
        image.resize((base_w, base_h), Image.Resampling.LANCZOS)
        if (base_w, base_h) != image.size
        else image
    )
    padded = Image.fromarray(
        np.pad(
            np.asarray(base, dtype=np.uint8),
            ((_WHOLE_PAD, _WHOLE_PAD), (_WHOLE_PAD, _WHOLE_PAD), (0, 0)),
            mode="edge",
        )
    )
    padded.load()
    paper_bg = Image.new("RGB", size, PAPER_RGB)
    paper_bg.load()
    xs = np.arange(out_w, dtype=np.float32)
    ys = np.arange(out_h, dtype=np.float32)

    def _draw(factor: float) -> bytes:
        dw = fit_w * factor
        dh = fit_h * factor
        left = (out_w - dw) / 2.0
        top = (out_h - dh) / 2.0
        a = base_w / dw
        e = base_h / dh
        warped = padded.transform(
            size,
            Image.Transform.AFFINE,
            (a, 0.0, -left * a + _WHOLE_PAD, 0.0, e, -top * e + _WHOLE_PAD),
            resample=Image.Resampling.BICUBIC,
            fillcolor=PAPER_RGB,
        )
        cov_x = np.clip(np.minimum(xs + 1.0, left + dw) - np.maximum(xs, left), 0.0, 1.0)
        cov_y = np.clip(np.minimum(ys + 1.0, top + dh) - np.maximum(ys, top), 0.0, 1.0)
        mask = Image.fromarray(
            np.rint(cov_y[:, None] * cov_x[None, :] * 255.0).astype(np.uint8),
            mode="L",
        )
        return Image.composite(warped, paper_bg, mask).tobytes()

    return _iter_frames(factors, _draw)


def _cut_camera_take(take: Take, index: int, size: tuple[int, int], work: Path) -> Path:
    """Open a photo upright in sRGB and film it frame by frame into an intermediate MP4."""
    assert take.framing is not None
    dst = work / f"take-{index:04d}.mp4"
    part = _part_path(dst)
    w, h = size
    input_args = [
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{w}x{h}",
        "-framerate",
        str(_FPS),
        "-i",
        "pipe:0",
    ]
    args = _take_args(input_args, _BT709_TAIL, take.frames, part)
    try:
        image = open_photo(take.src)
        image.info.clear()
        settled = settle(take.framing, image.size, take.frames / _FPS)
        if settled.view == "whole" and not take.crop:
            chunks = _whole_frames(image, size, scales(take.frames))
        else:
            chunks = _window_frames(image, size, windows(settled, image.size, take.frames))
        stream_ffmpeg(args, chunks, timeout=_ENCODE_TIMEOUT)
        put_in_place(part, dst)
    except (FFmpegError, ArtError, OSError, ValueError) as exc:
        part.unlink(missing_ok=True)
        dst.unlink(missing_ok=True)
        raise ArtError(_EDIT_ERROR) from exc
    except BaseException:
        part.unlink(missing_ok=True)
        dst.unlink(missing_ok=True)
        raise
    return dst


def _cut_photo_take(take: Take, index: int, size: tuple[int, int], work: Path) -> Path:
    """Open a photo upright in sRGB and encode ``take.frames`` frames (still or camera)."""
    if take.framing is not None:
        return _cut_camera_take(take, index, size, work)
    still = work / f"take-{index:04d}.png"
    dst = work / f"take-{index:04d}.mp4"
    image = open_photo(take.src)
    image.info.clear()
    image.thumbnail((2 * max(size),) * 2, Image.Resampling.LANCZOS)  # ffmpeg reads it every frame
    image.save(still, format="PNG")
    vf = _video_filter(size, crop=take.crop)
    _render_take(["-loop", "1", "-framerate", str(_FPS), "-i", str(still)], vf, take.frames, dst)
    return dst


def _cut_video_take(take: Take, index: int, size: tuple[int, int], work: Path) -> Path:
    """Cut ``take.frames`` frames from a clip, cloning its last frame past the end."""
    src = Path(take.src)
    info = probe_video(src)
    duration = info["duration"]
    start = max(0.0, float(take.start))
    vf = _video_filter(size, crop=take.crop, hdr=info["hdr"], unlabeled_hd=info["unlabeled_hd"])
    pad = take.frames / _FPS + 1.0
    vf_pad = f"{vf},tpad=stop_mode=clone:stop_duration={pad:.3f}"
    dst = work / f"take-{index:04d}.mp4"

    if duration <= 0 or start < duration:
        seek = ["-ss", f"{start:.6f}"] if start > 0 else []
        try:
            _render_take([*seek, "-i", str(src)], vf_pad, take.frames, dst)
            return dst
        except FFmpegError:
            dst.unlink(missing_ok=True)
            if start <= 0:
                raise

    tails = [min(t, duration) if duration > 0 else t for t in (0.1, 1.0)]
    last_err: FFmpegError | None = None
    for tail in dict.fromkeys(tails):
        try:
            _render_take(["-sseof", f"-{tail:.3f}", "-i", str(src)], vf_pad, take.frames, dst)
            return dst
        except FFmpegError as exc:
            dst.unlink(missing_ok=True)
            last_err = exc
    raise last_err if last_err is not None else FFmpegError("empty take")


def _write_concat_list(parts: Sequence[Path], list_file: Path) -> None:
    """Write an ffmpeg concat demuxer file list with forward slashes and escaped quotes."""
    lines = []
    for part in parts:
        escaped = part.resolve().as_posix().replace("'", "'\\''")
        lines.append(f"file '{escaped}'")
    list_file.write_text("\n".join(lines) + "\n", encoding="utf-8")


def join_takes(takes: Sequence[Take], out: Path, size: tuple[int, int], work: Path) -> float:
    """Cut and join ``takes`` into a silent H.264 video at ``out``; returns its seconds."""
    if not takes or any(take.frames <= 0 for take in takes):
        raise ArtError(_EDIT_ERROR)
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    parts: list[Path] = []
    for index, take in enumerate(takes):
        try:
            if take.kind == "photo":
                parts.append(_cut_photo_take(take, index, size, work))
            elif take.kind == "video":
                parts.append(_cut_video_take(take, index, size, work))
            else:
                raise ArtError(_EDIT_ERROR)
        except FFmpegError as exc:
            raise ArtError(_EDIT_ERROR) from exc

    list_file = work / "takes.txt"
    _write_concat_list(parts, list_file)
    args = [
        "-y",
        "-abort_on",
        "empty_output",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(list_file),
        "-an",
        *_VIDEO_ENCODE,
        *_MP4_CLEAN,
    ]
    _run_to_out(args, Path(out), _EDIT_ERROR)
    return sum(take.frames for take in takes) / _FPS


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
