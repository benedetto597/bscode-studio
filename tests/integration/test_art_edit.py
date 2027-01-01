"""An edited reel from the clips to the final file: song, cuts, versions and his changes."""

from __future__ import annotations

from datetime import timedelta
from itertools import accumulate

import numpy as np
import pytest
from sqlalchemy import select

from bscode_studio.art import build, edit, posts, prepare, runner
from bscode_studio.art.intake import ArtError, add_asset, create_batch
from bscode_studio.art.look import Look, Shot
from bscode_studio.art.posts import SoundSpec
from bscode_studio.authoring.base import AuthorError
from bscode_studio.authoring.chain import ChainAuthor
from bscode_studio.db.models import ArtPost, ArtPublication
from bscode_studio.domain.enums import ArtState, PubStatus
from tests.art_meta import START, TOKEN, Clock, FakeMeta
from tests.art_support import clip, frame, media, save_song, solid, song, texture

pytestmark = pytest.mark.render


def row(piece, start, beats, shows="el trazo", **more) -> dict:
    base = {"piece": piece, "start": start, "beats": beats, "shows": shows, "why": "ritmo"}
    return base | {"finished": False, "cover": False} | more


PLAN = [
    row(3, 5.0, 4, "obra terminada", finished=True, cover=True),
    row(1, 0.0, 6, "primeros trazos"),
    row(2, 1.0, 8, "el rostro"),
    row(3, 0.0, 6, "obra terminada", finished=True),
]


class Claude:
    """Answers with ``plan``. ``before`` is what happens in the panel while it thinks."""

    name = "claude"

    def __init__(self) -> None:
        self.plan, self.calls, self.before, self.asked, self.images = PLAN, 0, None, "", []

    def answer(self, prompt, schema, images=()):
        self.calls, self.asked, self.images = self.calls + 1, prompt, list(images)
        if self.before:
            self.before()
        if self.plan is None:
            raise AuthorError("sin cuota")
        return {"why": "cuenta la obra", "cuts": self.plan}


@pytest.fixture
def claude() -> Claude:
    return Claude()


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def svc(make_svc, claude, clock):
    return make_svc(author=ChainAuthor([claude]), clock=clock.now)


@pytest.fixture
def batch(svc) -> str:
    return create_batch(svc, "marca_uno", note="Retrato al óleo")


@pytest.fixture
def add(svc, batch, tmp_path):
    def video(seconds=8.0) -> str:
        return add_asset(svc, batch, clip(tmp_path / "v.mp4", seconds, tone=None))

    return video


@pytest.fixture
def made(monkeypatch) -> list[list[prepare.Take]]:
    """Small pictures and a look without ffmpeg, to go fast. Holds the takes of every video."""
    found: list[list[prepare.Take]] = []
    real = prepare.join_takes

    def small(takes, out, size, work):
        assert size == prepare.REEL_SIZE
        found.append(list(takes))
        return real(takes, out, (90, 160), work)

    def look(svc, assets):
        return Look([b"sheet"], [Shot(n, 4.0, 20, 90) for n, a in assets if a.kind == "video"])

    monkeypatch.setattr(prepare, "join_takes", small)
    monkeypatch.setattr(edit, "edit_look", look)
    return found


@pytest.fixture
def post_id(svc, batch, add, made) -> str:
    return posts.create_edit(svc, batch, [add(), add(), add()])


@pytest.fixture
def sing(svc, tmp_path):
    """Put a made-up song on a post. Returns the second of its beats from ``start``."""
    names = iter(range(100))

    def put(post_id: str, bpm=120, seconds=40, start="") -> np.ndarray:
        samples, beats = song(bpm, seconds)
        path = save_song(tmp_path / f"song{next(names)}.wav", samples)
        posts.set_sound(svc, post_id, SoundSpec("file", start=start), path)
        return beats - build.parse_start(start)

    return put


@pytest.fixture
def ready(svc, post_id, sing) -> str:
    sing(post_id)
    posts.prepare_post(svc, post_id)
    assert get(svc, post_id).state is ArtState.ready, get(svc, post_id).error
    return post_id


def get(svc, post_id: str) -> ArtPost:
    with svc.session_factory() as session:
        return session.get(ArtPost, post_id)


def assets(svc, post_id: str) -> list[str]:
    with svc.session_factory() as session:
        return [a.id for _, a in build.load_pieces(session, post_id)]


def shown(svc, post_id: str) -> list[dict]:
    """The cuts of the video, as the screen lists them."""
    return get(svc, post_id).edit["cuts"]


def current(post: ArtPost) -> dict:
    return next(v for v in post.edit["versions"] if v["n"] == post.edit["current"])


def off_beat(takes, beats) -> float:
    ends = np.array(list(accumulate(t.frames for t in takes))) / 30
    return max(np.abs(beats - end).min() for end in ends)


# --- from the song to the file ------


def test_an_edit_waits_for_the_song(svc, post_id, claude):
    posts.prepare_post(svc, post_id)
    assert get(svc, post_id).state is ArtState.draft and claude.calls == 0


def test_song_cuts_and_final_file(svc, post_id, sing, claude, made):
    beats = sing(post_id)
    posts.prepare_post(svc, post_id)
    post = get(svc, post_id)
    assert (post.state, post.error) == (ArtState.ready, None)
    assert claude.calls == 1 and claude.images == [b"sheet"] and "Retrato al óleo" in claude.asked

    (takes,) = made
    ids = assets(svc, post_id)
    assert [c["asset_id"] for c in shown(svc, post_id)] == [ids[2], ids[0], ids[1], ids[2]]
    assert [t.start for t in takes] == pytest.approx([5, 0, 1, 0])
    assert off_beat(takes, beats) < 0.08  # what the ear forgives
    assert [c["seconds"] for c in shown(svc, post_id)] == pytest.approx(
        [t.frames / 30 for t in takes], abs=0.04
    )

    one = current(post)
    assert (one["n"], one["by"], one["why"], one["hint"]) == (1, "claude", "cuenta la obra", "")
    assert [c["shows"] for c in one["cuts"]] == [r["shows"] for r in PLAN]
    final = media(build.post_dir(svc, post) / "final.mp4")
    assert float(final["format"]["duration"]) == pytest.approx(
        sum(t.frames for t in takes) / 30, abs=0.1
    )
    assert final["audio"] and (build.post_dir(svc, post) / "cover.jpg").is_file()
    assert posts.notices(svc, post_id) == []


def test_the_real_size_colors_and_cover(svc, batch, tmp_path, claude):
    """Nothing replaced except Claude: the look, the cuts, the frames and the cover are real."""
    colors = [(200, 30, 40), (30, 60, 190)]
    ids = [
        add_asset(svc, batch, solid(tmp_path / f"{n}.mp4", color, 8))
        for n, color in enumerate(colors)
    ]
    still = tmp_path / "p.jpg"
    texture(1).save(still)
    post_id = posts.create_edit(svc, batch, [*ids, add_asset(svc, batch, still)])
    claude.plan = [row(1, 0, 6), row(2, 0, 6, cover=True), row(3, 0, 4), row(2, 4, 4)]
    posts.set_sound(svc, post_id, SoundSpec("none"))
    posts.prepare_post(svc, post_id)
    post = get(svc, post_id)
    assert post.state is ArtState.ready, post.error
    assert len(claude.images) >= 1 and all(i.startswith(b"\xff\xd8") for i in claude.images)
    final = build.post_dir(svc, post) / "final.mp4"
    found = media(final)
    assert (found["video"]["width"], found["video"]["height"]) == (1080, 1920)
    assert found["audio"] and found["video"]["avg_frame_rate"] == "30/1"
    for second, color in ((1.5, colors[0]), (4.5, colors[1]), (9, colors[1])):
        seen = frame(final, second, tmp_path / "f.png").getpixel((540, 960))
        assert max(abs(a - b) for a, b in zip(seen, color, strict=True)) < 16
    assert build.cover_at(post) == pytest.approx(4.5, abs=0.05)  # the middle of its cut


def test_no_music_is_cut_by_time(svc, post_id, claude, made):
    posts.set_sound(svc, post_id, SoundSpec("none"))
    posts.prepare_post(svc, post_id)
    assert get(svc, post_id).state is ArtState.ready
    assert [t.frames for t in made[0]] == [60, 90, 120, 90]
    assert posts.notices(svc, post_id) == []  # he chose silence: nothing to warn about


def test_a_song_without_a_clear_beat_says_so(svc, post_id, tmp_path, made):
    noise = np.random.default_rng(3).normal(0, 0.2, 22_050 * 30).astype(np.float32)
    path = save_song(tmp_path / "noise.wav", noise)
    posts.set_sound(svc, post_id, SoundSpec("file"), path)
    posts.prepare_post(svc, post_id)
    assert [t.frames for t in made[0]] == [60, 90, 120, 90]
    assert posts.notices(svc, post_id) == [
        "No encontré un ritmo claro en esta canción: corté por tiempo"
    ]


# --- another song ------


def test_another_song_keeps_the_cuts_without_asking_claude(svc, ready, sing, claude, made):
    before = shown(svc, ready)
    beats = sing(ready, bpm=96, start="0:03")
    posts.prepare_post(svc, ready)
    assert get(svc, ready).state is ArtState.ready and claude.calls == 1
    after = shown(svc, ready)
    assert [(c["asset_id"], c["start"]) for c in after] == [
        (c["asset_id"], c["start"]) for c in before
    ]
    assert off_beat(made[-1], beats) < 0.08
    assert len(get(svc, ready).edit["versions"]) == 1


def test_a_short_song_shortens_and_a_long_one_brings_everything_back(svc, ready, sing, made):
    whole = sum(c["seconds"] for c in shown(svc, ready))
    sing(ready, seconds=30, start="0:20")
    posts.prepare_post(svc, ready)
    assert sum(t.frames for t in made[-1]) / 30 <= 10
    assert posts.notices(svc, ready) == ["La canción se acaba antes: acorté el edit"]
    sing(ready)
    posts.prepare_post(svc, ready)
    assert sum(c["seconds"] for c in shown(svc, ready)) == pytest.approx(whole, abs=0.3)
    assert posts.notices(svc, ready) == []


def test_too_little_song_is_said_at_once_for_a_file_and_later_for_a_link(
    svc, post_id, tmp_path, claude
):
    message = "Desde ahí quedan menos de 9 segundos de canción: elige otro comienzo"
    path = save_song(tmp_path / "s.wav", song(120, 20)[0])
    with pytest.raises(ArtError, match=message):
        posts.set_sound(svc, post_id, SoundSpec("file", start="0:12"), path)
    link = SoundSpec("link", "https://www.youtube.com/watch?v=abc", "0:12")
    posts.set_sound(svc, post_id, link)

    def fetch(url, folder, *, audio_only):
        folder.mkdir(parents=True, exist_ok=True)
        return save_song(folder / "s.wav", song(120, 20)[0])

    posts.prepare_post(svc, post_id, fetch=fetch)
    post = get(svc, post_id)
    assert (post.state, post.error) == (ArtState.failed, message) and claude.calls == 0


# --- his changes ------


def rows(svc, post_id: str) -> list[tuple[int, float]]:
    return [(n, c["seconds"]) for n, c in enumerate(shown(svc, post_id))]


def test_his_changes_make_a_version_and_old_ones_come_back(svc, ready, claude, made):
    first = shown(svc, ready)
    for turn in range(1, 8):
        mine = rows(svc, ready)
        mine[1] = (1, mine[1][1] + (0.5 if turn % 2 else -0.5))
        posts.change_cuts(svc, ready, turn, mine)
        assert get(svc, ready).state is ArtState.draft
        posts.prepare_post(svc, ready)
    post = get(svc, ready)
    assert [v["n"] for v in post.edit["versions"]] == [4, 5, 6, 7, 8] and claude.calls == 1
    assert current(post)["n"] == 8 and current(post)["by"] == "hand"
    assert shown(svc, ready)[1]["seconds"] == pytest.approx(first[1]["seconds"] + 0.5, abs=0.05)
    posts.use_version(svc, ready, 7)
    posts.prepare_post(svc, ready)
    assert shown(svc, ready)[1]["seconds"] == pytest.approx(first[1]["seconds"], abs=0.05)
    assert get(svc, ready).edit["current"] == 7 and len(get(svc, ready).edit["versions"]) == 5
    with pytest.raises(ArtError, match="Esa versión ya no existe"):
        posts.use_version(svc, ready, 1)


def test_order_and_removal_are_his_even_back_in_time(svc, ready, claude, made):
    a, b, c, d = rows(svc, ready)
    posts.change_cuts(svc, ready, 1, [d, c, b])
    posts.prepare_post(svc, ready)
    ids = assets(svc, ready)
    assert [x["asset_id"] for x in shown(svc, ready)] == [ids[2], ids[1], ids[0]]
    assert [t.start for t in made[-1]] == pytest.approx([0, 1, 0])
    posts.use_version(svc, ready, 1)
    posts.prepare_post(svc, ready)
    posts.change_cuts(svc, ready, 1, [b, c, a, d][::-1])  # the clip goes back: it is his choice
    posts.prepare_post(svc, ready)
    assert get(svc, ready).state is ArtState.ready and claude.calls == 1


def test_limits_say_what_to_do(svc, ready):
    a, b, c, d = rows(svc, ready)
    for bad in ([a, b], [], [(0, 8.0)] + [(1, 8.0), (2, 8.0), (3, 8.0), (0, 30.0)]):
        with pytest.raises(ArtError):
            posts.change_cuts(svc, ready, 1, bad)
    with pytest.raises(ArtError, match="Un reel editado dura entre 8 y 60 segundos"):
        posts.change_cuts(svc, ready, 1, [a, b])
    for bad in ([a, b, c, (9, 2.0)], [a, b, c, c], [a, b, c, (3, float("nan"))]):
        with pytest.raises(ArtError, match="No pude leer los tramos"):
            posts.change_cuts(svc, ready, 1, bad)
    with pytest.raises(ArtError, match="El edit cambió: recarga la página"):
        posts.change_cuts(svc, ready, 2, [a, b, c, d])
    assert get(svc, ready).state is ArtState.ready  # nothing was touched


def test_a_change_before_the_first_video_is_refused(svc, post_id):
    for change in (
        lambda: posts.change_cuts(svc, post_id, 1, [(0, 9.0)]),
        lambda: posts.ask_again(svc, post_id, ""),
    ):
        with pytest.raises(ArtError):
            change()


def test_an_edit_keeps_at_least_one_video(svc, batch, add, made, tmp_path, claude):
    stills = []
    for n in range(4):
        texture(n).save(tmp_path / "p.jpg")
        stills.append(add_asset(svc, batch, tmp_path / "p.jpg"))
    post_id = posts.create_edit(svc, batch, [add(), *stills])
    claude.plan = [*(row(n, 0, 6) for n in range(2, 6)), row(1, 0, 6)]
    posts.set_sound(svc, post_id, SoundSpec("none"))
    posts.prepare_post(svc, post_id)
    with pytest.raises(ArtError, match="Un reel editado necesita al menos un video"):
        posts.change_cuts(svc, post_id, 1, rows(svc, post_id)[:4])


def test_another_version_listens_to_his_words(svc, ready, claude):
    claude.plan = [PLAN[0], row(2, 0, 10, "la mirada"), PLAN[3]]
    posts.ask_again(svc, ready, "  más el rostro  ")
    posts.prepare_post(svc, ready)
    assert claude.calls == 2
    assert "más el rostro" in claude.asked and "primeros trazos" in claude.asked
    post = get(svc, ready)
    assert (current(post)["n"], current(post)["hint"]) == (2, "más el rostro")
    assert post.edit["ask"] is None
    posts.prepare_post(svc, ready)
    assert claude.calls == 2
    with pytest.raises(ArtError, match="200"):
        posts.ask_again(svc, ready, "x" * 201)


def test_a_new_cut_forgets_the_chosen_cover(svc, ready):
    first = shown(svc, ready)[0]["seconds"] / 2
    assert build.cover_at(get(svc, ready)) == pytest.approx(first, abs=0.05)
    posts.set_video(svc, ready, start=None, end=None, cover=5.0)
    posts.prepare_post(svc, ready)
    assert build.cover_at(get(svc, ready)) == 5.0
    posts.change_cuts(svc, ready, 1, rows(svc, ready)[1:])
    posts.prepare_post(svc, ready)
    post = get(svc, ready)
    assert post.cover_second is None  # its cut is gone: the next one with the finished work
    *others, last = shown(svc, ready)
    middle = sum(c["seconds"] for c in others) + last["seconds"] / 2
    assert build.cover_at(post) == pytest.approx(middle, abs=0.05)


# --- the pieces ------


def test_short_clips_are_refused_when_the_edit_is_created(svc, batch, add):
    with pytest.raises(ArtError, match="deben sumar al menos 9 segundos"):
        posts.create_edit(svc, batch, [add(3), add(3)])
    fine = posts.create_edit(svc, batch, [add(5), add(5)])
    with pytest.raises(ArtError, match="deben sumar al menos 9 segundos"):
        posts.set_items(svc, fine, assets(svc, fine)[:1])


def test_removing_a_piece_removes_its_cuts(svc, ready, claude):
    first, second, third = assets(svc, ready)
    posts.set_items(svc, ready, [third, second])
    assert first not in {c["asset_id"] for c in shown(svc, ready)}
    posts.prepare_post(svc, ready)
    post = get(svc, ready)
    assert post.state is ArtState.ready and claude.calls == 1
    assert [c["asset_id"] for c in shown(svc, ready)] == [third, second, third]
    assert posts.notices(svc, ready) == []


def test_when_too_little_is_left_it_is_asked_again(svc, ready, claude):
    first, second, _ = assets(svc, ready)
    posts.set_items(svc, ready, [first, second])
    post = get(svc, ready)
    assert post.edit["current"] is None and post.edit["versions"] == []
    claude.plan = [row(2, 0, 4), row(1, 0, 10), row(2, 2, 10)]
    posts.prepare_post(svc, ready)
    assert claude.calls == 2 and get(svc, ready).state is ArtState.ready


def test_another_post_taking_a_piece_removes_its_cuts(svc, ready, batch, claude):
    first, *_ = assets(svc, ready)
    posts.create_post(svc, batch, [first])
    posts.prepare_post(svc, ready)
    assert first not in {c["asset_id"] for c in shown(svc, ready)} and claude.calls == 1


def test_an_added_piece_waits_for_another_version(svc, ready, add, claude):
    before = shown(svc, ready)
    posts.set_items(svc, ready, [*assets(svc, ready), add()])
    posts.prepare_post(svc, ready)
    assert shown(svc, ready) == before and claude.calls == 1
    assert posts.notices(svc, ready) == ["No usé la pieza 4"]
    posts.set_items(svc, ready, [*assets(svc, ready), add()])
    assert posts.notices(svc, ready) == ["No usé las piezas 4 y 5"]


# --- while Claude thinks, and without it ------


def test_a_change_while_claude_thinks_wins(svc, post_id, sing, claude, tmp_path):
    sing(post_id)

    def another_song():
        claude.before = None
        sing(post_id, bpm=90)

    claude.before = another_song
    posts.prepare_post(svc, post_id)
    post = get(svc, post_id)
    assert post.state is ArtState.draft and not post.edit.get("versions")

    claude.before = lambda: posts.set_items(svc, post_id, assets(svc, post_id)[1:])
    posts.prepare_post(svc, post_id)
    post = get(svc, post_id)
    assert post.state is ArtState.draft and not post.edit.get("versions")
    assert not build.post_dir(svc, post).exists()


def test_without_claude_the_rules_answer_and_say_so(svc, post_id, sing, claude):
    claude.plan = None
    sing(post_id)
    posts.prepare_post(svc, post_id)
    post = get(svc, post_id)
    assert post.state is ArtState.ready and current(post)["by"] == "rules"
    assert posts.notices(svc, post_id) == [
        "Este edit salió sin Claude, con reglas fijas. Pide «Otra versión» para reintentar"
    ]
    claude.plan = PLAN
    posts.ask_again(svc, post_id, "")
    posts.prepare_post(svc, post_id)
    assert current(get(svc, post_id))["by"] == "claude" and posts.notices(svc, post_id) == []


def test_a_good_edit_is_not_replaced_by_the_rules(svc, ready, claude):
    before = shown(svc, ready)
    claude.plan = None
    posts.ask_again(svc, ready, "más corto")
    posts.prepare_post(svc, ready)
    assert shown(svc, ready) == before and len(get(svc, ready).edit["versions"]) == 1
    notice = "Claude no respondió: dejé el edit como estaba. Pide «Otra versión» para reintentar"
    assert posts.notices(svc, ready) == [notice]
    posts.change_cuts(svc, ready, 1, rows(svc, ready)[1:])
    posts.prepare_post(svc, ready)
    assert posts.notices(svc, ready) == []


def test_a_failure_of_ffmpeg_does_not_ask_claude_again(svc, post_id, claude, monkeypatch, made):
    posts.set_sound(svc, post_id, SoundSpec("none"))
    works = prepare.join_takes

    def broken(*args):
        raise ArtError("No pude armar el edit")

    monkeypatch.setattr(prepare, "join_takes", broken)
    posts.prepare_post(svc, post_id)
    post = get(svc, post_id)
    assert (post.state, post.error) == (ArtState.failed, "No pude armar el edit")
    monkeypatch.setattr(prepare, "join_takes", works)
    posts.prepare_post(svc, post_id)
    assert get(svc, post_id).state is ArtState.ready and claude.calls == 1


# --- out ------


def test_an_approved_edit_goes_out_once_per_network(svc, ready, clock):
    meta = FakeMeta(clock)
    posts.set_text(svc, ready, "Retrato", ["oleo"], {})
    posts.set_plan(svc, ready, START + timedelta(hours=1), ["instagram", "facebook"])
    posts.approve_post(svc, ready)
    clock.advance(hours=1)
    for _ in range(2):
        runner.art_tick(svc, connect=lambda *_: (meta.client(), TOKEN), sleep=clock.sleep)
    with svc.session_factory() as session:
        pubs = session.scalars(select(ArtPublication).where(ArtPublication.post_id == ready)).all()
    assert [p.status for p in pubs] == [PubStatus.published] * 2
    final = (build.post_dir(svc, get(svc, ready)) / "final.mp4").read_bytes()
    (reel,) = meta.published_reels()
    assert reel["bytes"] == final and len(meta.media) == 1
    cover = str(round(build.cover_at(get(svc, ready)) * 1000))
    assert abs(int(meta.sent("POST", "IG1/media")[0]["thumb_offset"]) - int(cover)) <= 1
