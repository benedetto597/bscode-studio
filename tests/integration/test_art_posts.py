"""From loose pieces to an approved post with everything ready to go out."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pytest
from PIL import Image
from sqlalchemy import select, update

from bscode_studio.art import posts
from bscode_studio.art.calendar import Rhythm, save_rhythm
from bscode_studio.art.intake import ArtError, add_asset, create_batch
from bscode_studio.art.posts import SoundSpec
from bscode_studio.db.models import ArtPost, ArtPostItem, ArtPublication
from bscode_studio.domain.enums import ArtState, Platform, PubStatus
from bscode_studio.terminal_art.spec import TerminalArtError
from bscode_studio.voice.clean import run_ffmpeg
from tests.art_support import clip, media, texture
from tests.conftest import NOW  # a Friday, 6:00 in Honduras

pytestmark = pytest.mark.render
TZ = ZoneInfo("America/Tegucigalpa")
SUNDAY = datetime(2026, 11, 29, 19, 0, tzinfo=TZ)
TUESDAY, THURSDAY = SUNDAY + timedelta(days=2), SUNDAY + timedelta(days=4)
LINK = "https://www.youtube.com/watch?v=abc"
IG, FB = Platform.instagram, Platform.facebook


@pytest.fixture
def svc(make_svc):
    return make_svc()


@pytest.fixture
def batch(svc) -> str:
    return create_batch(svc, "marca_uno")


@pytest.fixture
def photo(svc, batch, tmp_path):
    seeds = iter(range(100))

    def make(size=(400, 300), into: str | None = None) -> str:
        path = tmp_path / "p.jpg"
        texture(next(seeds), size).save(path)
        return add_asset(svc, into or batch, path)

    return make


@pytest.fixture
def video(svc, batch, tmp_path):
    def make(seconds=4.0, **kw) -> str:
        return add_asset(svc, batch, clip(tmp_path / "v.mp4", seconds, **kw))

    return make


def get(svc, post_id: str) -> ArtPost | None:
    with svc.session_factory() as session:
        return session.get(ArtPost, post_id)


def items(svc, post_id: str) -> list[str]:
    with svc.session_factory() as session:
        query = select(ArtPostItem).where(ArtPostItem.post_id == post_id)
        rows = sorted(session.scalars(query), key=lambda i: i.position)
    assert [r.position for r in rows] == list(range(len(rows)))
    return [r.asset_id for r in rows]


def publications(svc, post_id: str) -> dict[tuple[Platform, str], ArtPublication]:
    with svc.session_factory() as session:
        rows = session.scalars(select(ArtPublication).where(ArtPublication.post_id == post_id))
        return {(r.network, r.part): r for r in rows}


def names(svc, post_id: str) -> list[str]:
    folder = posts.post_dir(svc, get(svc, post_id))
    return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


def ready(svc, post_id: str) -> str:
    """Prepared and with a text: only the approval is missing."""
    posts.prepare_post(svc, post_id)
    assert get(svc, post_id).state is ArtState.ready, get(svc, post_id).error
    posts.set_text(svc, post_id, "Retrato", ["acuarela"], {})
    return post_id


def loud(path: Path, start: float, seconds: float) -> tuple[float, float]:
    """Main frequency and volume of a moment."""
    raw = path.with_name("moment.wav")
    cut = ["-ss", str(start), "-t", str(seconds), "-i", str(path), "-vn", "-ac", "1"]
    run_ffmpeg(["-y", *cut, "-ar", "8000", "-f", "f32le", str(raw)])
    sound = np.fromfile(raw, np.float32)
    raw.unlink()
    peak = np.abs(np.fft.rfft(sound * np.hanning(len(sound)))).argmax()
    return peak * 8000 / len(sound), float(np.sqrt((sound**2).mean()))


# -- building ---------------------------------------------------------------------


def test_format_follows_the_pieces():
    assert posts.post_format(["photo"]) == "photo"
    assert posts.post_format(["video"]) == "reel"
    assert posts.post_format(["photo", "photo"]) == "carousel"
    assert posts.post_format(["video", "photo"]) == "carousel"


def test_a_new_post_has_sensible_defaults(svc, batch, photo):
    a, b = photo(), photo()
    post_id = posts.create_post(svc, batch, [b, a])
    post = get(svc, post_id)
    assert (post.account_key, post.state, post.caption) == ("marca_uno", ArtState.draft, "")
    assert post.networks == ["instagram", "facebook"] and post.scheduled_at is None
    assert items(svc, post_id) == [b, a]


def test_a_piece_lives_in_one_post(svc, batch, photo):
    a, b, c = photo(), photo(), photo()
    first, second = posts.create_post(svc, batch, [a, b]), posts.create_post(svc, batch, [c])
    ready(svc, first)
    third = posts.create_post(svc, batch, [a, c])
    assert items(svc, first) == [b] and items(svc, third) == [a, c]
    assert get(svc, first).state is ArtState.draft  # it is another post now
    assert get(svc, second) is None
    posts.set_items(svc, third, [c, b])
    assert items(svc, third) == [c, b] and get(svc, first) is None


def test_pieces_must_exist_once_and_belong_to_the_batch(svc, batch, photo):
    a = photo()
    other = photo(into=create_batch(svc, "marca_uno"))
    for bad in ([], [a, a], [a, other], [a, "no-existe"]):
        with pytest.raises(ArtError):
            posts.create_post(svc, batch, bad)
    post_id = posts.create_post(svc, batch, [a])
    for bad in ([], [a, a], [other]):
        with pytest.raises(ArtError):
            posts.set_items(svc, post_id, bad)
    assert items(svc, post_id) == [a]
    with pytest.raises(ArtError):
        posts.set_items(svc, "no-existe", [a])


def test_text_is_cleaned(svc, batch, photo):
    a = photo()
    post_id = posts.create_post(svc, batch, [a])
    tags = [" #Acuarela", "arte hondureño", "#", "#Acuarela", "óleo"]
    posts.set_text(svc, post_id, "  Hola  \r\nmundo ", tags, {a: " un gato ", "otra": "x"})
    post = get(svc, post_id)
    assert post.hashtags == ["#Acuarela", "#artehondureño", "#óleo"]
    assert posts.full_text(post) == "Hola  \nmundo\n\n#Acuarela #artehondureño #óleo"
    with svc.session_factory() as session:
        assert session.get(ArtPostItem, (post_id, a)).alt_text == "un gato"


# -- copies -----------------------------------------------------------------------


def test_photo_and_carousel_copies(svc, batch, photo, video):
    a, b, v = photo((1200, 1500)), photo((400, 300)), video()
    post_id = posts.create_post(svc, batch, [a, b, v])
    posts.set_piece(svc, post_id, v, crop=False, facebook_reel=True)
    posts.prepare_post(svc, post_id)
    folder = posts.post_dir(svc, get(svc, post_id))
    assert folder.parent.parent == svc.settings.data_dir / "art" / batch
    assert names(svc, post_id) == ["01.jpg", "02.jpg", "03-reel.mp4", "03.mp4"]
    sizes = [Image.open(folder / n).size for n in ("01.jpg", "02.jpg")]
    shape = media(folder / "03.mp4")["video"]
    sizes.append((shape["width"], shape["height"]))
    # Instagram crops every page like the first one: all have its shape
    assert all(w / h == pytest.approx(0.8, abs=0.005) for w, h in sizes)
    reel = media(folder / "03-reel.mp4")["video"]
    assert (reel["width"], reel["height"]) == (1080, 1920)


def test_reel_copy_keeps_its_own_sound(svc, batch, video):
    post_id = posts.create_post(svc, batch, [video(5, tone=440)])
    posts.set_video(svc, post_id, start=1, end=4.5, cover=2)
    posts.prepare_post(svc, post_id)
    folder = posts.post_dir(svc, get(svc, post_id))
    assert names(svc, post_id) == ["cover.jpg", "final.mp4"]
    found = media(folder / "final.mp4")
    assert float(found["format"]["duration"]) == pytest.approx(3.5, abs=0.15)
    assert loud(folder / "final.mp4", 1, 1)[0] == pytest.approx(440, abs=5)
    assert Image.open(folder / "cover.jpg").size == (1080, 1920)


def test_song_replaces_the_sound_and_fades_out(svc, batch, video, tmp_path):
    post_id = posts.create_post(svc, batch, [video(5, tone=440)])
    song = tmp_path / "cancion.m4a"
    low, high = "sine=frequency=300:duration=10", "sine=frequency=880:duration=10"
    both = ["-f", "lavfi", "-i", low, "-f", "lavfi", "-i", high]
    run_ffmpeg(["-y", *both, "-filter_complex", "concat=n=2:v=0:a=1", str(song)])
    posts.set_sound(svc, post_id, SoundSpec("file", start="0:10"), song)
    assert not song.exists()  # it is ours now
    posts.prepare_post(svc, post_id)
    final = posts.post_dir(svc, get(svc, post_id)) / "final.mp4"
    assert float(media(final)["format"]["duration"]) == pytest.approx(5, abs=0.15)
    assert loud(final, 0.1, 0.5)[0] == pytest.approx(880, abs=5)
    pitch, volume = loud(final, 2, 1)
    assert pitch == pytest.approx(880, abs=5)
    assert loud(final, 4.8, 0.15)[1] < volume / 4
    # the same song from another moment, without sending it again
    posts.set_sound(svc, post_id, SoundSpec("file", start="0:02"))
    posts.prepare_post(svc, post_id)
    assert loud(final, 2, 1)[0] == pytest.approx(300, abs=5)


def test_a_short_song_repeats_until_the_end(svc, batch, video, tmp_path):
    post_id = posts.create_post(svc, batch, [video(6, tone=None)])
    song = tmp_path / "corta.wav"
    run_ffmpeg(["-y", "-f", "lavfi", "-i", "sine=frequency=880:duration=2", str(song)])
    posts.set_sound(svc, post_id, SoundSpec("file"), song)
    posts.prepare_post(svc, post_id)
    pitch, volume = loud(posts.post_dir(svc, get(svc, post_id)) / "final.mp4", 4, 0.8)
    assert pitch == pytest.approx(880, abs=5) and volume > 0.02


def test_reel_without_sound_is_silent(svc, batch, video):
    post_id = posts.create_post(svc, batch, [video(4, tone=440)])
    posts.set_sound(svc, post_id, SoundSpec("none"))
    posts.prepare_post(svc, post_id)
    final = posts.post_dir(svc, get(svc, post_id)) / "final.mp4"
    assert media(final)["audio"] is not None and loud(final, 1, 1)[1] < 0.001


def test_song_from_a_link_is_brought_once(svc, batch, video):
    post_id = posts.create_post(svc, batch, [video(4)])
    calls = []

    def fetch(url, folder, *, audio_only):
        calls.append(url)
        assert audio_only
        folder.mkdir(parents=True, exist_ok=True)
        out = folder / "audio.m4a"
        run_ffmpeg(["-y", "-f", "lavfi", "-i", "sine=frequency=880:duration=9", str(out)])
        return out

    posts.set_sound(svc, post_id, SoundSpec("link", LINK, "0:01"))
    posts.prepare_post(svc, post_id, fetch=fetch)
    posts.set_sound(svc, post_id, SoundSpec("link", LINK, "0:03"))
    posts.prepare_post(svc, post_id, fetch=fetch)
    assert calls == [LINK] and get(svc, post_id).state is ArtState.ready
    posts.set_sound(svc, post_id, SoundSpec("link", LINK + "d", "0:03"))
    posts.prepare_post(svc, post_id, fetch=fetch)
    assert calls == [LINK, LINK + "d"]


def test_broken_song_link_blocks_approval(svc, batch, video):
    post_id = ready(svc, posts.create_post(svc, batch, [video(4)]))
    posts.set_sound(svc, post_id, SoundSpec("link", LINK))
    assert names(svc, post_id) == []  # the old copy had another sound

    def fetch(url, folder, *, audio_only):
        raise TerminalArtError("Ese video no está disponible. Descárgalo tú")

    posts.prepare_post(svc, post_id, fetch=fetch)
    post = get(svc, post_id)
    assert post.state is ArtState.failed and "no está disponible" in post.error
    assert names(svc, post_id) == []
    with pytest.raises(ArtError):
        posts.approve_post(svc, post_id)


def test_only_reels_take_music(svc, batch, photo, video, tmp_path):
    a, v = photo(), video(4)
    post_id = posts.create_post(svc, batch, [a])
    with pytest.raises(ArtError, match="La música es solo para los reels"):
        posts.set_sound(svc, post_id, SoundSpec("link", LINK))
    reel = posts.create_post(svc, batch, [v])
    posts.set_sound(svc, reel, SoundSpec("link", LINK))
    assert posts.notices(svc, reel) == []
    posts.set_items(svc, reel, [v, a])
    assert any("música" in n for n in posts.notices(svc, reel))
    assert get(svc, reel).sound.get("kind", "video") == "video"


def test_wrong_sound_and_cut_are_refused_at_once(svc, batch, video, tmp_path):
    post_id = posts.create_post(svc, batch, [video(5)])
    notes = tmp_path / "nota.mp3"
    notes.write_text("no es audio")
    for spec, file in (
        (SoundSpec("link", "https://malo.example/x"), None),
        (SoundSpec("link", ""), None),
        (SoundSpec("link", LINK, "ayer"), None),
        (SoundSpec("link", LINK, "-3"), None),
        (SoundSpec("file"), None),
        (SoundSpec("file"), notes),
        (SoundSpec("otro"), None),  # type: ignore[arg-type]
    ):
        with pytest.raises(ArtError):
            posts.set_sound(svc, post_id, spec, file)
    for start, end in ((0, 2), (3, None), (4, 1), (-1, None), (float("nan"), None)):
        with pytest.raises(ArtError):
            posts.set_video(svc, post_id, start=start, end=end, cover=None)
    assert get(svc, post_id).sound.get("kind", "video") == "video"
    assert get(svc, post_id).trim_start is None


def test_an_edit_while_preparing_wins(svc, batch, photo, monkeypatch):
    a, b = photo(), photo()
    post_id = posts.create_post(svc, batch, [a, b])
    real = posts.fit_photo

    def slow(*args, **kw):
        if items(svc, post_id) == [a, b]:
            posts.set_items(svc, post_id, [b])
        return real(*args, **kw)

    monkeypatch.setattr(posts, "fit_photo", slow)
    posts.prepare_post(svc, post_id)
    assert get(svc, post_id).state is ArtState.draft and names(svc, post_id) == []
    posts.prepare_post(svc, post_id)
    assert get(svc, post_id).state is ArtState.ready and names(svc, post_id) == ["01.jpg"]


def test_preparing_that_starts_during_an_edit_does_not_win(
    svc, batch, video, tmp_path, monkeypatch
):
    """Checking the song takes a moment, enough for an earlier job to pick up the old choice."""
    post_id = posts.create_post(svc, batch, [video()])
    song = tmp_path / "s.wav"
    run_ffmpeg(["-y", "-f", "lavfi", "-i", "sine=duration=5", str(song)])

    def meanwhile(cut):
        with svc.session_factory() as session:
            session.execute(update(ArtPost).values(state=ArtState.preparing))
            session.commit()

    monkeypatch.setattr(posts, "check_audio", meanwhile)
    posts.set_sound(svc, post_id, SoundSpec("file"), song)
    assert get(svc, post_id).state is ArtState.draft


def test_prepares_again_while_the_old_video_is_being_watched(svc, batch, video):
    """Windows does not let anyone replace an open file, and the phone keeps it open."""
    post_id = posts.create_post(svc, batch, [video(4, tone=440)])
    posts.prepare_post(svc, post_id)
    final = posts.post_dir(svc, get(svc, post_id)) / "final.mp4"
    with final.open("rb"):
        posts.set_sound(svc, post_id, SoundSpec("none"))
        posts.prepare_post(svc, post_id)
    assert get(svc, post_id).state is ArtState.ready
    assert loud(final, 1, 1)[1] < 0.001
    assert names(svc, post_id) == ["cover.jpg", "final.mp4"]
    assert [p.name for p in final.parent.parent.iterdir()] == [post_id]


def test_a_restart_while_preparing_can_be_prepared_again(svc, batch, photo):
    post_id = posts.create_post(svc, batch, [photo()])
    with svc.session_factory() as session:
        session.execute(update(ArtPost).values(state=ArtState.preparing))
        session.commit()
    posts.prepare_post(svc, post_id)
    assert get(svc, post_id).state is ArtState.ready


def test_preparing_twice_does_the_work_once(svc, batch, photo, monkeypatch):
    post_id = posts.create_post(svc, batch, [photo()])
    posts.prepare_post(svc, post_id)
    monkeypatch.setattr(posts, "fit_photo", None)
    posts.prepare_post(svc, post_id)
    posts.prepare_post(svc, "ya-borrada")
    assert get(svc, post_id).state is ArtState.ready


def test_an_unexpected_failure_does_not_leave_it_preparing(svc, batch, photo, monkeypatch):
    post_id = posts.create_post(svc, batch, [photo()])

    def broken(*args, **kw):
        raise OSError("disk C:/secreto")

    monkeypatch.setattr(posts, "fit_photo", broken)
    with pytest.raises(OSError):
        posts.prepare_post(svc, post_id)
    post = get(svc, post_id)
    assert post.state is ArtState.failed and post.error and "secreto" not in post.error


# -- notices ----------------------------------------------------------------------


def test_notices_explain_what_changes(svc, batch, photo, video):
    a, v, w = photo(), video(60), video(4)
    post_id = posts.create_post(svc, batch, [a, v])
    text = " ".join(posts.notices(svc, post_id))
    assert "55 segundos" in text and "Facebook" in text
    posts.set_items(svc, post_id, [v, w])
    assert "Facebook" in " ".join(posts.notices(svc, post_id))
    posts.set_plan(svc, post_id, None, [IG])
    assert "Facebook" not in " ".join(posts.notices(svc, post_id))
    reel = posts.create_post(svc, batch, [w])
    assert posts.notices(svc, reel) == []


def test_a_long_reel_says_which_part_is_used(svc, batch, video):
    post_id = posts.create_post(svc, batch, [video(100, fps=2)])
    assert "1:30" in " ".join(posts.notices(svc, post_id))
    posts.set_video(svc, post_id, start=5, end=None, cover=None)
    text = " ".join(posts.notices(svc, post_id))
    assert "1:30" in text and "0:05" in text
    posts.set_video(svc, post_id, start=20, end=60, cover=None)
    assert posts.notices(svc, post_id) == []


# -- approval ---------------------------------------------------------------------


def test_approve_needs_ready_text_and_limits(svc, batch, photo):
    post_id = posts.create_post(svc, batch, [photo()])
    posts.set_text(svc, post_id, "Hola", [], {})

    def refused(match: str) -> None:
        with pytest.raises(ArtError, match=match):
            posts.approve_post(svc, post_id)
        assert publications(svc, post_id) == {}

    refused("prepar")
    posts.prepare_post(svc, post_id)
    posts.set_text(svc, post_id, "  ", ["arte"], {})
    refused("texto")
    posts.set_text(svc, post_id, "x" * 2193, ["#arte"], {})  # 2193 + 2 + 5 = 2200
    posts.approve_post(svc, post_id)
    posts.set_text(svc, post_id, "x" * 2194, ["#arte"], {})
    refused("2200")
    posts.set_text(svc, post_id, "Hola", list("abcdef"), {})
    refused("5 hashtags")
    posts.set_text(svc, post_id, "Hola", [], {})
    posts.set_plan(svc, post_id, None, [])
    refused("red")
    assert get(svc, post_id).state is ArtState.ready


def test_approve_picks_the_next_free_day(svc, batch, photo):
    ids = [ready(svc, posts.create_post(svc, batch, [photo()])) for _ in range(4)]
    assert posts.approve_post(svc, ids[0]) == SUNDAY
    posts.set_plan(svc, ids[1], TUESDAY.replace(hour=9), [IG, FB])
    assert posts.approve_post(svc, ids[1]) == TUESDAY.replace(hour=9)
    assert posts.approve_post(svc, ids[2]) == THURSDAY  # Tuesday is taken by hand
    posts.set_plan(svc, ids[3], SUNDAY, [IG])
    assert posts.approve_post(svc, ids[3]) == SUNDAY  # by hand, a day may repeat
    post = get(svc, ids[0])
    assert post.state is ArtState.approved and post.scheduled_at is None
    row = publications(svc, ids[0])[IG, "main"]
    assert (row.scheduled_at, row.status) == (SUNDAY, PubStatus.pending)
    assert row.scheduled_at.utcoffset() == timedelta(0)


def test_each_account_has_its_own_days(svc, batch, photo):
    save_rhythm(svc.settings.data_dir, "marca_ia", Rhythm(days=(6,), time="08:00"))
    first = ready(svc, posts.create_post(svc, batch, [photo()]))
    posts.approve_post(svc, first)
    other = create_batch(svc, "marca_ia")
    second = ready(svc, posts.create_post(svc, other, [photo(into=other)]))
    assert posts.approve_post(svc, second) == SUNDAY.replace(hour=8)


def test_a_date_in_the_past_is_refused(svc, batch, photo):
    post_id = ready(svc, posts.create_post(svc, batch, [photo()]))
    posts.set_plan(svc, post_id, NOW - timedelta(minutes=10), [IG])
    with pytest.raises(ArtError, match="fecha"):
        posts.approve_post(svc, post_id)
    with pytest.raises(ArtError):
        posts.set_plan(svc, post_id, None, [Platform.youtube])


def test_approval_creates_what_each_network_needs(svc, batch, photo, video):
    a, b, v = photo(), photo(), video()
    post_id = ready(svc, posts.create_post(svc, batch, [a, b, v]))
    posts.approve_post(svc, post_id)
    assert set(publications(svc, post_id)) == {(IG, "main"), (FB, "main")}
    posts.set_piece(svc, post_id, v, crop=False, facebook_reel=True)
    ready(svc, post_id)
    posts.approve_post(svc, post_id)
    assert set(publications(svc, post_id)) == {(IG, "main"), (FB, "main"), (FB, v)}


def test_a_carousel_of_videos_only_goes_to_instagram(svc, batch, video):
    v, w = video(), video()
    post_id = ready(svc, posts.create_post(svc, batch, [v, w]))
    posts.approve_post(svc, post_id)
    assert set(publications(svc, post_id)) == {(IG, "main")}
    posts.set_plan(svc, post_id, None, [FB])
    with pytest.raises(ArtError, match="Facebook"):
        posts.approve_post(svc, post_id)
    posts.set_piece(svc, post_id, w, crop=False, facebook_reel=True)
    ready(svc, post_id)
    posts.approve_post(svc, post_id)
    assert set(publications(svc, post_id)) == {(FB, w)}


def test_editing_an_approved_post_removes_the_approval(svc, batch, photo):
    a = photo()
    post_id = ready(svc, posts.create_post(svc, batch, [a]))
    for change, state in (
        (lambda: posts.set_text(svc, post_id, "Otro", [], {}), ArtState.ready),
        (lambda: posts.set_plan(svc, post_id, TUESDAY, [IG]), ArtState.ready),
        (lambda: posts.unapprove_post(svc, post_id), ArtState.ready),
        (
            lambda: posts.set_piece(svc, post_id, a, crop=True, facebook_reel=False),
            ArtState.draft,
        ),
    ):
        posts.approve_post(svc, post_id)
        change()
        assert get(svc, post_id).state is state and publications(svc, post_id) == {}
        assert names(svc, post_id) == (["01.jpg"] if state is ArtState.ready else [])


@pytest.mark.parametrize(
    ("change", "open_"),
    [
        ({"status": PubStatus.publishing}, False),
        ({"status": PubStatus.published}, False),
        ({"checkpoint": {"sent_at": "2026-11-29T01:00:00+00:00"}}, False),
        ({"checkpoint": {"reel": "fbf:V1"}}, False),
        ({"status": PubStatus.failed, "checkpoint": {"children": {"a": "C1"}}}, True),
    ],
)
def test_editing_is_refused_once_it_started_to_go_out(svc, batch, photo, change, open_):
    a, b = photo(), photo()
    post_id = ready(svc, posts.create_post(svc, batch, [a]))
    posts.approve_post(svc, post_id)
    with svc.session_factory() as session:
        session.execute(update(ArtPublication).where(ArtPublication.network == IG).values(**change))
        session.commit()
    edits = (
        lambda: posts.set_text(svc, post_id, "Otro", [], {}),
        lambda: posts.set_items(svc, post_id, [b]),
        lambda: posts.create_post(svc, batch, [a, b]),
        lambda: posts.set_plan(svc, post_id, None, [IG]),
        lambda: posts.unapprove_post(svc, post_id),
        lambda: posts.delete_post(svc, post_id),
    )
    if open_:
        edits[0]()
        assert publications(svc, post_id) == {}
        return
    for edit in edits:
        with pytest.raises(ArtError, match="public"):
            edit()
    assert len(publications(svc, post_id)) == 2 and items(svc, post_id) == [a]
    assert get(svc, post_id).caption == "Retrato" and names(svc, post_id) == ["01.jpg"]


def test_delete_keeps_the_originals(svc, batch, photo, tmp_path):
    a = photo()
    post_id = ready(svc, posts.create_post(svc, batch, [a]))
    folder = posts.post_dir(svc, get(svc, post_id))
    posts.approve_post(svc, post_id)
    posts.delete_post(svc, post_id)
    assert get(svc, post_id) is None and not folder.exists()
    assert publications(svc, post_id) == {}
    originals = svc.settings.data_dir / "art" / batch / "originals"
    assert len(list(originals.iterdir())) == 1
    assert items(svc, posts.create_post(svc, batch, [a])) == [a]


def test_jobs_without_a_draft(svc):
    from bscode_studio.db.models import Job
    from bscode_studio.jobs.queue import JobQueue

    queue = JobQueue(svc.session_factory)
    done = []
    job_id = queue.submit("art", None, lambda: done.append(datetime.now(UTC)))
    queue.start()
    queue.join()
    queue.stop()
    with svc.session_factory() as session:
        assert session.get(Job, job_id).status == "done" and len(done) == 1
