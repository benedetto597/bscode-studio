"""An edited reel is one post made of several clips, and a reel for the networks."""

from __future__ import annotations

import pytest

from bscode_studio.art import build, posts, runner
from bscode_studio.art.intake import ArtError, add_asset, create_batch
from bscode_studio.art.posts import SoundSpec
from bscode_studio.db.models import ArtPost
from bscode_studio.domain.enums import ArtState, Platform
from tests.art_support import clip, texture

pytestmark = pytest.mark.render


@pytest.fixture
def svc(make_svc):
    return make_svc()


@pytest.fixture
def batch(svc) -> str:
    return create_batch(svc, "marca_uno")


@pytest.fixture
def photo(svc, batch, tmp_path):
    seeds = iter(range(100))

    def make() -> str:
        path = tmp_path / "p.jpg"
        texture(next(seeds)).save(path)
        return add_asset(svc, batch, path)

    return make


@pytest.fixture
def video(svc, batch, tmp_path):
    def make(seconds=5.0) -> str:
        return add_asset(svc, batch, clip(tmp_path / "v.mp4", seconds))

    return make


@pytest.fixture
def edit(svc, batch, video) -> str:
    return posts.create_edit(svc, batch, [video(), video()])


def get(svc, post_id: str) -> tuple[ArtPost, list]:
    with svc.session_factory() as session:
        post = session.get(ArtPost, post_id)
        return post, build.load_pieces(session, post_id)


def test_an_edit_is_a_reel_for_the_networks(svc, edit):
    post, pieces = get(svc, edit)
    assert (post.format, post.edit, post.plan_id) == ("edit", {}, None)
    assert len(pieces) == 2 and build.is_edit(post)
    assert build.format_of(post, pieces) == "reel"
    assert build.expected_copies(post, pieces) == ["final.mp4", "cover.jpg"]


def test_other_posts_keep_their_format(svc, batch, video, photo):
    for make, kind in ((lambda: [video()], "reel"), (lambda: [photo()], "photo")):
        post, pieces = get(svc, posts.create_post(svc, batch, make()))
        assert post.format is None and not build.is_edit(post) and not build.needs_song(post)
        assert build.format_of(post, pieces) == kind
    post, pieces = get(svc, posts.create_post(svc, batch, [video(), video()]))
    assert build.format_of(post, pieces) == "carousel"
    assert build.expected_copies(post, pieces) == ["01.mp4", "02.mp4"]


def test_an_edit_wants_one_to_ten_pieces_and_a_video(svc, batch, photo, video):
    with pytest.raises(ArtError, match="Elige al menos una pieza"):
        posts.create_edit(svc, batch, [])
    with pytest.raises(ArtError, match="Un reel editado necesita al menos un video"):
        posts.create_edit(svc, batch, [photo(), photo()])
    with pytest.raises(ArtError, match="Un reel editado admite hasta 10 piezas"):
        posts.create_edit(svc, batch, [video(), *(photo() for _ in range(10))])


def test_a_long_clip_alone_can_be_an_edit(svc, batch, video):
    post, pieces = get(svc, posts.create_edit(svc, batch, [video(9)]))
    assert build.is_edit(post) and len(pieces) == 1


def test_an_edit_waits_for_a_song_or_for_silence(svc, edit):
    assert build.needs_song(get(svc, edit)[0])
    with pytest.raises(ArtError, match="Elige una canción o «sin música»"):
        posts.set_sound(svc, edit, SoundSpec("video"))
    posts.set_sound(svc, edit, SoundSpec("none"))
    assert not build.needs_song(get(svc, edit)[0])
    posts.set_sound(svc, edit, SoundSpec("link", "https://www.youtube.com/watch?v=abc", "0:07"))
    post, _ = get(svc, edit)
    assert not build.needs_song(post) and post.sound["start"] == "0:07"


def test_restart_does_not_queue_an_edit_that_waits_for_its_song(svc, edit, batch, photo):
    other = posts.create_post(svc, batch, [photo()])
    assert runner.recover_art(svc) == [other]
    posts.set_sound(svc, edit, SoundSpec("none"))
    assert set(runner.recover_art(svc)) == {other, edit}


def test_an_edit_has_a_cover_but_no_trim(svc, edit):
    with pytest.raises(ArtError, match="se corta con la lista de tramos"):
        posts.set_video(svc, edit, start=1.0, end=None, cover=None)
    post, _ = get(svc, edit)
    assert build.cover_at(post) == 1.0
    posts.set_video(svc, edit, start=None, end=None, cover=2.5)
    post, _ = get(svc, edit)
    assert build.cover_at(post) == 2.5


def test_the_cover_of_the_cuts_is_used_until_he_picks_one(svc, edit):
    with svc.session_factory() as session:
        session.get(ArtPost, edit).edit = {"cover": 4.25}
        session.commit()
    assert build.cover_at(get(svc, edit)[0]) == 4.25
    posts.set_video(svc, edit, start=None, end=None, cover=0.0)
    assert build.cover_at(get(svc, edit)[0]) == 0.0


def test_without_videos_it_is_a_carousel_or_a_photo_again(svc, batch, photo, video):
    clips, photos = [video(), video()], [photo(), photo()]
    post_id = posts.create_edit(svc, batch, [*clips, *photos])
    posts.set_sound(svc, post_id, SoundSpec("link", "https://www.youtube.com/watch?v=abc", ""))
    posts.set_items(svc, post_id, photos)
    post, pieces = get(svc, post_id)
    assert (post.format, post.edit) == (None, {}) and build.format_of(post, pieces) == "carousel"
    assert post.sound["kind"] == "video"  # photos have no music


def test_another_post_can_take_the_last_video_away(svc, batch, photo, video):
    only, still = video(9), photo()
    post_id = posts.create_edit(svc, batch, [only, still])
    posts.create_post(svc, batch, [only])
    post, pieces = get(svc, post_id)
    assert post.format is None and build.format_of(post, pieces) == "photo"


def test_reordering_an_edit_keeps_it_an_edit(svc, edit):
    ids = [a.id for _, a in get(svc, edit)[1]]
    posts.set_items(svc, edit, ids[::-1])
    post, pieces = get(svc, edit)
    assert build.is_edit(post) and [a.id for _, a in pieces] == ids[::-1]
    assert build.needs_song(post)  # it was never chosen


def test_an_edit_goes_out_as_one_video_per_network(svc, edit):
    post, pieces = get(svc, edit)
    networks = [Platform.instagram, Platform.facebook]
    assert posts._publication_parts(post, networks, pieces) == [(n, "main") for n in networks]
    assert post.state is ArtState.draft
