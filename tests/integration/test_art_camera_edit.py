"""A reel made only of photos, from the batch to the final file."""

from __future__ import annotations

import pytest
from PIL import Image

from bscode_studio.art import build, edit, posts
from bscode_studio.art.framing import WHOLE, Framing, Spot, from_dict
from bscode_studio.art.intake import ArtError, add_asset, create_batch
from bscode_studio.art.look import Look, edit_look
from bscode_studio.art.posts import SoundSpec
from bscode_studio.authoring.base import AuthorError
from bscode_studio.authoring.chain import ChainAuthor
from bscode_studio.db.models import ArtAsset, ArtPost
from bscode_studio.domain.enums import ArtState
from tests.art_support import clip, media, quick_edits, save_song, song, texture

pytestmark = pytest.mark.render
ZONE, FAR = {"x": 30, "y": 30, "width": 55}, {"x": 65, "y": 65, "width": 55}
SIZE = (1500, 2000)


def row(view="whole", beats=6, zones=(), piece=1) -> dict:
    return {"piece": piece, "start": 0, "beats": beats, "shows": "el rostro", "why": "ritmo",
            "finished": False, "cover": False, "view": view, "zones": list(zones)}  # fmt: skip


GOOD = [row(beats=5), row("detail", 6, [ZONE]), row("travel", 10, [FAR, ZONE]), row(beats=6)]


class Claude:
    name = "claude"

    def __init__(self) -> None:
        self.plan, self.images, self.works = GOOD, [], []

    def answer(self, prompt, schema, images=()):
        self.images = list(images)
        if self.plan is None:
            raise AuthorError("sin cuota")
        return {"why": "mira la obra", "works": self.works, "cuts": self.plan}


@pytest.fixture
def claude() -> Claude:
    return Claude()


@pytest.fixture
def svc(make_svc, claude):
    return make_svc(author=ChainAuthor([claude]))


@pytest.fixture
def batch(svc) -> str:
    return create_batch(svc, "marca_uno")


@pytest.fixture
def photo(svc, batch, tmp_path):
    seeds = iter(range(100))

    def make(image: Image.Image | None = None, size=SIZE) -> str:
        path = tmp_path / "p.jpg"
        (image or texture(next(seeds), size)).save(path)
        return add_asset(svc, batch, path)

    return make


@pytest.fixture
def made(monkeypatch):
    return quick_edits(monkeypatch)


def get(svc, post_id: str) -> ArtPost:
    with svc.session_factory() as session:
        return session.get(ArtPost, post_id)


def pieces(svc, post_id: str):
    with svc.session_factory() as session:
        return build.load_pieces(session, post_id)


def views(svc, post_id: str) -> list[str]:
    return [from_dict(c["framing"]).view for c in get(svc, post_id).edit["cuts"]]


def prepare(svc, post_id: str) -> ArtPost:
    posts.prepare_post(svc, post_id)
    post = get(svc, post_id)
    assert post.state is ArtState.ready, post.error
    return post


@pytest.fixture
def ready(svc, batch, photo, made, tmp_path) -> str:
    """One photo and a song of 120 beats per minute."""
    post_id = posts.create_edit(svc, batch, [photo()])
    posts.set_sound(
        svc, post_id, SoundSpec("file"), save_song(tmp_path / "s.wav", song(120, 30)[0])
    )
    prepare(svc, post_id)
    return post_id


def test_one_photo_becomes_a_reel_with_music(svc, ready, made):
    post = get(svc, ready)
    assert build.is_edit(post) and build.format_of(post, pieces(svc, ready)) == "reel"
    (takes,) = made
    assert [t.framing.view for t in takes] == ["whole", "detail", "travel", "whole"]
    assert takes[1].framing == Framing("detail", Spot(0.3, 0.3, 0.55))
    final = media(build.post_dir(svc, post) / "final.mp4")
    assert final["audio"] is not None
    assert 9 <= sum(t.frames for t in takes) / 30 <= 15


def test_the_reel_keeps_to_the_work(svc, batch, photo, made, claude):
    drawn = {"left": 20, "top": 20, "right": 80, "bottom": 75}
    paper = {"left": 10, "top": 10, "right": 90, "bottom": 90}
    claude.works = [{"piece": 1, "work": drawn, "clean": paper}]
    post_id = posts.create_edit(svc, batch, [photo()])
    posts.set_sound(svc, post_id, SoundSpec("none"))
    post = prepare(svc, post_id)
    (takes,) = made
    (scene,) = {t.framing.scene for t in takes}
    assert scene.work.left == pytest.approx(0.2) and scene.clean.right == pytest.approx(0.89)
    assert [from_dict(c["framing"]).scene for c in post.edit["cuts"]] == [scene] * 4


def test_claude_sees_the_photo_with_rulers(svc, batch, photo, made, claude, monkeypatch):
    monkeypatch.setattr(edit, "edit_look", lambda svc, assets: Look([b"sheet"], [], [b"ruler"]))
    post_id = posts.create_edit(svc, batch, [photo()])
    posts.set_sound(svc, post_id, SoundSpec("none"))
    prepare(svc, post_id)
    assert claude.images == [b"sheet", b"ruler"]


def test_the_rulers_are_around_the_photo(svc, batch, photo, tmp_path):
    import io

    video = add_asset(svc, batch, clip(tmp_path / "v.mp4", 9, tone=None))
    ids = [photo(Image.new("RGB", (2000, 1000), (200, 30, 30))), video, photo(size=(600, 800))]
    with svc.session_factory() as session:
        look = edit_look(svc, [(n + 1, session.get(ArtAsset, i)) for n, i in enumerate(ids)])
    assert len(look.rulers) == 2  # only the photos
    first = Image.open(io.BytesIO(look.rulers[0])).convert("RGB")
    assert 950 <= max(first.size) <= 1200
    red = [x for x in range(first.width) if first.getpixel((x, first.height // 2))[0] > 150
           and first.getpixel((x, first.height // 2))[1] < 90]  # fmt: skip
    assert 850 <= len(red) < first.width  # the photo is whole and the ruler does not cover it


def test_without_claude_it_is_a_reel_too(svc, batch, photo, made, claude):
    claude.plan = None
    post_id = posts.create_edit(svc, batch, [photo()])
    posts.set_sound(svc, post_id, SoundSpec("none"))
    post = prepare(svc, post_id)
    assert views(svc, post_id) == ["whole", "travel", "whole"]
    notices = edit.edit_notices(post, pieces(svc, post_id))
    assert any("salió sin Claude" in n for n in notices)


def on_a_table(size=SIZE) -> Image.Image:
    """A drawing on a sheet of paper, photographed on a red table."""
    image = Image.new("RGB", size, (150, 40, 44))
    image.paste(Image.new("RGB", (1000, 1400), (236, 232, 220)), (250, 300))
    image.paste(texture(5, (600, 800)), (450, 600))
    return image


@pytest.mark.parametrize("answers", ["nothing", "no works"])
def test_the_table_is_out_even_if_claude_does_not_help(svc, batch, photo, made, claude, answers):
    if answers == "nothing":
        claude.plan = None
    post_id = posts.create_edit(svc, batch, [photo(on_a_table())])
    posts.set_sound(svc, post_id, SoundSpec("none"))
    post = prepare(svc, post_id)
    (takes,) = made
    (scene,) = {t.framing.scene for t in takes}
    clean, work = scene.clean, scene.work
    assert clean.left >= 0.16 and clean.top >= 0.145
    assert clean.right <= 0.84 and clean.bottom <= 0.855
    assert work.left <= 0.305 and work.top <= 0.305 and work.right >= 0.695 and work.bottom >= 0.695
    assert [from_dict(c["framing"]).scene for c in post.edit["cuts"]] == [scene] * len(takes)
    assert {t.framing.view for t in takes} >= {"whole", "travel"}


def test_a_small_photo_says_so(svc, batch, photo, made):
    post_id = posts.create_edit(svc, batch, [photo(size=(600, 800))])
    posts.set_sound(svc, post_id, SoundSpec("none"))
    post = prepare(svc, post_id)
    assert views(svc, post_id) == ["whole"]
    notices = edit.edit_notices(post, pieces(svc, post_id))
    assert "La foto es pequeña: no me acerqué para que no se vea borrosa" in notices


def test_with_several_it_says_which_one_is_small(svc, batch, photo, made, claude):
    claude.plan = None
    post_id = posts.create_edit(svc, batch, [photo(), photo(size=(600, 800))])
    posts.set_sound(svc, post_id, SoundSpec("none"))
    notices = edit.edit_notices(prepare(svc, post_id), pieces(svc, post_id))
    assert "La pieza 2 es pequeña: no me acerqué para que no se vea borrosa" in notices
    assert not any("pieza 1" in n for n in notices)


def test_bare_paper_is_left_out(svc, batch, photo, made, claude):
    paper = Image.new("RGB", SIZE, (238, 234, 226))
    paper.paste(texture(1, (900, 900)), (100, 150))
    claude.plan = [*GOOD[:3], row("detail", 4, [{"x": 50, "y": 85, "width": 50}]), GOOD[3]]
    post_id = posts.create_edit(svc, batch, [photo(paper)])
    posts.set_sound(svc, post_id, SoundSpec("none"))
    prepare(svc, post_id)
    assert views(svc, post_id) == ["whole", "detail", "travel", "whole"]


def test_what_he_changes_wins(svc, ready, made):
    shown = get(svc, ready).edit["cuts"]
    rows = [(0, 2.0), (2, 4.5), (1, shown[1]["seconds"])]  # he does not want it whole at the end
    posts.change_cuts(svc, ready, 1, rows)
    prepare(svc, ready)
    assert views(svc, ready) == ["whole", "travel", "detail"]
    assert [t.framing.view for t in made[-1]] == ["whole", "travel", "detail"]


def test_an_edit_from_before_is_shown_whole(svc, batch, photo, made, tmp_path, claude):
    video = add_asset(svc, batch, clip(tmp_path / "v.mp4", 9, tone=None))
    claude.plan = [row(piece=1, beats=14), row(piece=2)]
    post_id = posts.create_edit(svc, batch, [video, photo()])
    posts.set_sound(svc, post_id, SoundSpec("none"))
    prepare(svc, post_id)
    with svc.session_factory() as session:
        post = session.get(ArtPost, post_id)
        old = {**post.edit}
        old["versions"] = [{**v, "cuts": [_old(c) for c in v["cuts"]]} for v in old["versions"]]
        old["cuts"] = [_old(c) for c in old["cuts"]]
        post.edit = old
        session.commit()
    rows = [(n, c["seconds"]) for n, c in enumerate(get(svc, post_id).edit["cuts"])]
    posts.change_cuts(svc, post_id, 1, rows)
    prepare(svc, post_id)
    assert [t.framing for t in made[-1]] == [None, WHOLE]


def _old(cut: dict) -> dict:
    return {k: v for k, v in cut.items() if k != "framing"}


def test_taking_photos_away_keeps_the_reel(svc, batch, photo, made):
    a, b = photo(), photo()
    post_id = posts.create_edit(svc, batch, [a, b])
    posts.set_sound(svc, post_id, SoundSpec("link", "https://www.youtube.com/watch?v=abc", ""))
    posts.set_items(svc, post_id, [b])
    post = get(svc, post_id)
    assert build.is_edit(post) and post.sound["kind"] == "link"
    posts.create_post(svc, batch, [a])
    assert build.is_edit(get(svc, post_id))


def test_ten_pieces_at_most(svc, batch, photo):
    with pytest.raises(ArtError, match="admite hasta 10 piezas"):
        posts.create_edit(svc, batch, [photo(size=(300, 400)) for _ in range(11)])
