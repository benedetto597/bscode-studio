"""What Claude sees of a batch or of an edit: numbered frames and how much they move."""

from __future__ import annotations

import io

import pytest
from PIL import Image

from bscode_studio.art.intake import add_asset, create_batch
from bscode_studio.art.look import CELLS, MAX_SHOTS, batch_look, edit_look
from bscode_studio.db.models import ArtAsset
from bscode_studio.voice.clean import run_ffmpeg
from tests.art_support import RED, clip, close, solid, texture

pytestmark = pytest.mark.render


@pytest.fixture
def svc(make_svc):
    return make_svc()


@pytest.fixture
def add(svc):
    batch = create_batch(svc, "marca_uno")

    def store(path) -> ArtAsset:
        asset_id = add_asset(svc, batch, path)
        with svc.session_factory() as session:
            return session.get(ArtAsset, asset_id)

    return store


def _open(sheet: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(sheet))
    assert image.format == "JPEG" and max(image.size) <= 1560
    return image


def test_limits():
    assert (CELLS, MAX_SHOTS) == (24, 72)


def test_a_batch_shows_each_photo_once_and_three_moments_of_each_video(svc, add, tmp_path):
    texture(1).save(tmp_path / "p.jpg")
    photo, video = add(tmp_path / "p.jpg"), add(clip(tmp_path / "v.mp4", 10))
    look = batch_look(svc, [(2, photo), (5, video)])
    assert [s.piece for s in look.shots] == [2, 5, 5, 5]
    assert look.shots[0].second is None and look.shots[0].motion == 0
    assert [s.second for s in look.shots[1:]] == pytest.approx([1, 5, 9], abs=0.2)
    assert len(look.sheets) == 1
    _open(look.sheets[0])


def test_a_full_batch_fits_in_three_sheets(svc, add, tmp_path):
    video = add(solid(tmp_path / "v.mp4", RED, 3))
    look = batch_look(svc, [(n, video) for n in range(1, 21)])
    assert len(look.shots) == 60 and len(look.sheets) == 3
    for sheet in look.sheets:
        _open(sheet)


def test_the_frames_are_shared_by_length(svc, add, tmp_path):
    clips = [add(clip(tmp_path / f"{s}.mp4", s, tone=None)) for s in (4, 10, 40)]
    texture(1).save(tmp_path / "p.jpg")
    look = edit_look(svc, [*enumerate(clips, 1), (4, add(tmp_path / "p.jpg"))])
    seconds = {n: [s.second for s in look.shots if s.piece == n] for n in (1, 2, 3, 4)}
    assert seconds[4] == [None]
    assert len(look.shots) <= MAX_SHOTS and len(look.sheets) == -(-len(look.shots) // CELLS)
    assert 3 <= len(seconds[1]) < len(seconds[2]) < len(seconds[3])
    assert len(seconds[3]) >= 30
    for n, length in ((1, 4), (2, 10), (3, 40)):
        assert seconds[n] == sorted(set(seconds[n])) and 0 <= seconds[n][0]
        assert seconds[n][-1] < length


def test_ten_long_clips_stay_under_the_limit(svc, add, tmp_path):
    long = add(clip(tmp_path / "v.mp4", 30, tone=None))
    look = edit_look(svc, [(n, long) for n in range(1, 11)])
    counts = [sum(s.piece == n for s in look.shots) for n in range(1, 11)]
    assert sum(counts) <= MAX_SHOTS and min(counts) >= 3


def test_motion_and_sharpness_tell_clips_apart(svc, add, tmp_path):
    still = add(solid(tmp_path / "still.mp4", RED, 4))
    moving = add(clip(tmp_path / "moving.mp4", 4, (320, 240), tone=None))
    source = "testsrc2=size=320x240:rate=10,gblur=sigma=9"
    encode = ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
    blurred = tmp_path / "blurred.mp4"
    run_ffmpeg(["-y", "-f", "lavfi", "-t", "4", "-i", source, *encode, str(blurred)])
    look = edit_look(svc, [(1, still), (2, moving), (3, add(blurred))])

    def mean(piece: int, name: str) -> float:
        values = [getattr(s, name) for s in look.shots if s.piece == piece]
        assert all(type(v) is int and 0 <= v <= 100 for v in values)
        return sum(values) / len(values)

    assert mean(1, "motion") < 5 < mean(2, "motion")
    assert mean(3, "sharpness") < mean(2, "sharpness") / 2
    assert max(s.motion for s in look.shots) == max(s.sharpness for s in look.shots) == 100


def test_the_picture_of_a_shot_is_in_the_sheet_and_nothing_else_stays(svc, add, tmp_path):
    asset = add(solid(tmp_path / "v.mp4", RED, 3, size=(120, 160)))
    before = {p for p in svc.settings.data_dir.rglob("*") if p.is_file()}
    sheet = _open(edit_look(svc, [(1, asset)]).sheets[0]).convert("RGB")
    near = sum(close(c, RED, 30) * n for n, c in sheet.getcolors(sheet.width * sheet.height))
    assert near > 0.02 * sheet.width * sheet.height
    assert {p for p in svc.settings.data_dir.rglob("*") if p.is_file()} == before


def test_an_unreadable_moment_is_skipped(svc, add, tmp_path, monkeypatch):
    video, other = add(clip(tmp_path / "a.mp4", 4)), add(clip(tmp_path / "b.mp4", 4, tone=None))
    from bscode_studio.art.intake import original_path

    original_path(svc, video).write_bytes(b"broken")
    look = batch_look(svc, [(1, video), (2, other)])
    assert {s.piece for s in look.shots} == {2}
