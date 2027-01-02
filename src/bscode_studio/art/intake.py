"""Art batch intake: validate phone photos and videos, store originals, and detect duplicates."""

from __future__ import annotations

import io
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
import pillow_heif
from PIL import Image, ImageCms, ImageColor, ImageOps, UnidentifiedImageError
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from bscode_studio.db.models import ArtAsset, ArtBatch, new_id
from bscode_studio.files import put_in_place
from bscode_studio.pipeline.services import Services
from bscode_studio.voice.clean import FFmpegError, run_ffmpeg

pillow_heif.register_heif_opener()

PAPER = "#F7F3EA"
PAPER_RGB = ImageColor.getrgb(PAPER)
MAX_PIECES = 20
MAX_VIDEO_BYTES = 300 * 1024 * 1024
MAX_PIXELS = 60_000_000
MIN_VIDEO_SECONDS = 3.0
THUMB_SIDE = 480
HDR_TRANSFERS = frozenset({"smpte2084", "arib-std-b67"})
HDR_TONEMAP = (
    "zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,"
    "tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p"
)
UNREADABLE = "No pude leer el archivo: usa JPG, PNG, WebP, HEIC, MP4 o MOV"

_PHOTO_EXTS = {
    "JPEG": ".jpg",
    "MPO": ".jpg",
    "PNG": ".png",
    "WEBP": ".webp",
    "HEIF": ".heic",
}
_HEIF_BRANDS = frozenset({"heic", "heix", "hevc", "hevx", "mif1", "msf1"})
_SRGB_PROFILE = ImageCms.createProfile("sRGB")
_MAX_HAMMING = 6
_FRAME_OUT = "-q:v 2 -map_metadata -1".split()


class ArtError(ValueError):
    """User-facing Spanish error for art intake or preparation failures."""


def batch_dir(svc: Services, batch_id: str) -> Path:
    """Return the storage directory for an art batch."""
    return svc.settings.data_dir / "art" / batch_id


def original_path(svc: Services, asset: ArtAsset) -> Path:
    """Return the path to the untouched original file for an asset."""
    return batch_dir(svc, asset.batch_id) / "originals" / asset.original


def batch_assets(session: Session, batch_id: str) -> list[ArtAsset]:
    """The pieces of a batch in the order they were uploaded."""
    query = select(ArtAsset).where(ArtAsset.batch_id == batch_id)
    return list(session.scalars(query.order_by(ArtAsset.created_at, text("rowid"))))


def create_batch(svc: Services, account_key: str, note: str = "") -> str:
    """Create a new art batch and return its id."""
    batch = ArtBatch(
        id=new_id(),
        account_key=account_key.strip(),
        note=note.strip(),
        created_at=svc.clock(),
    )
    with svc.session_factory() as session:
        session.add(batch)
        session.commit()
    return batch.id


def _to_srgb_rgb(image: Image.Image) -> Image.Image:
    """Convert an already-transposed image to sRGB RGB, flattening transparency over ``PAPER``."""
    icc = image.info.get("icc_profile")
    has_alpha = image.mode in ("RGBA", "LA", "PA", "RGBa") or "transparency" in image.info
    if has_alpha:
        work = image.convert("RGBA")
        if icc:
            try:
                converted = ImageCms.profileToProfile(
                    work,
                    ImageCms.ImageCmsProfile(io.BytesIO(icc)),
                    _SRGB_PROFILE,
                    outputMode="RGBA",
                )
                if converted is not None:
                    work = converted
            except (ImageCms.PyCMSError, OSError, ValueError, TypeError):
                pass
        base = Image.new("RGBA", work.size, (*PAPER_RGB, 255))
        return Image.alpha_composite(base, work).convert("RGB")
    work = image if image.mode in ("RGB", "CMYK", "L") else image.convert("RGB")
    if icc:
        try:
            converted = ImageCms.profileToProfile(
                work,
                ImageCms.ImageCmsProfile(io.BytesIO(icc)),
                _SRGB_PROFILE,
                outputMode="RGB",
            )
            if converted is not None:
                return converted
        except (ImageCms.PyCMSError, OSError, ValueError, TypeError):
            pass
    return work.convert("RGB")


def _decode_photo(path: Path, *, check_format: bool) -> tuple[Image.Image, str]:
    """Validate and fully decode a photo into an upright sRGB RGB image plus canonical extension."""
    try:
        with Image.open(path) as img:
            fmt = img.format or ""
            ext = _PHOTO_EXTS.get(fmt, "")
            if check_format:
                if not ext or (fmt == "WEBP" and getattr(img, "is_animated", False)):
                    raise ArtError(UNREADABLE)
            if img.width * img.height > MAX_PIXELS:
                raise ArtError("La foto es demasiado grande (máximo 60 megapíxeles)")
            # Decode the entire first picture so truncated or corrupt files fail here.
            img.load()
            upright = ImageOps.exif_transpose(img)
            return _to_srgb_rgb(upright), ext
    except ArtError:
        raise
    except Image.DecompressionBombError as exc:
        raise ArtError("La foto es demasiado grande (máximo 60 megapíxeles)") from exc
    except UnidentifiedImageError:
        raise
    except (OSError, ValueError, SyntaxError) as exc:
        raise ArtError(UNREADABLE) from exc


def open_photo(path: Path) -> Image.Image:
    """Open a photo upright in sRGB RGB, compositing any transparency over ``PAPER``."""
    try:
        image, _ = _decode_photo(Path(path), check_format=False)
        return image
    except UnidentifiedImageError as exc:
        raise ArtError(UNREADABLE) from exc


def fingerprint(image: Image.Image) -> str:
    """Return a 64-bit horizontal dHash of ``image`` as 16 lowercase hex digits."""
    small = image.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
    pixels = np.asarray(small, dtype=np.uint8)
    bits = pixels[:, 1:] > pixels[:, :-1]
    value = 0
    for bit in bits.flat:
        value = (value << 1) | int(bit)
    return f"{value:016x}"


def similar(a: str, b: str) -> bool:
    """Return whether two 64-bit hex fingerprints differ by at most 6 bits."""
    return (int(a, 16) ^ int(b, 16)).bit_count() <= _MAX_HAMMING


def probe_video(path: Path, *, require_mp4: bool = False) -> dict[str, Any]:
    """Probe a video with ffprobe and return upright size, duration, audio, ext and color state."""
    try:
        raw = run_ffmpeg(
            ["-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
            binary="ffprobe",
        )
        data = json.loads(raw)
    except (FFmpegError, ValueError) as exc:
        raise ArtError(UNREADABLE) from exc

    fmt = data.get("format") or {}
    tags = fmt.get("tags") or {}
    brand = str(tags.get("major_brand") or "").strip().lower()
    if require_mp4:
        names = set(str(fmt.get("format_name") or "").split(","))
        if not {"mov", "mp4"}.issubset(names) or brand in _HEIF_BRANDS:
            raise ArtError(UNREADABLE)

    streams = data.get("streams") or []
    video = next(
        (
            s
            for s in streams
            if s.get("codec_type") == "video"
            and not (s.get("disposition") or {}).get("attached_pic")
        ),
        None,
    )
    if video is None or not video.get("width") or not video.get("height"):
        raise ArtError(UNREADABLE)

    width, height = int(video["width"]), int(video["height"])
    turn = next(
        (d["rotation"] for d in video.get("side_data_list") or [] if "rotation" in d),
        (video.get("tags") or {}).get("rotate", 0),
    )
    try:
        if int(round(float(turn))) % 180:
            width, height = height, width
    except (TypeError, ValueError):
        pass

    raw_dur = fmt.get("duration") or video.get("duration")
    try:
        duration = float(raw_dur) if raw_dur not in (None, "N/A") else 0.0
    except (TypeError, ValueError):
        duration = 0.0

    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    color_transfer = str(video.get("color_transfer") or "").lower()
    color_space = str(video.get("color_space") or "unknown").lower()
    return {
        "width": width,
        "height": height,
        "duration": duration,
        "has_audio": has_audio,
        "ext": ".mov" if brand == "qt" else ".mp4",
        "hdr": color_transfer in HDR_TRANSFERS,
        # apps like WhatsApp drop the label; players read those clips as bt709 from 720p up
        "unlabeled_hd": color_space == "unknown" and min(width, height) >= 720,
    }


def extract_video_frame(
    src: Path,
    dst: Path,
    second: float,
    duration: float,
    *,
    hdr: bool = False,
    max_side: int | None = None,
) -> None:
    """Write a single upright JPEG frame at ``second`` (or the last frame past the end)."""
    target = max(0.0, float(second))
    filters: list[str] = []
    if max_side:
        filters.append(
            f"scale='min(iw,{max_side})':'min(ih,{max_side})'"
            ":force_original_aspect_ratio=decrease:force_divisible_by=2"
        )
    if hdr:
        filters.append(HDR_TONEMAP)
    vf_args = ["-vf", ",".join(filters)] if filters else []
    if duration <= 0 or target < duration:
        try:
            run_ffmpeg(
                ["-y", "-ss", f"{target:.3f}", "-i", str(src), *vf_args]
                + ["-frames:v", "1", *_FRAME_OUT, "-f", "mjpeg", str(dst)]
            )
            if dst.is_file() and dst.stat().st_size > 0:
                return
        except FFmpegError:
            dst.unlink(missing_ok=True)
    tail = min(1.0, duration) if duration > 0 else 1.0
    try:
        run_ffmpeg(
            ["-y", "-sseof", f"-{tail:.3f}", "-i", str(src), *vf_args]
            + ["-update", "1", *_FRAME_OUT, "-f", "image2", "-c:v", "mjpeg", str(dst)]
        )
    except FFmpegError as exc:
        dst.unlink(missing_ok=True)
        raise ArtError(UNREADABLE) from exc
    if not dst.is_file() or dst.stat().st_size == 0:
        dst.unlink(missing_ok=True)
        raise ArtError(UNREADABLE)


def _check_free_disk(svc: Services) -> None:
    min_gb = svc.settings.min_free_disk_gb
    if min_gb <= 0:
        return
    probe_dir = svc.settings.data_dir
    while not probe_dir.exists() and probe_dir.parent != probe_dir:
        probe_dir = probe_dir.parent
    free = shutil.disk_usage(probe_dir).free
    if free < min_gb * 1024**3:
        free_gb = free / 1024**3
        raise ArtError(
            f"Queda poco espacio en el disco: {free_gb:.1f} GB libres (mínimo {min_gb} GB)"
        )


def _inspect_media(file: Path) -> dict[str, Any]:
    """Identify photo or video by content and compute its dimensions, audio, and fingerprint."""
    if not file.is_file():
        raise ArtError(UNREADABLE)
    try:
        image, ext = _decode_photo(file, check_format=True)
        return {
            "kind": "photo",
            "ext": ext,
            "width": image.width,
            "height": image.height,
            "duration": None,
            "has_audio": False,
            "fingerprint": fingerprint(image),
        }
    except UnidentifiedImageError:
        pass

    if file.stat().st_size > MAX_VIDEO_BYTES:
        raise ArtError("El video pesa más de 300 MB")
    info = probe_video(file, require_mp4=True)
    if info["duration"] < MIN_VIDEO_SECONDS:
        raise ArtError("El video dura menos de 3 segundos")
    with tempfile.TemporaryDirectory() as tmp:
        shot = Path(tmp) / "mid.jpg"
        extract_video_frame(
            file, shot, info["duration"] / 2, info["duration"], hdr=info["hdr"], max_side=320
        )
        fp = fingerprint(open_photo(shot))
    return {
        "kind": "video",
        "ext": info["ext"],
        "width": info["width"],
        "height": info["height"],
        "duration": info["duration"],
        "has_audio": info["has_audio"],
        "fingerprint": fp,
    }


def add_asset(svc: Services, batch_id: str, file: Path) -> str:
    """Validate ``file``, move it into the batch originals folder, and record an ``ArtAsset``."""
    with svc.session_factory() as session:
        batch = session.get(ArtBatch, batch_id)
        if batch is None:
            raise ArtError("Ese lote ya no existe")
        existing = batch_assets(session, batch.id)
    if len(existing) >= MAX_PIECES:
        raise ArtError(f"Un lote admite hasta {MAX_PIECES} piezas")
    _check_free_disk(svc)

    meta = _inspect_media(Path(file))
    similar_to = next(
        (
            a.id
            for a in existing
            if a.kind == meta["kind"] and similar(a.fingerprint, meta["fingerprint"])
        ),
        None,
    )

    asset_id = new_id()
    filename = f"{asset_id}{meta['ext']}"
    dest = batch_dir(svc, batch.id) / "originals" / filename
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.move(str(file), str(dest))
        asset = ArtAsset(
            id=asset_id,
            batch_id=batch.id,
            kind=meta["kind"],
            original=filename,
            width=meta["width"],
            height=meta["height"],
            duration=meta["duration"],
            has_audio=meta["has_audio"],
            fingerprint=meta["fingerprint"],
            similar_to=similar_to,
            created_at=svc.clock(),
        )
        with svc.session_factory() as session:
            session.add(asset)
            session.commit()
    except Exception:
        dest.unlink(missing_ok=True)
        raise
    return asset_id


def thumbnail(svc: Services, asset: ArtAsset) -> Path:
    """Small upright JPEG of a piece, made the first time somebody asks for it."""
    thumb = batch_dir(svc, asset.batch_id) / "thumbs" / f"{asset.id}.jpg"
    if thumb.is_file():
        return thumb
    source = original_path(svc, asset)
    if not source.is_file():
        raise ArtError("Falta el archivo original")
    thumb.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".tmp-", dir=thumb.parent) as tmp:
        part = Path(tmp) / thumb.name
        if asset.kind == "video":
            length = asset.duration or 0.0
            hdr = probe_video(source)["hdr"]
            extract_video_frame(
                source, part, min(1.0, length / 2), length, hdr=hdr, max_side=THUMB_SIDE
            )
        else:
            image = open_photo(source)
            image.thumbnail((THUMB_SIDE, THUMB_SIDE))
            image.info.clear()
            image.save(part, "JPEG", quality=82)
        if not thumb.is_file():  # another request may have been faster, and be sending it
            put_in_place(part, thumb)
    return thumb
