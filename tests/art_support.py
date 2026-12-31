"""Photos and clips made on the spot for the art tests. Nothing here leaves the machine."""

from __future__ import annotations

import json
import struct
from pathlib import Path

import numpy as np
import pillow_heif
from PIL import Image

from bscode_studio.voice.clean import run_ffmpeg

pillow_heif.register_heif_opener()

RED, GREEN, BLUE, BLACK = (200, 30, 40), (20, 150, 60), (30, 60, 190), (15, 15, 15)
CORNERS = (RED, GREEN, BLUE, BLACK)  # top left, top right, bottom left, bottom right
MIDDLE = (235, 190, 60)


def artwork(width: int, height: int) -> Image.Image:
    """A different color in each corner: if any is missing, the artwork was cropped."""
    image = Image.new("RGB", (width, height), MIDDLE)
    side = min(width, height) // 4
    spots = ((0, 0), (width - side, 0), (0, height - side), (width - side, height - side))
    for color, spot in zip(CORNERS, spots, strict=True):
        image.paste(Image.new("RGB", (side, side), color), spot)
    return image


def texture(seed: int, size: tuple[int, int] = (400, 300)) -> Image.Image:
    """Soft blobs: two seeds look like two different works."""
    rough = np.random.default_rng(seed).integers(0, 255, (6, 8, 3), dtype=np.uint8)
    return Image.fromarray(rough).resize(size, Image.Resampling.BICUBIC)


def phone_exif(orientation: int = 1) -> bytes:
    """What a phone writes: how it was held and where it was taken."""
    exif = Image.Exif()
    exif[0x0112] = orientation
    exif.get_ifd(0x8825).update({1: "N", 2: (14.0, 5.0, 0.0), 3: "W", 4: (87.0, 12.0, 0.0)})
    return exif.tobytes()


def p3_profile() -> bytes:
    """Smallest valid ICC profile with the Display P3 primaries of a phone."""

    def xyz(*values: float) -> bytes:
        return b"XYZ \0\0\0\0" + b"".join(struct.pack(">i", round(v * 65536)) for v in values)

    curve = b"curv\0\0\0\0" + struct.pack(">IH", 1, round(2.2 * 256)) + b"\0\0"
    name = b"Display P3\0"
    tags = {
        b"desc": b"desc\0\0\0\0" + struct.pack(">I", len(name)) + name + b"\0" * 78,
        b"cprt": b"text\0\0\0\0test\0",
        b"wtpt": xyz(0.9642, 1, 0.8249),
        b"rXYZ": xyz(0.51512, 0.24120, -0.00105),
        b"gXYZ": xyz(0.29198, 0.69225, 0.04189),
        b"bXYZ": xyz(0.15710, 0.06657, 0.78407),
        b"rTRC": curve,
        b"gTRC": curve,
        b"bTRC": curve,
    }
    start = 128 + 4 + 12 * len(tags)
    table, body = struct.pack(">I", len(tags)), b""
    for tag, data in tags.items():
        data += b"\0" * (-len(data) % 4)
        table += tag + struct.pack(">II", start + len(body), len(data))
        body += data
    head = struct.pack(">I4sI", start + len(body), b"\0" * 4, 0x02400000) + b"mntrRGB XYZ "
    head += b"\0" * 12 + b"acsp" + b"\0" * 28 + xyz(0.9642, 1, 0.8249)[8:]
    return head.ljust(128, b"\0") + table + body


def clip(
    path: Path,
    seconds: float = 4,
    size: tuple[int, int] = (160, 120),
    *,
    fps: int = 10,
    tone: int | None = 440,
    tone_seconds: float | None = None,
    location: bool = False,
    turned: bool = False,
    source: str = "testsrc2",
    encode: tuple[str, ...] = ("-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"),
) -> Path:
    """A small MP4/MOV. ``turned`` stores it sideways with a rotation mark, like a phone."""
    video = f"{source}={'c=red:' if source == 'color' else ''}size={size[0]}x{size[1]}:rate={fps}"
    args = ["-y", "-f", "lavfi", "-t", str(seconds), "-i", video]
    if tone is not None:
        sine = f"sine=frequency={tone}:sample_rate=48000"
        args += ["-f", "lavfi", "-t", str(tone_seconds or seconds), "-i", sine, "-c:a", "aac"]
    if location:
        args += ["-metadata", "location=+14.1000-087.2000/"]
    flat = path.with_name("flat-" + path.name) if turned else path
    run_ffmpeg([*args, *encode, str(flat)])
    if turned:
        run_ffmpeg(["-y", "-display_rotation", "90", "-i", str(flat), "-c", "copy", str(path)])
        flat.unlink()
    return path


def media(path: Path) -> dict:
    """ffprobe answer with ``video`` and ``audio`` (or None) picked out."""
    raw = run_ffmpeg(
        ["-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        binary="ffprobe",
    )
    data = json.loads(raw)
    for kind in ("video", "audio"):
        data[kind] = next((s for s in data["streams"] if s["codec_type"] == kind), None)
    return data


def frame(path: Path, second: float, out: Path) -> Image.Image:
    run_ffmpeg(["-y", "-ss", str(second), "-i", str(path), "-frames:v", "1", str(out)])
    with Image.open(out) as image:
        return image.convert("RGB")


def close(a: tuple[int, ...], b: tuple[int, ...], margin: int = 14) -> bool:
    return max(abs(x - y) for x, y in zip(a, b, strict=True)) <= margin
