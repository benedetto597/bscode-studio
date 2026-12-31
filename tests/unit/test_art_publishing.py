"""Art posts on Instagram and Facebook: whatever is cut on the way, exactly one publication."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace

import pytest

from bscode_studio.art.facebook import publish_facebook
from bscode_studio.art.instagram import publish_instagram
from bscode_studio.art.meta import ArtFile, ArtJob
from bscode_studio.domain.enums import PubStatus
from bscode_studio.publish.base import PublishError
from bscode_studio.publish.meta_graph import MetaAuthError
from tests.art_meta import START, TOKEN, Clock, FakeMeta, piece

TEXT = "Retrato en acuarela\n\n#acuarela #retrato"


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def meta(clock) -> FakeMeta:
    return FakeMeta(clock)


class Desk:
    """What the studio keeps between attempts: only what was saved survives."""

    def __init__(self, meta, clock, publish: Callable, files, cover=0.0, token=TOKEN) -> None:
        self.meta, self.clock, self.publish = meta, clock, publish
        self.files, self.cover, self.token = files, cover, token
        self.saved = "{}"
        self.errors: list[str] = []

    @property
    def state(self) -> dict:
        return json.loads(self.saved)

    def save(self, state: dict) -> None:
        self.saved = json.dumps(state)

    def once(self):
        job = ArtJob(
            files=self.files,
            caption=TEXT,
            cover_second=self.cover,
            state=self.state,
            save=self.save,
            now=self.clock.now,
        )
        with self.meta.client() as client:
            return self.publish(client, self.token, job, sleep=self.clock.sleep)

    def until_done(self, attempts: int = 8):
        for _ in range(attempts):
            try:
                result = self.once()
            except PublishError as exc:
                assert "tok" not in str(exc).split()
                self.errors.append(str(exc))
                self.clock.advance(minutes=3)
            else:
                assert result.status is PubStatus.published
                return result
        raise AssertionError(f"never published: {self.errors}")


def photos(tmp_path, *names) -> list[ArtFile]:
    return [ArtFile(n, "photo", piece(tmp_path, f"{n}.jpg"), f"alt {n}") for n in names]


def video(tmp_path, name="v1") -> ArtFile:
    return ArtFile(name, "video", piece(tmp_path, f"{name}.mp4"))


# -- Instagram --------------------------------------------------------------------


def test_photo(meta, clock, tmp_path):
    result = Desk(meta, clock, publish_instagram, photos(tmp_path, "a")).until_done()
    (sent,) = meta.sent("POST", "IG1/media")
    assert sent["caption"] == TEXT and sent["alt_text"] == "alt a"
    assert "is_carousel_item" not in sent
    assert meta.containers["C2"]["photo"] == b"a.jpg"
    assert len(meta.sent("POST", "media_publish")) == 1 and len(meta.media) == 1
    assert (result.external_id, result.url) == ("M3", "https://www.instagram.com/p/M3/")
    assert result.warnings == []


def test_reel(meta, clock, tmp_path):
    desk = Desk(meta, clock, publish_instagram, [video(tmp_path)], cover=2.5)
    desk.until_done()
    (sent,) = meta.sent("POST", "IG1/media")
    assert (sent["media_type"], sent["thumb_offset"], sent["caption"]) == ("REELS", "2500", TEXT)
    assert sent["share_to_feed"] == "true"
    assert meta.containers["C1"]["bytes"] == b"v1.mp4"
    assert len(meta.sent("POST", "media_publish")) == 1 and len(meta.media) == 1


def test_carousel_keeps_the_order(meta, clock, tmp_path):
    files = [*photos(tmp_path, "b", "a"), video(tmp_path), *photos(tmp_path, "c")]
    Desk(meta, clock, publish_instagram, files).until_done()
    *children, parent = meta.sent("POST", "IG1/media")
    assert all(c["is_carousel_item"] == "true" and "caption" not in c for c in children)
    assert [c.get("alt_text") for c in children] == ["alt b", "alt a", None, "alt c"]
    assert children[2]["media_type"] == "VIDEO"
    assert (parent["media_type"], parent["caption"]) == ("CAROUSEL", TEXT)
    boxes = [meta.containers[c] for c in parent["children"].split(",")]
    assert [b.get("photo") or b["bytes"] for b in boxes] == [
        b"b.jpg",
        b"a.jpg",
        b"v1.mp4",
        b"c.jpg",
    ]
    assert len(meta.media) == 1


def test_empty_alt_text_is_not_sent(meta, clock, tmp_path):
    files = [ArtFile("a", "photo", piece(tmp_path, "a.jpg"))]
    Desk(meta, clock, publish_instagram, files).until_done()
    assert "alt_text" not in meta.sent("POST", "IG1/media")[0]


def _every_cut(tmp_path, publish, files, count):
    """Lose each request, and then each answer, of a normal publication."""
    clock = Clock()
    clean = FakeMeta(clock)
    Desk(clean, clock, publish, files).until_done()
    assert count(clean) == 1
    for number in range(len(clean.calls)):
        for when in ("before", "after"):
            clock = Clock()
            meta = FakeMeta(clock)
            meta.cut(number, when)
            Desk(meta, clock, publish, files).until_done()
            assert count(meta) == 1, (number, when, clean.calls[number][:2])


@pytest.mark.parametrize("shape", ["photo", "reel", "carousel"])
def test_instagram_cut_at_every_step_never_duplicates(tmp_path, shape):
    files = {
        "photo": photos(tmp_path, "a"),
        "reel": [video(tmp_path)],
        "carousel": [*photos(tmp_path, "a", "b"), video(tmp_path)],
    }[shape]
    _every_cut(tmp_path, publish_instagram, files, lambda m: len(m.media))


def test_resume_does_not_upload_finished_pieces_again(meta, clock, tmp_path):
    files = [*photos(tmp_path, "a", "b"), video(tmp_path)]
    desk = Desk(meta, clock, publish_instagram, files)
    meta.cut_on("POST", "media_publish", "before")
    with pytest.raises(PublishError):
        desk.once()
    before = len(meta.containers)
    desk.until_done()
    assert len(meta.containers) == before
    assert len(meta.photos) == 2 and len(meta.media) == 1


def test_a_lost_answer_finds_the_right_publication(meta, clock, tmp_path):
    meta.show_on_instagram(TEXT)  # the same words, published days ago
    clock.advance(days=2)
    desk = Desk(meta, clock, publish_instagram, photos(tmp_path, "a"))
    meta.cut_on("POST", "media_publish", "after")
    result = desk.until_done()
    assert len(meta.sent("POST", "media_publish")) == 1
    assert result.external_id == meta.media[-1]["id"] != "M0"
    assert result.url == meta.media[-1]["permalink"]


def test_published_but_not_listed_is_still_published(meta, clock, tmp_path):
    desk = Desk(meta, clock, publish_instagram, photos(tmp_path, "a"))
    meta.cut_on("POST", "media_publish", "after")
    with pytest.raises(PublishError):
        desk.once()
    meta.media.clear()
    result = desk.once()
    assert result.status is PubStatus.published and result.url is None and result.warnings


def test_a_request_that_never_arrived_waits_two_minutes(meta, clock, tmp_path):
    desk = Desk(meta, clock, publish_instagram, photos(tmp_path, "a"))
    meta.cut_on("POST", "media_publish", "before")
    with pytest.raises(PublishError):
        desk.once()
    clock.advance(seconds=30)
    with pytest.raises(PublishError):
        desk.once()  # Meta may still be working on it
    assert len(meta.sent("POST", "media_publish")) == 1
    clock.advance(seconds=100)
    desk.once()
    sent = meta.sent("POST", "media_publish")
    assert len(sent) == 2 and sent[0] == sent[1] and len(meta.media) == 1


@pytest.mark.parametrize("already_sent", [True, False])
def test_expired_containers_start_over(meta, clock, tmp_path, already_sent):
    files = photos(tmp_path, "a", "b")
    desk = Desk(meta, clock, publish_instagram, files)
    if already_sent:
        meta.cut_on("POST", "media_publish", "before")
    else:
        meta.cut(7, "before")  # both photos are there, the carousel is not
    with pytest.raises(PublishError):
        desk.once()
    assert desk.state
    clock.advance(hours=25)  # the computer was off
    desk.until_done()
    assert len(meta.media) == 1 and len(meta.photos) == 4


@pytest.mark.parametrize("trace", ["expired", "gone"])
def test_the_profile_has_the_last_word(meta, clock, tmp_path, trace):
    """Sent, public, and the container no longer says so: never a second publication."""
    desk = Desk(meta, clock, publish_instagram, photos(tmp_path, "a"))
    meta.cut_on("POST", "media_publish", "after")
    with pytest.raises(PublishError):
        desk.once()
    (container,) = meta.containers.values()
    container["published"] = False
    if trace == "gone":
        meta.containers.clear()
    clock.advance(hours=25)
    result = desk.until_done()
    assert desk.errors == [] and len(meta.media) == 1
    assert result.external_id == meta.media[0]["id"]


def test_a_vanished_container_starts_over(meta, clock, tmp_path):
    desk = Desk(meta, clock, publish_instagram, photos(tmp_path, "a"))
    meta.cut_on("POST", "media_publish", "before")
    with pytest.raises(PublishError):
        desk.once()
    meta.containers.clear()
    desk.until_done()
    assert len(meta.media) == 1


def test_an_upload_error_that_was_not_true(meta, clock, tmp_path):
    meta.soft_upload_error = True
    desk = Desk(meta, clock, publish_instagram, [video(tmp_path)])
    desk.until_done()
    assert desk.errors == [] and len(meta.containers) == len(meta.media) == 1


def test_an_upload_that_really_failed_starts_over(meta, clock, tmp_path):
    meta.lost_uploads = 1
    desk = Desk(meta, clock, publish_instagram, [video(tmp_path), *photos(tmp_path, "a")])
    desk.until_done()
    assert len(meta.media) == 1
    assert len([c for c in meta.containers.values() if c["kind"] == "VIDEO"]) == 2


def test_a_rejected_video_is_sent_again(meta, clock, tmp_path):
    meta.reject_next_video = True
    desk = Desk(meta, clock, publish_instagram, [video(tmp_path)])
    desk.until_done()
    assert len(desk.errors) == 1 and len(meta.media) == 1


def test_instagram_copyright_match_is_a_notice(meta, clock, tmp_path):
    meta.matches = True
    result = Desk(meta, clock, publish_instagram, [video(tmp_path)]).until_done()
    assert result.warnings == ["Instagram detectó música con derechos en este reel"]


def test_no_instagram_account(meta, clock, tmp_path):
    token = replace(TOKEN, ig_user_id=None)
    with pytest.raises(PublishError, match="Instagram"):
        Desk(meta, clock, publish_instagram, photos(tmp_path, "a"), token=token).once()
    assert meta.calls == []


# -- Facebook ---------------------------------------------------------------------


@pytest.mark.parametrize("names", [("a",), ("b", "a", "c")])
def test_album_and_single_photo(meta, clock, tmp_path, names):
    result = Desk(meta, clock, publish_facebook, photos(tmp_path, *names)).until_done()
    (sent,) = meta.sent("POST", "P1/feed")
    (post,) = meta.feed
    assert sent["message"] == TEXT
    assert post["photos"] == [f"{n}.jpg".encode() for n in names]
    assert (result.external_id, result.url) == (post["id"], post["permalink_url"])


def test_reel_goes_through_video_reels(meta, clock, tmp_path):
    desk = Desk(meta, clock, publish_facebook, [video(tmp_path)])
    result = desk.until_done()
    assert meta.videos["V1"]["bytes"] == b"v1.mp4" and meta.videos["V1"]["text"] == TEXT
    assert (result.external_id, result.url) == ("V1", "https://www.facebook.com/reel/V1/")
    assert desk.state["reel"] == "fbf:V1" and meta.feed == []


@pytest.mark.parametrize("shape", ["photo", "album"])
def test_facebook_album_cut_at_every_step_never_duplicates(tmp_path, shape):
    files = photos(tmp_path, *(("a",) if shape == "photo" else ("a", "b", "c")))
    _every_cut(tmp_path, publish_facebook, files, lambda m: len(m.feed))


def test_facebook_reel_cut_at_every_step_never_duplicates(tmp_path):
    files = [video(tmp_path)]
    _every_cut(tmp_path, publish_facebook, files, lambda m: len(m.published_reels()))


def test_doubt_after_sending_an_album(meta, clock, tmp_path):
    meta.show_on_page(TEXT, "https://www.facebook.com/old")  # the same words, days ago
    clock.advance(days=2)
    desk = Desk(meta, clock, publish_facebook, photos(tmp_path, "a", "b"))
    meta.cut_on("POST", "P1/feed", "after")
    result = desk.until_done()
    assert len(meta.sent("POST", "P1/feed")) == 1 and result.external_id == meta.feed[-1]["id"]
    assert result.external_id != "P1_0" and len(meta.photos) == 2


def test_an_album_that_never_arrived_waits_ten_minutes(meta, clock, tmp_path):
    desk = Desk(meta, clock, publish_facebook, photos(tmp_path, "a", "b"))
    meta.cut_on("POST", "P1/feed", "before")
    with pytest.raises(PublishError):
        desk.once()
    # its reel, with the same words, is another publication
    meta.show_on_page(TEXT, "https://www.facebook.com/reel/V9/", "P1_9")
    clock.advance(minutes=9)
    with pytest.raises(PublishError):
        desk.once()
    assert len(meta.sent("POST", "P1/feed")) == 1
    clock.advance(minutes=2)
    desk.once()
    assert [p["message"] for p in meta.feed] == [TEXT, TEXT] and len(meta.photos) == 2


def test_doubt_after_finishing_a_reel(meta, clock, tmp_path):
    desk = Desk(meta, clock, publish_facebook, [video(tmp_path)])
    meta.cut(2, "before")  # start, upload, finish
    with pytest.raises(PublishError):
        desk.once()
    assert desk.state["reel"] == "fbf:V1" and meta.published_reels() == []
    desk.until_done()
    assert len(meta.videos) == 1 and len(meta.published_reels()) == 1


@pytest.mark.parametrize("trouble", ["dead", "incomplete", "dead before finishing"])
def test_dead_or_incomplete_video_starts_over(meta, clock, tmp_path, trouble):
    dead = trouble != "incomplete"
    meta.videos["V0"] = {"bytes": None, "at": START, "text": None, "dead": dead}
    desk = Desk(meta, clock, publish_facebook, [video(tmp_path)])
    desk.save({"reel": "fbv:V0" if "before" in trouble else "fbf:V0"})
    result = desk.until_done()
    assert result.external_id == "V1" and len(meta.published_reels()) == 1
    for message in desk.errors:
        assert "verifica" not in message.lower() and "vuelve a aprobar" not in message.lower()


def test_old_hidden_photos_are_uploaded_again(meta, clock, tmp_path):
    desk = Desk(meta, clock, publish_facebook, photos(tmp_path, "a", "b"))
    meta.cut_on("POST", "P1/feed", "before")
    with pytest.raises(PublishError):
        desk.once()
    clock.advance(hours=21)
    desk.until_done()
    assert len(meta.photos) == 4 and len(meta.feed) == 1


def test_hidden_photos_that_vanished_are_uploaded_again(meta, clock, tmp_path):
    desk = Desk(meta, clock, publish_facebook, photos(tmp_path, "a", "b"))
    meta.cut_on("POST", "P1/feed", "before")
    with pytest.raises(PublishError):
        desk.once()
    meta.photos.clear()
    clock.advance(minutes=11)
    desk.until_done(attempts=12)
    assert len(meta.photos) == 2 and len(meta.feed) == 1


def test_facebook_copyright_match_is_a_notice(meta, clock, tmp_path):
    meta.matches = True
    result = Desk(meta, clock, publish_facebook, [video(tmp_path)]).until_done()
    assert result.warnings == ["Facebook detectó música con derechos en este reel"]


# -- both -------------------------------------------------------------------------


@pytest.mark.parametrize("publish", [publish_instagram, publish_facebook])
@pytest.mark.parametrize("kind", ["photo", "video"])
def test_lost_permission_keeps_the_progress(meta, clock, tmp_path, publish, kind):
    files = photos(tmp_path, "a") if kind == "photo" else [video(tmp_path)]
    desk = Desk(meta, clock, publish, files)
    meta.cut(1, "before")
    with pytest.raises(PublishError):
        desk.once()
    saved, meta.token_ok = desk.saved, False
    with pytest.raises(MetaAuthError):
        desk.once()
    assert desk.saved == saved
    meta.token_ok = True
    desk.until_done()
    assert len(meta.media) + len(meta.feed) + len(meta.published_reels()) == 1
