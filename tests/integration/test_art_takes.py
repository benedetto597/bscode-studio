"""Pieces of several clips become one vertical video, each cut on its exact frame."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from bscode_studio.art.framing import WHOLE
from bscode_studio.art.intake import ArtError
from bscode_studio.art.prepare import REEL_SIZE, Take, join_takes
from bscode_studio.voice.clean import run_ffmpeg
from tests.art_support import (
    BLUE,
    CORNERS,
    GREEN,
    RED,
    artwork,
    clip,
    close,
    frame,
    media,
    solid,
)

pytestmark = pytest.mark.render
PAPER_RGB = (0xF7, 0xF3, 0xEA)
SMALL = (108, 192)


@pytest.fixture
def work(tmp_path):
    folder = tmp_path / "work"
    folder.mkdir()
    return folder


def _centers(path, size) -> list[tuple[int, ...]]:
    """The middle pixel of every frame, in order."""
    w, h = size
    raw = path.with_suffix(".rgb")
    run_ffmpeg(
        ["-y", "-i", str(path), "-fps_mode", "passthrough"]
        + ["-vf", f"crop=2:2:{w // 2}:{h // 2},format=rgb24", "-f", "rawvideo", str(raw)]
    )
    pixels = np.fromfile(raw, np.uint8).reshape(-1, 4, 3)
    return [tuple(int(v) for v in p[0]) for p in pixels]


def test_every_cut_lands_on_its_frame(tmp_path, work):
    red, green, blue = (
        solid(tmp_path / f"{n}.mp4", c) for n, c in (("r", RED), ("g", GREEN), ("b", BLUE))
    )
    out = tmp_path / "sub" / "out.mp4"
    takes = [
        Take(red, "video", 1.0, 20),
        Take(green, "video", 0.0, 47),
        Take(blue, "video", 0.5, 31),
    ]
    assert join_takes(takes, out, SMALL, work) == pytest.approx(98 / 30)
    colors = _centers(out, SMALL)
    assert len(colors) == 98
    wanted = [RED] * 20 + [GREEN] * 47 + [BLUE] * 31
    wrong = [n for n, (a, b) in enumerate(zip(colors, wanted, strict=True)) if not close(a, b, 20)]
    assert wrong == []


def test_the_file_is_ready_for_the_sound(tmp_path, work):
    out = tmp_path / "out.mp4"
    join_takes([Take(solid(tmp_path / "r.mp4", RED), "video", 0, 30)] * 3, out, REEL_SIZE, work)
    found = media(out)
    video = found["video"]
    assert found["audio"] is None
    assert (video["codec_name"], video["pix_fmt"]) == ("h264", "yuv420p")
    assert (video["width"], video["height"]) == REEL_SIZE
    assert (video["r_frame_rate"], video["nb_frames"]) == ("30/1", "90")


def _whole(image: Image.Image, width: int, height: int) -> None:
    """The artwork is complete, centered and with its margins of paper."""
    away = np.abs(np.asarray(image, np.int16) - np.array(PAPER_RGB)).max(axis=2) > 25
    rows, cols = np.flatnonzero(away.any(axis=1)), np.flatnonzero(away.any(axis=0))
    # Plain ints: Pillow 13.1 does not take the ones of NumPy.
    box = (int(cols[0]), int(rows[0]), int(cols[-1]) + 1, int(rows[-1]) + 1)
    inner = image.crop(box)
    assert inner.width / inner.height == pytest.approx(width / height, rel=0.03)
    x, y = inner.width // 20, inner.height // 20
    spots = ((x, y), (-x, y), (x, -y), (-x, -y))
    got = [inner.getpixel((a % inner.width, b % inner.height)) for a, b in spots]
    assert all(close(a, b, 24) for a, b in zip(got, CORNERS, strict=True))


def _art_clip(path, size) -> None:
    still = path.with_suffix(".png")
    artwork(*size).save(still)
    encode = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "12", "-pix_fmt", "yuv420p"]
    color = ["-vf", "scale=out_color_matrix=bt709:out_range=tv", "-colorspace", "bt709"]
    run_ffmpeg(
        ["-y", "-loop", "1", "-t", "2", "-i", str(still), *color, *encode, "-r", "30", str(path)]
    )


def test_wide_tall_and_photo_come_out_whole(tmp_path, work):
    wide, tall, photo = (800, 400), (300, 900), (700, 500)
    _art_clip(tmp_path / "wide.mp4", wide)
    _art_clip(tmp_path / "tall.mp4", tall)
    artwork(*photo).save(tmp_path / "photo.png")
    takes = [
        Take(tmp_path / "wide.mp4", "video", 0, 15),
        Take(tmp_path / "photo.png", "photo", 0, 15),
        Take(tmp_path / "tall.mp4", "video", 0.5, 15),
    ]
    out = tmp_path / "out.mp4"
    join_takes(takes, out, REEL_SIZE, work)
    for second, size in ((0.25, wide), (0.75, photo), (1.25, tall)):
        _whole(frame(out, second, tmp_path / "f.png"), *size)


def test_a_rotated_hdr_clip_comes_out_upright_with_its_colors(tmp_path, work):
    colors = "colorprim=bt2020:transfer=arib-std-b67:colormatrix=bt2020nc"
    hdr = ("-c:v", "libx265", "-preset", "ultrafast", "-pix_fmt", "yuv420p10le", "-tag:v", "hvc1")
    hdr += ("-x265-params", f"log-level=error:{colors}")
    phone = clip(tmp_path / "phone.mp4", 3, (320, 180), source="color", encode=hdr, turned=True)
    normal = solid(tmp_path / "g.mp4", GREEN)
    out = tmp_path / "out.mp4"
    join_takes([Take(phone, "video", 0, 15), Take(normal, "video", 0, 15)], out, REEL_SIZE, work)
    first = frame(out, 0.2, tmp_path / "f.png")
    red = first.getpixel((540, 960))
    assert red[0] > 150 and red[1] < 90 and red[2] < 90
    assert close(first.getpixel((540, 20)), red, 20)  # 180x320 upright fills the height
    assert close(frame(out, 0.8, tmp_path / "f.png").getpixel((540, 960)), GREEN, 20)
    assert media(out)["video"]["color_transfer"] == "bt709"


def test_crop_fills_the_frame(tmp_path, work):
    Image.new("RGB", (900, 300), BLUE).save(tmp_path / "p.png")
    solid(tmp_path / "v.mp4", RED, size=(300, 100))
    takes = [
        Take(tmp_path / "p.png", "photo", 0, 10, crop=True),
        Take(tmp_path / "v.mp4", "video", 0, 10, crop=True),
    ]
    out = tmp_path / "out.mp4"
    join_takes(takes, out, SMALL, work)
    for second, color in ((0.1, BLUE), (0.5, RED)):
        image = frame(out, second, tmp_path / "f.png")
        assert all(close(image.getpixel(p), color, 20) for p in ((3, 3), (104, 188)))


def test_a_take_past_the_end_holds_the_last_frame(tmp_path, work):
    red = solid(tmp_path / "r.mp4", RED, seconds=1)
    blue = solid(tmp_path / "b.mp4", BLUE)
    out = tmp_path / "out.mp4"
    join_takes([Take(red, "video", 0.8, 30), Take(blue, "video", 0, 15)], out, SMALL, work)
    colors = _centers(out, SMALL)
    assert len(colors) == 45
    assert close(colors[29], RED, 20) and close(colors[30], BLUE, 20)


def test_a_broken_clip_says_so_and_leaves_nothing(tmp_path, work):
    bad = tmp_path / "bad.mp4"
    bad.write_bytes(b"not a video")
    out = tmp_path / "out.mp4"
    with pytest.raises(ArtError):
        join_takes([Take(bad, "video", 0, 30)], out, SMALL, work)
    assert not out.exists() and list(tmp_path.glob("*.part*")) == []


def test_nothing_to_join(tmp_path, work):
    with pytest.raises(ArtError, match="No pude armar el edit"):
        join_takes([], tmp_path / "out.mp4", SMALL, work)


@pytest.mark.parametrize("size", [(1080, 1920), (270, 480)])
@pytest.mark.parametrize("label", ["bt709", "smpte170m", None])
def test_photos_and_clips_keep_their_colors(tmp_path, work, size, label):
    """Also the clips of apps that drop the label. Players then go by the size."""
    still = tmp_path / "c.png"
    Image.new("RGB", size, RED).save(still)
    matrix = label or ("bt709" if size[0] >= 720 else "smpte170m")
    vf = f"scale=out_color_matrix={matrix}:out_range=tv,format=yuv420p"
    vf += "" if label else ",setparams=colorspace=unknown:color_primaries=unknown:color_trc=unknown"
    video = tmp_path / "c.mp4"
    run_ffmpeg(
        ["-y", "-loop", "1", "-i", str(still), "-vf", vf, "-frames:v", "15", "-c:v", "libx264"]
        + (["-colorspace", label] if label else [])
        + [str(video)]
    )
    out = tmp_path / "out.mp4"
    takes = [Take(video, "video", 0, 10), Take(still, "photo", 0, 10)]
    takes.append(Take(still, "photo", 0, 10, framing=WHOLE))
    join_takes(takes, out, SMALL, work)
    raw = tmp_path / "c.rgb"
    run_ffmpeg(
        ["-y", "-i", str(out), "-vf", "crop=2:2,scale=in_color_matrix=bt709:in_range=tv"]
        + ["-pix_fmt", "rgb24", "-f", "rawvideo", str(raw)]
    )
    colors = np.fromfile(raw, np.uint8).reshape(-1, 4, 3)[:, 0].astype(int)
    assert len(colors) == 30 and np.abs(colors - RED).max() <= 6
