"""AI backdrops of one draft on disk: ``visuals.json`` and the files under ``visuals/``.

Whatever arrives (an engine's file or an upload) is decoded and written again by Pillow or
ffmpeg, so the renderer only ever opens files made here."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path

from PIL import Image, ImageChops, ImageOps

from bscode_studio.files import put_in_place
from bscode_studio.visuals.spec import VisualError
from bscode_studio.voice.clean import FFmpegError, run_ffmpeg

log = logging.getLogger(__name__)

VISUALS_JSON = "visuals.json"
VISUALS_DIR = "visuals"
IMAGE_SIZE = (1080, 1920)
CLIP_SIZE = (540, 960)
CLIP_FPS = 16
MAX_CLIP_FRAMES = 80
MAX_PIXELS = 50_000_000  # a phone photo fits; a decompression bomb does not
_BEAT_ID = re.compile(r"[A-Za-z0-9_-]{1,20}")


@dataclass(frozen=True)
class Visual:
    beat_id: str
    engine: str  # "gemini", "huggingface", "gemini+huggingface" or "upload"
    subject: str = ""
    motion: str = ""
    note: str = ""  # Spanish, shown in the panel: why something was left out
    frames: int = 0  # 0 = still picture
    style: str = ""  # how it is drawn; in one by Claude, "3d" or "2d"
    move: str = ""  # how it moves; with no frames, the studio moves the picture itself


def valid_beat_id(beat_id: str) -> bool:
    return bool(_BEAT_ID.fullmatch(beat_id))


def _folder(mdir: Path, beat_id: str) -> Path:
    if not valid_beat_id(beat_id):
        raise ValueError(f"invalid beat id {beat_id!r}")
    return Path(mdir) / VISUALS_DIR


def image_path(mdir: Path, beat_id: str) -> Path:
    return _folder(mdir, beat_id) / f"{beat_id}.jpg"


def frames_dir(mdir: Path, beat_id: str) -> Path:
    return _folder(mdir, beat_id) / beat_id


def _has_files(mdir: Path, visual: Visual) -> bool:
    if not image_path(mdir, visual.beat_id).is_file():
        return False
    last = frames_dir(mdir, visual.beat_id) / f"{visual.frames:04d}.jpg"
    return visual.frames == 0 or last.is_file()


def _parse(beat_id: str, raw: object) -> Visual | None:
    if not isinstance(raw, dict) or raw.get("beat_id") != beat_id or not valid_beat_id(beat_id):
        return None
    try:
        visual = Visual(**raw)
    except TypeError:
        return None
    texts = (
        visual.engine,
        visual.subject,
        visual.motion,
        visual.note,
        visual.style,
        visual.move,
    )
    frames = visual.frames
    if not all(isinstance(t, str) for t in texts) or type(frames) is not int:
        return None
    return visual if 0 <= frames <= MAX_CLIP_FRAMES else None


def load_visuals(mdir: Path) -> dict[str, Visual]:
    """Backdrops whose files exist; a missing or broken list means none."""
    path = Path(mdir) / VISUALS_JSON
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        log.warning("ignoring unreadable %s: %s", path, type(exc).__name__)
        return {}
    if not isinstance(data, dict):
        return {}
    parsed = {beat_id: _parse(beat_id, raw) for beat_id, raw in data.items()}
    return {k: v for k, v in parsed.items() if v is not None and _has_files(mdir, v)}


def save_visuals(mdir: Path, visuals: Mapping[str, Visual]) -> None:
    mdir = Path(mdir)
    mdir.mkdir(parents=True, exist_ok=True)
    text = json.dumps({k: asdict(v) for k, v in visuals.items()}, ensure_ascii=False, indent=2)
    part = mdir / f"{VISUALS_JSON}.part"
    part.write_text(text, encoding="utf-8")
    os.replace(part, mdir / VISUALS_JSON)


def _over_background(img: Image.Image, bg: str) -> Image.Image:
    """Per channel, the lighter of the picture and ``bg``: black becomes the brand colour."""
    return ImageChops.lighter(img, Image.new("RGB", img.size, bg))


def ingest_image(
    src: Path,
    mdir: Path,
    beat_id: str,
    bg: str,
    prepare: Callable[[Image.Image], Image.Image] = lambda img: img,
) -> None:
    """Fit ``src`` to the frame (cropped from the centre) as the backdrop of ``beat_id``.
    ``prepare`` gets the picture at its final size."""
    out = image_path(mdir, beat_id)
    try:
        with Image.open(src, formats=("PNG", "JPEG", "WEBP")) as img:
            if img.width * img.height > MAX_PIXELS:
                raise VisualError("La imagen es demasiado grande.")
            upright = ImageOps.exif_transpose(img).convert("RGB")
        fitted = prepare(ImageOps.fit(upright, IMAGE_SIZE, Image.Resampling.LANCZOS))
        fitted = _over_background(fitted, bg)
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
        raise VisualError("El archivo no es una imagen PNG, JPG o WebP válida.") from exc
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_suffix(".part")
    fitted.save(part, format="JPEG", quality=92)
    put_in_place(part, out)


def ingest_clip(
    src: Path,
    mdir: Path,
    beat_id: str,
    bg: str,
    prepare: Callable[[Image.Image], Image.Image] = lambda img: img,
    size: tuple[int, int] = CLIP_SIZE,
) -> int:
    """Turn ``src`` into numbered frames, so the render can jump to any of them.
    ``prepare`` gets each one, in order, at ``size``; what it returns is stored as it is.

    Returns how many were written. The previous frames stay if ``src`` cannot be read."""
    out = frames_dir(mdir, beat_id)
    out.parent.mkdir(parents=True, exist_ok=True)
    width, height = size
    fit = (
        f"fps={CLIP_FPS},scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,"
        f"crop={width}:{height}"
    )
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=".clip-") as tmp:
        raw, done = Path(tmp) / "raw", Path(tmp) / "done"
        raw.mkdir()
        done.mkdir()
        args = ["-v", "error", "-i", str(Path(src).resolve()), "-map", "0:v:0", "-an", "-vf", fit]
        try:
            run_ffmpeg([*args, "-frames:v", str(MAX_CLIP_FRAMES), str(raw / "%04d.png")])
        except FFmpegError as exc:
            raise VisualError("El archivo no es un video válido.") from exc
        names = sorted(raw.glob("*.png"))
        if not names:
            raise VisualError("El video no tiene imágenes.")
        for frame in names:
            with Image.open(frame) as img:
                merged = _over_background(prepare(img.convert("RGB")), bg)
            merged.save(done / f"{frame.stem}.jpg", quality=88)
        shutil.rmtree(out, ignore_errors=True)
        os.replace(done, out)
    return len(names)


def drop_files(mdir: Path, beat_id: str) -> None:
    shutil.rmtree(frames_dir(mdir, beat_id), ignore_errors=True)
    image_path(mdir, beat_id).unlink(missing_ok=True)
