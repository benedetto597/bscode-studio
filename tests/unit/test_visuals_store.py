"""AI backdrops on disk: what comes in is decoded, fitted to the frame and written again."""

from __future__ import annotations

import json
import subprocess

import pytest
from PIL import Image

from bscode_studio.visuals.spec import VisualError
from bscode_studio.visuals.store import (
    MAX_CLIP_FRAMES,
    Visual,
    drop_files,
    frames_dir,
    image_path,
    ingest_clip,
    ingest_image,
    load_visuals,
    save_visuals,
)
from bscode_studio.voice.clean import _resolve

BG = "#0d1117"
BG_RGB = (13, 17, 23)


def _near(pixel, expected, tolerance=6):
    return all(abs(a - b) <= tolerance for a, b in zip(pixel, expected, strict=True))


def _clip(path, seconds=1.0, size="480x832", fps=16, color="black"):
    argv = [_resolve("ffmpeg"), "-v", "error", "-y", "-f", "lavfi"]
    argv += ["-i", f"color={color}:s={size}:r={fps}:d={seconds}", "-pix_fmt", "yuv420p", str(path)]
    subprocess.run(argv, check=True, timeout=60)
    return path


def test_picture_fills_the_frame_and_black_becomes_the_brand_background(tmp_path):
    src = tmp_path / "in.png"
    Image.new("RGB", (756, 1344), "black").save(src)
    ingest_image(src, tmp_path / "m", "b1", BG)
    with Image.open(image_path(tmp_path / "m", "b1")) as img:
        assert (img.format, img.size, img.mode) == ("JPEG", (1080, 1920), "RGB")
        assert _near(img.getpixel((540, 960)), BG_RGB)


def test_wide_picture_is_cropped_from_the_centre_not_stretched(tmp_path):
    src = tmp_path / "in.png"
    img = Image.new("RGB", (1600, 900), "red")
    img.paste((0, 0, 255), (700, 0, 900, 900))
    img.save(src)
    ingest_image(src, tmp_path / "m", "b1", BG)
    with Image.open(image_path(tmp_path / "m", "b1")) as out:
        middle, edge = out.getpixel((540, 960)), out.getpixel((10, 960))
    assert middle[2] > 200 > middle[0]
    assert edge[0] > 200 > edge[2]


def test_sideways_phone_photo_is_turned_upright(tmp_path):
    src = tmp_path / "in.jpg"
    img = Image.new("RGB", (1600, 900), "red")
    img.paste((0, 0, 255), (0, 0, 800, 900))  # left half blue: the top once turned clockwise
    exif = Image.Exif()
    exif[0x0112] = 6
    img.save(src, exif=exif, quality=95)
    ingest_image(src, tmp_path / "m", "b1", BG)
    with Image.open(image_path(tmp_path / "m", "b1")) as out:
        top, bottom = out.getpixel((540, 200)), out.getpixel((540, 1700))
    assert top[2] > 200 > top[0]
    assert bottom[0] > 200 > bottom[2]


@pytest.mark.parametrize("content", [b"", b"<svg xmlns='http://www.w3.org/2000/svg'/>", b"MZ" * 99])
def test_a_file_that_is_not_a_picture_is_refused_and_the_old_one_stays(tmp_path, content):
    mdir, good, bad = tmp_path / "m", tmp_path / "good.png", tmp_path / "bad.png"
    Image.new("RGB", (90, 160), "white").save(good)
    ingest_image(good, mdir, "b1", BG)
    before = image_path(mdir, "b1").read_bytes()
    bad.write_bytes(content)
    with pytest.raises(VisualError):
        ingest_image(bad, mdir, "b1", BG)
    assert image_path(mdir, "b1").read_bytes() == before


def test_clip_becomes_numbered_frames_over_the_brand_background(tmp_path):
    mdir = tmp_path / "m"
    frames = ingest_clip(_clip(tmp_path / "c.mp4"), mdir, "b1", BG)
    files = sorted(p.name for p in frames_dir(mdir, "b1").iterdir())
    assert frames == 16
    assert files == [f"{i:04d}.jpg" for i in range(1, 17)]
    with Image.open(frames_dir(mdir, "b1") / "0001.jpg") as img:
        assert img.size == (540, 960)
        assert _near(img.getpixel((270, 480)), BG_RGB)


def test_long_clip_is_cut_and_its_old_frames_do_not_linger(tmp_path):
    mdir = tmp_path / "m"
    assert ingest_clip(_clip(tmp_path / "l.mp4", 8, "90x160"), mdir, "b1", BG) == MAX_CLIP_FRAMES
    assert ingest_clip(_clip(tmp_path / "s.mp4", 0.5, "90x160"), mdir, "b1", BG) == 8
    assert len(list(frames_dir(mdir, "b1").iterdir())) == 8


def test_a_broken_clip_is_refused_and_the_old_frames_stay(tmp_path):
    mdir, bad = tmp_path / "m", tmp_path / "bad.mp4"
    ingest_clip(_clip(tmp_path / "c.mp4", 0.5, "90x160"), mdir, "b1", BG)
    bad.write_bytes(b"not a video")
    with pytest.raises(VisualError):
        ingest_clip(bad, mdir, "b1", BG)
    assert len(list(frames_dir(mdir, "b1").iterdir())) == 8


def test_visuals_survive_a_round_trip_only_while_their_files_exist(tmp_path):
    mdir, src = tmp_path / "m", tmp_path / "in.png"
    Image.new("RGB", (90, 160), "white").save(src)
    for beat in ("b1", "b2"):
        ingest_image(src, mdir, beat, BG)
    ingest_clip(_clip(tmp_path / "c.mp4", 0.5, "90x160"), mdir, "b2", BG)
    still = Visual("b1", "gemini", "un reloj", "gira", "sin movimiento")
    clip = Visual("b2", "huggingface", frames=8)
    save_visuals(mdir, {"b1": still, "b2": clip, "b3": Visual("b3", "gemini")})
    assert load_visuals(mdir) == {"b1": still, "b2": clip}

    drop_files(mdir, "b2")
    assert not image_path(mdir, "b2").exists() and not frames_dir(mdir, "b2").exists()
    assert load_visuals(mdir) == {"b1": still}


@pytest.mark.parametrize("raw", ["", "{", "[]", '{"b1": 3}', '{"../x": {"beat_id": "../x"}}'])
def test_a_broken_list_means_no_backdrops(tmp_path, raw):
    save_visuals(tmp_path, {})
    (tmp_path / "visuals.json").write_text(raw, encoding="utf-8")
    assert load_visuals(tmp_path) == {}


def test_missing_folder_means_no_backdrops(tmp_path):
    assert load_visuals(tmp_path / "nothing") == {}


@pytest.mark.parametrize("beat_id", ["../x", "a/b", "", "x" * 21, "a b", "C:"])
def test_scene_ids_cannot_leave_the_folder(tmp_path, beat_id):
    with pytest.raises(ValueError):
        image_path(tmp_path, beat_id)
    with pytest.raises(ValueError):
        frames_dir(tmp_path, beat_id)


def test_the_list_is_plain_json(tmp_path):
    save_visuals(tmp_path, {"b1": Visual("b1", "gemini", "ñandú")})
    raw = (tmp_path / "visuals.json").read_text(encoding="utf-8")
    assert "ñandú" in raw
    assert json.loads(raw)["b1"]["engine"] == "gemini"
