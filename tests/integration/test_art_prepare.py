"""Copies ready for each network: whole artworks, right sizes, nothing about the place."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from bscode_studio.art.intake import ArtError
from bscode_studio.art.prepare import (
    CAROUSEL_VIDEO_MAX,
    PAPER,
    REEL_MAX,
    REEL_SIZE,
    fit_photo,
    fit_video,
    frame_ratio,
    frame_size,
    video_frame,
)
from bscode_studio.voice.clean import run_ffmpeg
from tests.art_support import (
    CORNERS,
    artwork,
    clip,
    close,
    frame,
    media,
    p3_profile,
    phone_exif,
    texture,
)

pytestmark = pytest.mark.render
PAPER_RGB = (0xF7, 0xF3, 0xEA)
SMALL = (108, 192)


def test_limits():
    assert (PAPER, REEL_SIZE, REEL_MAX, CAROUSEL_VIDEO_MAX) == ("#F7F3EA", (1080, 1920), 90.0, 55.0)


@pytest.mark.parametrize(
    ("size", "ratio"), [((1000, 1000), 1.0), ((1000, 3000), 0.8), ((3500, 1000), 1.91)]
)
def test_frame_ratio(size, ratio):
    assert frame_ratio(*size) == ratio


@pytest.mark.parametrize("ratio", [0.8, 1.0, 1.3333, 1.91])
@pytest.mark.parametrize("width", [1080, 1440, 1234])
def test_frame_size_never_leaves_the_limits(ratio, width):
    w, h = frame_size(ratio, width)
    assert w % 2 == 0 and h % 2 == 0 and abs(w - width) <= 1
    assert 0.8 <= w / h <= 1.91 and w / h == pytest.approx(ratio, abs=0.01)


def _inside(image: Image.Image) -> Image.Image:
    """The part that is not paper margin."""
    away = np.abs(np.asarray(image, np.int16) - np.array(PAPER_RGB)).max(axis=2) > 25
    rows, cols = np.flatnonzero(away.any(axis=1)), np.flatnonzero(away.any(axis=0))
    # Plain ints: Pillow 13.1 does not take the ones of NumPy.
    box = (int(cols[0]), int(rows[0]), int(cols[-1]) + 1, int(rows[-1]) + 1)
    return image.crop(box)


def _corners(image: Image.Image) -> list[tuple[int, ...]]:
    x, y = image.width // 20, image.height // 20
    spots = ((x, y), (-x, y), (x, -y), (-x, -y))
    return [image.getpixel((a % image.width, b % image.height)) for a, b in spots]


@pytest.mark.parametrize("size", [(600, 1800), (2100, 600), (1000, 1000)])
@pytest.mark.parametrize("ratio", [0.8, 1.91])
def test_an_artwork_is_never_cropped(tmp_path, size, ratio):
    src = tmp_path / "a.png"
    artwork(*size).save(src)
    out = Image.open(fit_photo(src, tmp_path / "out.jpg", ratio))
    assert out.width / out.height == pytest.approx(ratio, abs=0.01)
    inner = _inside(out)
    assert inner.width / inner.height == pytest.approx(size[0] / size[1], rel=0.02)
    assert all(close(got, want) for got, want in zip(_corners(inner), CORNERS, strict=True))
    left = np.flatnonzero((np.abs(np.asarray(out, np.int16) - PAPER_RGB).max(axis=2) > 25).any(0))
    assert abs(left[0] - (out.width - 1 - left[-1])) <= 2  # centered


def test_crop_only_when_asked(tmp_path):
    src = tmp_path / "a.png"
    Image.new("RGB", (600, 1800), (30, 60, 190)).save(src)
    out = Image.open(fit_photo(src, tmp_path / "out.jpg", 0.8, crop=True))
    assert _inside(out).size == out.size


@pytest.mark.parametrize("size", [(300, 375), (1200, 1500), (4000, 5000)])
def test_photo_limits(tmp_path, size):
    src = tmp_path / "a.jpg"
    photo = texture(3, size)
    photo.save(src, quality=95, exif=phone_exif(1), icc_profile=p3_profile())
    before = src.read_bytes()
    path = fit_photo(src, tmp_path / "sub" / "out.jpg", 0.8)
    out = Image.open(path)
    assert (out.format, out.mode) == ("JPEG", "RGB")
    assert 1080 <= out.width <= 1440 and out.width == min(1440, max(1080, size[0]))
    assert len(out.getexif()) == 0 and "icc_profile" not in out.info
    assert src.read_bytes() == before


def test_a_very_detailed_photo_stays_under_eight_megabytes(tmp_path, monkeypatch):
    src = tmp_path / "a.png"
    noise = np.random.default_rng(1).integers(0, 255, (1800, 1440, 3), dtype=np.uint8)
    Image.fromarray(noise).save(src, compress_level=1)
    monkeypatch.setattr("bscode_studio.art.prepare.MAX_PHOTO_BYTES", 1_500_000)
    assert fit_photo(src, tmp_path / "out.jpg", 0.8).stat().st_size <= 1_500_000


def test_reel_file(tmp_path):
    src = clip(tmp_path / "a.mp4", 5, (320, 180), location=True)
    assert "location" in str(media(src)["format"]["tags"])
    out = tmp_path / "sub" / "final.mp4"
    assert fit_video(src, out, REEL_SIZE) == pytest.approx(5, abs=0.1)
    found = media(out)
    video, audio = found["video"], found["audio"]
    assert (video["codec_name"], video["pix_fmt"]) == ("h264", "yuv420p")
    assert (video["width"], video["height"]) == REEL_SIZE
    assert (video["r_frame_rate"], video["avg_frame_rate"]) == ("30/1", "30/1")
    assert (audio["codec_name"], audio["sample_rate"], audio["channels"]) == ("aac", "48000", 2)
    tags = str([found["format"]["tags"], video.get("tags"), audio.get("tags")]).lower()
    assert "location" not in tags and "14.1" not in tags
    head = out.read_bytes()
    assert head.index(b"moov") < head.index(b"mdat")  # starts without downloading it whole
    packets = run_ffmpeg(
        ["-v", "error", "-select_streams", "v:0", "-skip_frame", "nokey"]
        + ["-show_entries", "frame=pts_time", "-of", "csv=p=0", str(out)],
        binary="ffprobe",
    )
    keys = [float(line.strip(",")) for line in packets.split()]
    assert max(b - a for a, b in zip(keys, keys[1:], strict=False)) <= 2.05
    shot = frame(out, 2, tmp_path / "f.png")
    assert close(shot.getpixel((540, 60)), PAPER_RGB) and close(
        shot.getpixel((540, 1860)), PAPER_RGB
    )
    assert not list(out.parent.glob("*.part*"))


def test_a_phone_video_stays_upright_and_can_fill(tmp_path):
    src = clip(tmp_path / "a.mp4", 4, turned=True, source="color")
    fit_video(src, tmp_path / "o.mp4", SMALL)
    shot = frame(tmp_path / "o.mp4", 1, tmp_path / "f.png")
    assert _inside(shot).height > _inside(shot).width
    fit_video(src, tmp_path / "c.mp4", SMALL, crop=True)
    shot = frame(tmp_path / "c.mp4", 1, tmp_path / "f.png")
    assert _inside(shot).size == SMALL


def test_length(tmp_path):
    src = clip(tmp_path / "a.mp4", 100)
    out = tmp_path / "o.mp4"
    assert fit_video(src, out, SMALL) == pytest.approx(90, abs=0.1)
    assert float(media(out)["format"]["duration"]) == pytest.approx(90, abs=0.15)
    assert fit_video(src, out, SMALL, start=10, end=25) == pytest.approx(15, abs=0.1)
    assert float(media(out)["format"]["duration"]) == pytest.approx(15, abs=0.15)
    carousel = fit_video(src, out, SMALL, limit=CAROUSEL_VIDEO_MAX)
    assert carousel == pytest.approx(55, abs=0.1)
    found = media(out)
    assert float(found["format"]["duration"]) <= 55.1 and found["audio"] is not None
    for start, end in ((10, 12), (99, None), (120, None), (30, 20)):
        with pytest.raises(ArtError, match="3 segundos"):
            fit_video(src, tmp_path / "no.mp4", SMALL, start=start, end=end)
    assert not (tmp_path / "no.mp4").exists()


@pytest.mark.parametrize("tone_seconds", [None, 2])
def test_there_is_always_sound_until_the_end(tmp_path, tone_seconds):
    tone = None if tone_seconds is None else 440
    src = clip(tmp_path / "a.mp4", 5, tone=tone, tone_seconds=tone_seconds)
    fit_video(src, tmp_path / "o.mp4", SMALL)
    audio = media(tmp_path / "o.mp4")["audio"]
    assert float(audio["duration"]) == pytest.approx(5, abs=0.15)


def test_a_phone_hdr_video_becomes_a_normal_one(tmp_path):
    hdr = ("-c:v", "libx265", "-preset", "ultrafast", "-pix_fmt", "yuv420p10le")
    colors = "colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc"
    hdr += ("-x265-params", f"log-level=error:{colors}")
    src = clip(tmp_path / "a.mp4", 4, source="color", encode=hdr)
    fit_video(src, tmp_path / "o.mp4", SMALL)
    video = media(tmp_path / "o.mp4")["video"]
    assert (video["pix_fmt"], video["color_transfer"]) == ("yuv420p", "bt709")
    assert (video["color_primaries"], video["color_space"]) == ("bt709", "bt709")


def test_video_frame(tmp_path):
    src = clip(tmp_path / "a.mp4", 4, turned=True)
    image = Image.open(video_frame(src, tmp_path / "sub" / "c.jpg", 1.5))
    assert (image.format, image.size) == ("JPEG", (120, 160))
    late = Image.open(video_frame(src, tmp_path / "d.jpg", 60))  # past the end: the last one
    assert late.size == (120, 160)


def test_an_unreadable_video_says_so(tmp_path):
    bad = tmp_path / "a.mp4"
    bad.write_bytes(b"nada")
    with pytest.raises(ArtError):
        fit_video(bad, tmp_path / "o.mp4", SMALL)
    assert not (tmp_path / "o.mp4").exists()
