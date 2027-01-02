"""Contact sheets and per-moment motion/sharpness measurements for art batches."""

from __future__ import annotations

import io
import logging
import math
import tempfile
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

from bscode_studio.art.framing import Area
from bscode_studio.art.intake import HDR_TONEMAP, ArtError, open_photo, original_path, probe_video
from bscode_studio.db.models import ArtAsset
from bscode_studio.pipeline.services import Services
from bscode_studio.voice.clean import FFmpegError, run_ffmpeg

log = logging.getLogger(__name__)

CELLS, MAX_SHOTS = 24, 72

_COLS = 6
_PAD = 12
_CELL_W = 246  # 6 * 246 + 7 * 12 == 1560 px
_IMG_H = 246
_LABEL_H = 34
_CELL_H = _IMG_H + _LABEL_H
_FRAME_SIDE = 480
_WORKERS = 4
_BG_RGB = (18, 18, 22)
_TILE_RGB = (28, 28, 34)
_TEXT_RGB = (240, 240, 245)
_TICK_RGB = (140, 140, 155)
_MAX_RULERS = 10
_RULER_PHOTO_SIDE = 1000
_WORK_RULER_SIDE = 1400
_RULER_HEADER_H = 32
_RULER_TOP_BAND = 40
_RULER_TOP = _RULER_HEADER_H + _RULER_TOP_BAND
_RULER_LEFT = 64
_RULER_PAD = 24
_RULER_MAJOR_TICK = 12
_RULER_MINOR_TICK = 7


@dataclass(frozen=True)
class Shot:
    """One cell in a contact sheet and its normalized motion and sharpness scores."""

    piece: int
    second: float | None
    motion: int
    sharpness: int


@dataclass(frozen=True)
class Look:
    """JPEG contact sheets, the shots they show, and photo ruler images for edits."""

    sheets: list[bytes]
    shots: list[Shot]
    rulers: Sequence[bytes] = ()


@dataclass(frozen=True)
class _Task:
    index: int
    piece: int
    path: Path
    second: float | None
    hdr: bool


def _probe_videos(
    svc: Services, assets: Sequence[tuple[int, ArtAsset]]
) -> dict[Path, dict[str, Any] | None]:
    """Probe each unique video file once, recording None for unreadable files."""
    probes: dict[Path, dict[str, Any] | None] = {}
    for _, asset in assets:
        if asset.kind != "video":
            continue
        path = original_path(svc, asset)
        if path in probes:
            continue
        try:
            probes[path] = probe_video(path)
        except ArtError as exc:
            log.warning("skipping unreadable video %s: %s", path.name, exc)
            probes[path] = None
    return probes


def _share_cells(lengths: Sequence[float], budget: int) -> list[int]:
    """Allocate up to ``budget`` cells across videos: at least 3 each, proportional to length."""
    caps = [int(math.floor(4.0 * length)) for length in lengths]
    counts = [min(3, cap) for cap in caps]
    while sum(counts) > budget:
        top = max(range(len(counts)), key=counts.__getitem__)
        if counts[top] <= 0:
            break
        counts[top] -= 1

    extra = max(0, budget - sum(counts))
    while extra > 0:
        active = [i for i in range(len(caps)) if counts[i] < caps[i]]
        if not active:
            break
        total_len = sum(lengths[i] for i in active)
        if total_len <= 0:
            break
        exact = {i: extra * lengths[i] / total_len for i in active}
        capped = [i for i in active if exact[i] >= caps[i] - counts[i]]
        if capped:
            for i in capped:
                extra -= caps[i] - counts[i]
                counts[i] = caps[i]
            continue
        for i in active:
            give = int(exact[i])
            counts[i] += give
            extra -= give
        order = sorted(active, key=lambda i: (exact[i] - int(exact[i]), lengths[i]), reverse=True)
        for i in order[:extra]:
            counts[i] += 1
        extra = 0
    return counts


def _gray(image: Image.Image) -> np.ndarray:
    return np.asarray(image.convert("L"), dtype=np.float32)


def _sharpness(gray: np.ndarray) -> float:
    if gray.shape[0] < 3 or gray.shape[1] < 3:
        return 0.0
    lap = (
        gray[:-2, 1:-1] + gray[2:, 1:-1] + gray[1:-1, :-2] + gray[1:-1, 2:] - 4.0 * gray[1:-1, 1:-1]
    )
    return float(lap.var())


def _scale(values: Sequence[float]) -> list[int]:
    peak = max(values, default=0.0)
    if peak <= 0.0:
        return [0] * len(values)
    return [min(100, max(0, int(round(v * 100.0 / peak)))) for v in values]


def _capture(task: _Task, tmp_dir: Path) -> tuple[Image.Image, float, float] | None:
    """Read one photo or extract two video frames 0.25 s apart in a single ffmpeg call."""
    if task.second is None:
        try:
            image = open_photo(task.path)
            image.thumbnail((_FRAME_SIDE, _FRAME_SIDE), Image.Resampling.LANCZOS)
            return image, 0.0, _sharpness(_gray(image))
        except (ArtError, OSError) as exc:
            log.warning("skipping unreadable photo %s: %s", task.path.name, exc)
            return None

    filters = [
        "setpts=PTS-STARTPTS",
        "fps=4",
        f"scale='min(iw,{_FRAME_SIDE})':'min(ih,{_FRAME_SIDE})'"
        ":force_original_aspect_ratio=decrease:force_divisible_by=2",
    ]
    if task.hdr:
        filters.append(HDR_TONEMAP)
    pattern = tmp_dir / f"m{task.index}_%d.jpg"
    try:
        run_ffmpeg(
            [
                "-y",
                "-ss",
                f"{max(0.0, task.second):.3f}",
                "-i",
                str(task.path),
                "-vf",
                ",".join(filters),
                "-frames:v",
                "2",
                "-q:v",
                "3",
                "-map_metadata",
                "-1",
                str(pattern),
            ]
        )
    except FFmpegError as exc:
        log.warning("skipping unreadable moment %.2fs of %s: %s", task.second, task.path.name, exc)
        return None

    p1, p2 = tmp_dir / f"m{task.index}_1.jpg", tmp_dir / f"m{task.index}_2.jpg"
    if not p1.is_file() or p1.stat().st_size == 0:
        log.warning("skipping missing frame at %.2fs of %s", task.second, task.path.name)
        return None
    try:
        with Image.open(p1) as raw:
            first = raw.convert("RGB")
        g1 = _gray(first)
        sharp = _sharpness(g1)
        motion = 0.0
        if p2.is_file() and p2.stat().st_size > 0:
            with Image.open(p2) as raw:
                g2 = _gray(raw.convert("RGB"))
            if g1.shape == g2.shape:
                motion = float(np.mean(np.abs(g1 - g2)))
        return first, motion, sharp
    except OSError as exc:
        log.warning("skipping corrupt frame at %.2fs of %s: %s", task.second, task.path.name, exc)
        return None


def _label(shot: Shot) -> str:
    if shot.second is None:
        return str(shot.piece)
    mins, rem = divmod(round(shot.second, 1), 60.0)
    return f"{shot.piece} · {int(mins)}:{rem:04.1f}"


def _render_sheet(items: Sequence[tuple[Shot, Image.Image]], font: Any) -> bytes:
    """Render up to ``CELLS`` shots into one JPEG contact sheet."""
    rows = math.ceil(len(items) / _COLS)
    width = _COLS * _CELL_W + (_COLS + 1) * _PAD
    height = rows * _CELL_H + (rows + 1) * _PAD
    sheet = Image.new("RGB", (width, height), _BG_RGB)
    draw = ImageDraw.Draw(sheet)

    for idx, (shot, image) in enumerate(items):
        row, col = divmod(idx, _COLS)
        x = _PAD + col * (_CELL_W + _PAD)
        y = _PAD + row * (_CELL_H + _PAD)
        draw.rectangle((x, y, x + _CELL_W - 1, y + _IMG_H - 1), fill=_TILE_RGB)
        fitted = ImageOps.contain(image, (_CELL_W, _IMG_H), method=Image.Resampling.LANCZOS)
        sheet.paste(fitted, (x + (_CELL_W - fitted.width) // 2, y + (_IMG_H - fitted.height) // 2))
        draw.text(
            (x + _CELL_W / 2, y + _IMG_H + _LABEL_H / 2),
            _label(shot),
            fill=_TEXT_RGB,
            font=font,
            anchor="mm",
        )

    buf = io.BytesIO()
    sheet.save(buf, format="JPEG", quality=86)
    return buf.getvalue()


def _build_look(tasks: Sequence[_Task]) -> Look:
    if not tasks:
        return Look(sheets=[], shots=[])

    with tempfile.TemporaryDirectory(prefix="bscode-look-") as tmp:
        tmp_dir = Path(tmp)
        with ThreadPoolExecutor(max_workers=_WORKERS) as pool:
            results = list(pool.map(lambda t: _capture(t, tmp_dir), tasks))

    kept = [(t, res) for t, res in zip(tasks, results, strict=True) if res is not None]
    if not kept:
        return Look(sheets=[], shots=[])

    motions = _scale([res[1] for _, res in kept])
    sharpnesses = _scale([res[2] for _, res in kept])
    shots = [
        Shot(piece=t.piece, second=t.second, motion=m, sharpness=s)
        for (t, _), m, s in zip(kept, motions, sharpnesses, strict=True)
    ]
    images = [res[0] for _, res in kept]
    font = ImageFont.load_default(size=22)
    paired = list(zip(shots, images, strict=True))
    sheets = [_render_sheet(paired[i : i + CELLS], font) for i in range(0, len(paired), CELLS)]
    return Look(sheets=sheets, shots=shots)


def batch_look(svc: Services, assets: Sequence[tuple[int, ArtAsset]]) -> Look:
    """One cell per photo and three moments (10%, 50%, 90%) per video."""
    probes = _probe_videos(svc, assets)
    tasks: list[_Task] = []
    for piece, asset in assets:
        path = original_path(svc, asset)
        if asset.kind != "video":
            tasks.append(_Task(len(tasks), piece, path, None, False))
            continue
        info = probes.get(path)
        if info is None or info["duration"] <= 0:
            continue
        duration = info["duration"]
        for frac in (0.1, 0.5, 0.9):
            tasks.append(_Task(len(tasks), piece, path, duration * frac, info["hdr"]))
    return _build_look(tasks)


def crop_area(image: Image.Image, area: Area) -> Image.Image:
    """Crop ``area`` (0..1 fractions) from ``image``, clamped to at least one pixel."""
    w, h = image.size
    left = max(0, min(w - 1, round(area.left * w)))
    top = max(0, min(h - 1, round(area.top * h)))
    right = max(left + 1, min(w, round(area.right * w)))
    bottom = max(top + 1, min(h, round(area.bottom * h)))
    return image.crop((left, top, right, bottom))


def _draw_ruler(
    image: Image.Image,
    *,
    side: int,
    tick_step: int,
    label_step: int,
    title: str | None = None,
    title_font: Any = None,
    tick_font: Any = None,
) -> bytes:
    """Render ``image`` scaled to ``side`` px long side with 0-100 top and left rulers."""
    fitted = ImageOps.contain(image, (side, side), method=Image.Resampling.LANCZOS)
    pw, ph = fitted.size
    x0 = _RULER_LEFT
    y0 = _RULER_TOP if title is not None else _RULER_TOP_BAND
    if tick_font is None:
        tick_font = ImageFont.load_default(size=18)

    canvas = Image.new(
        "RGB",
        (x0 + pw + _RULER_PAD, y0 + ph + _RULER_PAD),
        _BG_RGB,
    )
    canvas.paste(fitted, (x0, y0))
    draw = ImageDraw.Draw(canvas)

    if title is not None:
        draw.text(
            (x0, _RULER_HEADER_H / 2),
            title,
            fill=_TEXT_RGB,
            font=title_font or ImageFont.load_default(size=22),
            anchor="lm",
        )
    draw.line((x0, y0 - 1, x0 + pw - 1, y0 - 1), fill=_TICK_RGB, width=1)
    draw.line((x0 - 1, y0, x0 - 1, y0 + ph - 1), fill=_TICK_RGB, width=1)

    for pct in range(0, 101, tick_step):
        major = pct % label_step == 0
        tick_len = _RULER_MAJOR_TICK if major else _RULER_MINOR_TICK
        color = _TEXT_RGB if major else _TICK_RGB
        width = 2 if major else 1

        tx = x0 + round(pct * max(0, pw - 1) / 100)
        draw.line((tx, y0 - 1, tx, y0 - 1 - tick_len), fill=color, width=width)
        if major:
            draw.text(
                (tx, y0 - 1 - tick_len - 4),
                str(pct),
                fill=_TEXT_RGB,
                font=tick_font,
                anchor="mb",
            )

        ty = y0 + round(pct * max(0, ph - 1) / 100)
        draw.line((x0 - 1, ty, x0 - 1 - tick_len, ty), fill=color, width=width)
        if major:
            draw.text(
                (x0 - 1 - tick_len - 6, ty),
                str(pct),
                fill=_TEXT_RGB,
                font=tick_font,
                anchor="rm",
            )

    buf = io.BytesIO()
    canvas.save(buf, format="JPEG", quality=86)
    return buf.getvalue()


def work_ruler(path: Path, area: Area) -> bytes:
    """Render ``area`` of a photo at 1400 px long side with 5-step ticks and 10-step labels."""
    return _draw_ruler(
        crop_area(open_photo(path), area),
        side=_WORK_RULER_SIDE,
        tick_step=5,
        label_step=10,
    )


def _render_ruler(piece: int, path: Path, title_font: Any, tick_font: Any) -> bytes | None:
    """Render one complete photo (~1000 px long side) with 0-100 top and left rulers outside it."""
    try:
        image = open_photo(path)
    except (ArtError, OSError) as exc:
        log.warning("skipping unreadable photo %s: %s", path.name, exc)
        return None
    return _draw_ruler(
        image,
        side=_RULER_PHOTO_SIDE,
        tick_step=10,
        label_step=20,
        title=f"piece {piece}",
        title_font=title_font,
        tick_font=tick_font,
    )


def _build_rulers(photos: Sequence[tuple[int, Path]]) -> list[bytes]:
    if not photos:
        return []
    title_font = ImageFont.load_default(size=22)
    tick_font = ImageFont.load_default(size=18)
    with ThreadPoolExecutor(max_workers=_WORKERS) as pool:
        rendered = list(
            pool.map(lambda item: _render_ruler(item[0], item[1], title_font, tick_font), photos)
        )
    return [data for data in rendered if data is not None]


def edit_look(svc: Services, assets: Sequence[tuple[int, ArtAsset]]) -> Look:
    """Up to ``MAX_SHOTS`` cells shared across photos (1 each) and videos by length."""
    probes = _probe_videos(svc, assets)
    video_slots: list[int] = []
    video_lengths: list[float] = []
    photo_count = 0
    for idx, (_, asset) in enumerate(assets):
        if asset.kind != "video":
            photo_count += 1
            continue
        info = probes.get(original_path(svc, asset))
        if info is not None and info["duration"] > 0:
            video_slots.append(idx)
            video_lengths.append(info["duration"])

    photo_limit = min(photo_count, MAX_SHOTS)
    counts = _share_cells(video_lengths, MAX_SHOTS - photo_limit)
    per_index = dict(zip(video_slots, counts, strict=True))

    tasks: list[_Task] = []
    ruler_photos: list[tuple[int, Path]] = []
    photos_added = 0
    for idx, (piece, asset) in enumerate(assets):
        path = original_path(svc, asset)
        if asset.kind != "video":
            if photos_added < photo_limit:
                tasks.append(_Task(len(tasks), piece, path, None, False))
                photos_added += 1
            if len(ruler_photos) < _MAX_RULERS:
                ruler_photos.append((piece, path))
            continue
        count = per_index.get(idx, 0)
        info = probes.get(path)
        if count <= 0 or info is None:
            continue
        duration = info["duration"]
        for k in range(count):
            second = (k + 0.5) * duration / count
            tasks.append(_Task(len(tasks), piece, path, second, info["hdr"]))
    look = _build_look(tasks)
    rulers = _build_rulers(ruler_photos)
    return replace(look, rulers=rulers)
