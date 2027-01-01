"""Photos and clips made on the spot for the art tests. Nothing here leaves the machine."""

from __future__ import annotations

import json
import struct
import wave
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


def solid(path: Path, color: tuple[int, int, int], seconds: float = 3, size=(160, 120)) -> Path:
    """A clip of one color, to know from which clip a frame comes."""
    shade = f"color=c=0x{color[0]:02x}{color[1]:02x}{color[2]:02x}:size={size[0]}x{size[1]}:rate=30"
    encode = ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
    run_ffmpeg(["-y", "-f", "lavfi", "-t", str(seconds), "-i", shade, *encode, str(path)])
    return path


SONG_RATE = 22_050


def song(bpm: float, seconds: float, *, soft: bool = False, seed: int = 0):
    """Samples of a made-up song and the second of each of its beats. ``soft`` has no drums."""
    rng = np.random.default_rng(seed)
    out = rng.normal(0, 0.004, round(seconds * SONG_RATE))
    beat = 60 / bpm
    beats = np.arange(rng.uniform(0.1, 0.6), seconds - 0.3, beat)
    hit = np.arange(SONG_RATE // 4) / SONG_RATE
    kick = np.sin(2 * np.pi * (50 + 80 * np.exp(-hit * 30)) * hit) * np.exp(-hit * 12)
    noise = rng.normal(0, 1, len(hit))

    def add(second: float, sound: np.ndarray) -> None:
        at = round(second * SONG_RATE)
        room = out[at : at + len(sound)]
        room += sound[: len(room)]

    for n, second in enumerate(beats):
        if not soft:
            add(second, kick * (0.3 if n % 2 else 0.9))
            if n % 2:
                add(second, 0.4 * noise * np.exp(-hit * 22))
            for part in (0, 0.5):
                add(second + part * beat, 0.12 * noise * np.exp(-hit * 70))
        if soft or n % 4 == 0:
            tone = 220 * 2 ** (rng.choice([0, 3, 5, 7, -2]) / 12)
            t = np.arange(round(beat * (1.5 if soft else 4) * SONG_RATE)) / SONG_RATE
            chord = sum(np.sin(2 * np.pi * tone * k * t) for k in (1, 1.26, 1.5, 2))
            add(second, 0.09 * chord * np.exp(-t * 1.8) * np.minimum(1, t * 60))
    return out.astype(np.float32), beats


def save_song(path: Path, samples: np.ndarray) -> Path:
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(SONG_RATE)
        out.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    return path


def quick_edits(monkeypatch) -> list[list]:
    """Small pictures and a look without ffmpeg, to go fast. Holds the takes of every video."""
    from bscode_studio.art import edit, prepare
    from bscode_studio.art.look import Look, Shot

    made: list[list] = []
    real = prepare.join_takes

    def small(takes, out, size, work):
        assert size == prepare.REEL_SIZE
        made.append(list(takes))
        return real(takes, out, (90, 160), work)

    def look(svc, assets):
        return Look([b"sheet"], [Shot(n, 4.0, 20, 90) for n, a in assets if a.kind == "video"])

    monkeypatch.setattr(prepare, "join_takes", small)
    monkeypatch.setattr(edit, "edit_look", look)
    return made


def saved_plan(svc, batch_id: str, options: list[dict]) -> str:
    """A proposal that is ready, without asking anyone."""
    from bscode_studio.db.models import ArtPlan, new_id
    from bscode_studio.domain.enums import PlanState

    plan = ArtPlan(id=new_id(), batch_id=batch_id, state=PlanState.ready, source="claude")
    plan.options = options
    plan.created_at = plan.updated_at = svc.clock()
    plan_id = plan.id
    with svc.session_factory() as session:
        session.add(plan)
        session.commit()
    return plan_id
