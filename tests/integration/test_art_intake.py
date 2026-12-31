"""Taking in the photos and videos of a batch."""

from __future__ import annotations

import shutil
from collections import namedtuple

import pytest
from PIL import Image
from sqlalchemy import func, select

from bscode_studio.art import intake
from bscode_studio.art.intake import (
    MAX_PIECES,
    ArtError,
    add_asset,
    create_batch,
    fingerprint,
    open_photo,
    original_path,
    similar,
)
from bscode_studio.db.models import ArtAsset, ArtBatch
from tests.art_support import artwork, clip, close, p3_profile, phone_exif, texture

pytestmark = pytest.mark.render


@pytest.fixture
def svc(make_svc):
    return make_svc()


@pytest.fixture
def batch(svc) -> str:
    return create_batch(svc, "marca_uno", "  retrato, acuarela 23x30 ")


def _asset(svc, asset_id: str) -> ArtAsset:
    with svc.session_factory() as session:
        return session.get(ArtAsset, asset_id)


def _files(svc) -> list[str]:
    return sorted(p.name for p in (svc.settings.data_dir / "art").rglob("*") if p.is_file())


def test_a_batch_keeps_its_note(svc, batch):
    with svc.session_factory() as session:
        saved = session.get(ArtBatch, batch)
    assert (saved.account_key, saved.note) == ("marca_uno", "retrato, acuarela 23x30")


@pytest.mark.parametrize(
    ("name", "kind", "ext"),
    [("JPEG", "JPEG", ".jpg"), ("PNG", "PNG", ".png"), ("WEBP", "WEBP", ".webp")]
    + [("HEIC", "HEIF", ".heic")],
)
def test_accepts_photos_whatever_their_name(svc, batch, tmp_path, name, kind, ext):
    sent = tmp_path / "foto.bin"
    texture(1).save(sent, kind)
    data = sent.read_bytes()
    asset = _asset(svc, add_asset(svc, batch, sent))
    assert (asset.kind, asset.width, asset.height) == ("photo", 400, 300)
    assert (asset.duration, asset.has_audio, asset.similar_to) == (None, False, None)
    path = original_path(svc, asset)
    assert path == svc.settings.data_dir / "art" / batch / "originals" / f"{asset.id}{ext}"
    assert path.read_bytes() == data and not sent.exists()


def test_accepts_the_double_jpeg_of_a_phone(svc, batch, tmp_path):
    # Ultra HDR and "motion" photos carry a second picture: Pillow calls them MPO
    sent = tmp_path / "20261231_120000.jpg"
    texture(1).save(sent, "MPO", save_all=True, append_images=[texture(2, (100, 75))])
    asset = _asset(svc, add_asset(svc, batch, sent))
    assert (asset.kind, asset.width, asset.height) == ("photo", 400, 300)


@pytest.mark.parametrize("ext", [".mp4", ".mov"])
def test_accepts_videos(svc, batch, tmp_path, ext):
    sent = clip(tmp_path / f"proceso{ext}", 4)
    asset = _asset(svc, add_asset(svc, batch, sent))
    assert (asset.kind, asset.width, asset.height, asset.has_audio) == ("video", 160, 120, True)
    assert asset.duration == pytest.approx(4, abs=0.2)
    assert asset.original.endswith(ext)


def test_a_phone_video_is_measured_upright(svc, batch, tmp_path):
    sent = clip(tmp_path / "v.mp4", 4, turned=True, tone=None)
    asset = _asset(svc, add_asset(svc, batch, sent))
    assert (asset.width, asset.height, asset.has_audio) == (120, 160, False)


def test_a_phone_photo_is_measured_upright(svc, batch, tmp_path):
    sent = tmp_path / "a.jpg"
    texture(1).save(sent, exif=phone_exif(orientation=6))
    asset = _asset(svc, add_asset(svc, batch, sent))
    assert (asset.width, asset.height) == (300, 400)


@pytest.mark.parametrize("kind", ["JPEG", "HEIF"])
def test_open_photo_turns_it_and_moves_p3_to_srgb(tmp_path, kind):
    path = tmp_path / "foto"
    flat = Image.new("RGB", (400, 300), (200, 60, 60))
    flat.save(path, kind, quality=95, exif=phone_exif(6), icc_profile=p3_profile())
    image = open_photo(path)
    assert (image.mode, image.size) == ("RGB", (300, 400))
    assert close(image.getpixel((150, 200)), (219, 37, 49), 6)  # P3 red is stronger in sRGB


def test_open_photo_puts_paper_behind_transparency(tmp_path):
    path = tmp_path / "a.png"
    Image.new("RGBA", (40, 30), (0, 0, 0, 0)).save(path)
    assert open_photo(path).getpixel((5, 5)) == (0xF7, 0xF3, 0xEA)


def test_open_photo_reads_print_colors(tmp_path):
    path = tmp_path / "a.jpg"
    Image.new("CMYK", (40, 30), (0, 255, 255, 0)).save(path)
    red, green, blue = open_photo(path).getpixel((5, 5))
    assert red > 180 and green < 90 and blue < 90


def _refused(svc, batch, path, message: str) -> None:
    before = _files(svc)
    with pytest.raises(ArtError, match=message):
        add_asset(svc, batch, path)
    assert _files(svc) == before
    with svc.session_factory() as session:
        assert session.scalar(select(func.count(ArtAsset.id))) == len(before)


def test_refuses_what_cannot_be_published(svc, batch, tmp_path, monkeypatch):
    text = tmp_path / "foto.jpg"
    text.write_text("no soy una foto", encoding="utf-8")
    _refused(svc, batch, text, "No pude leer")
    cut = tmp_path / "cortada.jpg"
    texture(1, (1200, 900)).save(cut)
    cut.write_bytes(cut.read_bytes()[:4000])
    _refused(svc, batch, cut, "No pude leer")
    gif = tmp_path / "a.gif"
    texture(1).save(gif, save_all=True, append_images=[texture(2)])
    _refused(svc, batch, gif, "No pude leer")
    sound = clip(tmp_path / "x.mp4", 4)
    only_sound = tmp_path / "audio.m4a"
    intake.run_ffmpeg(["-y", "-i", str(sound), "-vn", "-c:a", "copy", str(only_sound)])
    _refused(svc, batch, only_sound, "No pude leer")
    _refused(svc, batch, clip(tmp_path / "corto.mp4", 2), "3 segundos")
    huge = tmp_path / "enorme.png"
    Image.new("1", (8000, 7600)).save(huge)
    _refused(svc, batch, huge, "60 megapíxeles")
    monkeypatch.setattr(intake, "MAX_VIDEO_BYTES", 1000)
    _refused(svc, batch, sound, "300 MB")


def test_low_disk_refuses_the_upload(svc, batch, tmp_path, monkeypatch):
    svc.settings.min_free_disk_gb = 5
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda _: usage(0, 0, 4 * 1024**3))
    sent = tmp_path / "a.jpg"
    texture(1).save(sent)
    _refused(svc, batch, sent, "espacio")


def test_a_batch_takes_twenty_pieces(svc, batch, tmp_path):
    for i in range(MAX_PIECES + 1):
        path = tmp_path / f"{i}.jpg"
        texture(i, (64, 48)).save(path)
        if i < MAX_PIECES:
            add_asset(svc, batch, path)
    _refused(svc, batch, path, "20 piezas")


def test_unknown_batch_is_refused(svc, tmp_path):
    path = tmp_path / "a.jpg"
    texture(1).save(path)
    for bad in ("no-existe", "../otro"):
        with pytest.raises(ArtError, match="lote"):
            add_asset(svc, bad, path)


def test_near_duplicates_are_marked(svc, batch, tmp_path):
    first, again, other = tmp_path / "1.png", tmp_path / "2.jpg", tmp_path / "3.jpg"
    texture(1, (800, 600)).save(first)
    texture(1, (800, 600)).resize((400, 300)).save(again, quality=60)
    texture(2, (800, 600)).save(other)
    ids = [add_asset(svc, batch, p) for p in (first, again, other)]
    assert [_asset(svc, i).similar_to for i in ids] == [None, ids[0], None]
    # only inside the same batch
    texture(1, (800, 600)).save(first)
    elsewhere = add_asset(svc, create_batch(svc, "marca_uno"), first)
    assert _asset(svc, elsewhere).similar_to is None


def test_videos_are_compared_by_their_middle(svc, batch, tmp_path):
    one = clip(tmp_path / "1.mp4", 4)
    two = clip(tmp_path / "2.mp4", 4, size=(320, 240))
    red = clip(tmp_path / "3.mp4", 4, source="color")
    ids = [add_asset(svc, batch, p) for p in (one, two, red)]
    assert [_asset(svc, i).similar_to for i in ids] == [None, ids[0], None]


def test_fingerprint_is_64_bits():
    a, b = fingerprint(texture(1)), fingerprint(texture(2))
    assert len(a) == 16 and int(a, 16) >= 0
    assert similar(a, a) and not similar(a, b)
    assert similar("0" * 16, f"{0b111111:016x}")
    assert not similar("0" * 16, f"{0b1111111:016x}")


def test_artwork_helper_has_four_corners():
    assert artwork(40, 40).getpixel((0, 0)) != artwork(40, 40).getpixel((39, 39))
