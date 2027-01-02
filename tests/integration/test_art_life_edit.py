"""The strokes of a photo move inside its reel, from the button to the final file."""

from __future__ import annotations

import copy

import numpy as np
import pytest
from PIL import Image, ImageDraw

from bscode_studio.art import build, edit, posts
from bscode_studio.art.framing import WHOLE
from bscode_studio.art.intake import ArtError, add_asset, create_batch
from bscode_studio.art.life import from_dict
from bscode_studio.art.motion import Life, Stroke
from bscode_studio.art.posts import SoundSpec
from bscode_studio.art.prepare import Take, join_takes
from bscode_studio.authoring.base import AuthorError
from bscode_studio.authoring.chain import ChainAuthor
from bscode_studio.db.models import ArtPost
from bscode_studio.domain.enums import ArtState
from tests.art_support import clip, frame, quick_edits, save_song, song, texture

pytestmark = pytest.mark.render
SIZE = (1080, 1920)
CUTS = [
    {"piece": 1, "start": 0, "beats": 7, "shows": "la obra", "why": "abre", "finished": True,
     "cover": True, "view": "whole", "zones": []},
    {"piece": 1, "start": 0, "beats": 5, "shows": "el cabello", "why": "detalle",
     "finished": False, "cover": False, "view": "detail",
     "zones": [{"x": 30, "y": 30, "width": 60}]},
    {"piece": 1, "start": 0, "beats": 7, "shows": "la obra", "why": "cierra", "finished": True,
     "cover": False, "view": "whole", "zones": []},
]  # fmt: skip


def box(left, top, right, bottom) -> list[dict]:
    return [
        {"x": x, "y": y} for x, y in ((left, top), (right, top), (right, bottom), (left, bottom))
    ]


def mark(name="cabello", outline=None, move="sway") -> dict:
    return {
        "name": name,
        "move": move,
        "outline": outline or box(20, 20, 50, 60),
        "anchor": {"x": 35, "y": 20},
        "toward": {"x": 35, "y": 60},
        "why": "viento",
    }


class Claude:
    """Answers the three questions of a reel that moves: cuts, marks, and the second look."""

    name = "claude"

    def __init__(self) -> None:
        self.marks, self.verdicts, self.asked = [mark()], [], []

    def answer(self, prompt, schema, images=()):
        fields = schema["properties"]
        kind = "cuts" if "cuts" in fields else "marks" if "still" in fields else "check"
        self.asked.append((kind, len(images)))
        if kind == "cuts":
            return {"why": "mira la obra", "works": [], "cuts": copy.deepcopy(CUTS)}
        said = self.marks if kind == "marks" else self.verdicts
        if said is None:
            raise AuthorError("sin cuota")
        return {"idea": "brisa", "still": [], "pieces": copy.deepcopy(said)}

    def count(self, kind: str) -> int:
        return sum(k == kind for k, _ in self.asked)


@pytest.fixture
def claude() -> Claude:
    return Claude()


@pytest.fixture
def svc(make_svc, claude):
    return make_svc(author=ChainAuthor([claude]))


@pytest.fixture
def made(monkeypatch):
    return quick_edits(monkeypatch)


def lines(seed: int = 1, size=SIZE) -> Image.Image:
    """Hair on paper: something to move, and to see moving."""
    image = Image.new("RGB", size, (236, 232, 222))
    draw = ImageDraw.Draw(image)
    w, h = size
    for n in range(16):
        x = w * 0.22 + n * w * 0.016 + seed
        draw.line([(x, h * 0.22), (x + 8, h * 0.4), (x, h * 0.58)], (40, 36, 34), width=4)
    image.paste(texture(seed, (w // 4, h // 6)), (int(w * 0.6), int(h * 0.7)))
    return image


@pytest.fixture
def photo(svc, tmp_path):
    batch = create_batch(svc, "marca_uno")
    seeds = iter(range(1, 50))

    def make() -> str:
        path = tmp_path / "p.png"
        lines(next(seeds) * 9).save(path)
        return add_asset(svc, batch, path)

    make.batch = batch
    return make


def get(svc, post_id: str) -> ArtPost:
    with svc.session_factory() as session:
        return session.get(ArtPost, post_id)


def prepare(svc, post_id: str) -> ArtPost:
    posts.prepare_post(svc, post_id)
    post = get(svc, post_id)
    assert post.state is ArtState.ready, post.error
    return post


@pytest.fixture
def reel(svc, photo, made, claude) -> str:
    post_id = posts.create_edit(svc, photo.batch, [photo()])
    posts.set_sound(svc, post_id, SoundSpec("none"))
    prepare(svc, post_id)
    return post_id


def notices(svc, post_id: str) -> str:
    with svc.session_factory() as session:
        post = session.get(ArtPost, post_id)
        return " ".join(edit.edit_notices(post, build.load_pieces(session, post_id)))


def test_nothing_moves_until_he_asks(svc, reel, made, claude):
    assert claude.count("marks") == 0 and "life" not in get(svc, reel).edit
    assert all(t.life is None for t in made[-1])


def test_the_button_moves_the_strokes(svc, reel, made, claude):
    before = get(svc, reel).edit["cuts"]
    posts.set_life(svc, reel, True)
    post = prepare(svc, reel)
    assert claude.asked[-2:] == [("marks", 1), ("check", 4)] and claude.count("cuts") == 1
    assert post.edit["cuts"] == before  # same camera
    life = post.edit["life"]
    assert life["on"] and life["strength"] == "normal" and not life["unanswered"]
    (kept,) = life["photos"].values()
    takes = made[-1]
    assert [t.life for t in takes] == [from_dict(kept)] * 3
    assert [s.name for s in takes[0].life.strokes] == ["cabello"]
    assert [t.at for t in takes] == [0, takes[0].frames, takes[0].frames + takes[1].frames]
    assert {t.total for t in takes} == {sum(t.frames for t in takes)}
    assert {t.strength for t in takes} == {1.0} and {t.beats for t in takes} == {()}


def test_it_goes_back_and_forth_without_asking_again(svc, reel, made, claude):
    posts.set_life(svc, reel, True)
    prepare(svc, reel)
    asked = list(claude.asked)
    posts.set_life(svc, reel, False)
    prepare(svc, reel)
    assert all(t.life is None for t in made[-1])
    posts.set_life(svc, reel, True)
    post = prepare(svc, reel)
    assert made[-1][0].life is not None and claude.asked == asked
    n = post.edit["current"]
    rows = [(i, c["seconds"]) for i, c in enumerate(post.edit["cuts"])][::-1]
    posts.change_cuts(svc, reel, n, rows)
    prepare(svc, reel)
    posts.ask_again(svc, reel, "más lento")
    prepare(svc, reel)
    assert made[-1][0].life is not None and claude.count("marks") == 1


def test_he_turns_a_piece_off_and_chooses_how_much(svc, reel, made, claude):
    claude.marks = [mark("uno", box(20, 20, 35, 60)), mark("dos", box(36, 20, 50, 60))]
    posts.set_life(svc, reel, True)
    post = prepare(svc, reel)
    (asset,) = post.edit["life"]["photos"]
    posts.adjust_life(svc, reel, "strong", {(asset, 1)})
    post = prepare(svc, reel)
    assert made[-1][0].strength == 1.5
    assert [s.on for s in made[-1][0].life.strokes] == [False, True]
    posts.adjust_life(svc, reel, "soft", {(asset, 0), (asset, 1)})
    assert [s["on"] for s in get(svc, reel).edit["life"]["photos"][asset]["strokes"]] == [True] * 2
    with pytest.raises(ArtError):
        posts.adjust_life(svc, reel, "enorme", {(asset, 0)})
    with pytest.raises(ArtError):
        posts.adjust_life(svc, reel, "soft", {("otra", 9)})
    posts.adjust_life(svc, reel, "soft", set())
    assert get(svc, reel).edit["life"]["on"] is False  # nothing left: the work rests


def test_the_second_look_counts(svc, reel, made, claude):
    claude.marks = [mark("uno", box(20, 20, 35, 60)), mark("dos", box(36, 20, 50, 60))]
    claude.verdicts = [
        {"number": 1, "verdict": "softer", "seen": "roza"},
        {"number": 2, "verdict": "remove", "seen": "dobla"},
    ]
    posts.set_life(svc, reel, True)
    prepare(svc, reel)
    assert [(s.name, s.gain) for s in made[-1][0].life.strokes] == [("uno", 0.5)]


def test_without_the_second_look_it_still_moves(svc, reel, made, claude):
    claude.verdicts = None
    posts.set_life(svc, reel, True)
    prepare(svc, reel)
    assert [s.name for s in made[-1][0].life.strokes] == ["cabello"]


def test_without_claude_the_reel_stays_as_it_was(svc, reel, made, claude):
    claude.marks = None
    posts.set_life(svc, reel, True)
    life = prepare(svc, reel).edit["life"]
    assert life["on"] is False and life["unanswered"] is True and life["photos"] == {}
    assert all(t.life is None for t in made[-1])
    assert "Claude no respondió" in notices(svc, reel) and "trazos" in notices(svc, reel)
    claude.marks = [mark()]
    posts.set_life(svc, reel, True)
    life = prepare(svc, reel).edit["life"]
    assert life["on"] and not life["unanswered"] and "no respondió" not in notices(svc, reel)


@pytest.mark.parametrize("nothing", [[], [mark("gota", box(70, 5, 75, 10), "fall")]])
def test_a_work_with_nothing_to_move_rests(svc, reel, made, claude, nothing):
    """Also when the only mark is a loose piece that is not there."""
    claude.marks = nothing
    posts.set_life(svc, reel, True)
    life = prepare(svc, reel).edit["life"]
    assert life["on"] is False and not life["unanswered"]
    assert claude.count("check") == 0 and all(t.life is None for t in made[-1])
    assert "nada que mover" in notices(svc, reel)
    claude.marks = [mark()]
    posts.set_life(svc, reel, True)  # he may ask again
    assert prepare(svc, reel).edit["life"]["on"] and "nada que mover" not in notices(svc, reel)


def test_only_reels_with_photos_have_strokes(svc, photo, made, claude, tmp_path):
    video = add_asset(svc, photo.batch, clip(tmp_path / "v.mp4", 12))
    alone = posts.create_post(svc, photo.batch, [photo()])
    only_video = posts.create_edit(svc, photo.batch, [video])
    posts.set_sound(svc, only_video, SoundSpec("none"))
    fresh = posts.create_edit(svc, photo.batch, [photo()])
    for post_id in (alone, only_video, fresh):  # the last one has no cuts yet
        with pytest.raises(ArtError):
            posts.set_life(svc, post_id, True)


def test_a_piece_that_leaves_takes_its_marks(svc, photo, made, claude):
    first, second = photo(), photo()
    plan = [{**c, "piece": n} for c, n in zip(CUTS, (1, 2, 1), strict=True)]
    claude_cuts = list(CUTS)
    try:
        CUTS[:] = plan
        post_id = posts.create_edit(svc, photo.batch, [first, second])
        posts.set_sound(svc, post_id, SoundSpec("none"))
        prepare(svc, post_id)
    finally:
        CUTS[:] = claude_cuts
    posts.set_life(svc, post_id, True)
    assert set(prepare(svc, post_id).edit["life"]["photos"]) == {first, second}
    assert claude.count("marks") == 2
    posts.set_items(svc, post_id, [first])
    assert set(get(svc, post_id).edit["life"]["photos"]) == {first}


def test_a_change_in_the_middle_wins(svc, reel, made, claude, monkeypatch):
    posts.set_life(svc, reel, True)
    original = claude.answer

    def slow(prompt, schema, images=()):
        if "still" in schema["properties"]:
            posts.set_life(svc, reel, False)  # he changes his mind meanwhile
        return original(prompt, schema, images)

    monkeypatch.setattr(claude, "answer", slow)
    posts.prepare_post(svc, reel)
    life = get(svc, reel).edit["life"]
    assert life["on"] is False and not life.get("photos")


def test_the_heart_knows_the_song(svc, photo, made, claude, tmp_path):
    post_id = posts.create_edit(svc, photo.batch, [photo()])
    track = save_song(tmp_path / "s.wav", song(120, 30)[0])
    posts.set_sound(svc, post_id, SoundSpec("file"), track)
    prepare(svc, post_id)
    posts.set_life(svc, post_id, True)
    prepare(svc, post_id)
    beats = made[-1][0].beats
    assert len(beats) > 10 and np.diff(beats).mean() == pytest.approx(0.5, abs=0.05)


def test_the_final_video_moves_and_rests(tmp_path):
    src = tmp_path / "p.png"
    lines().save(src)
    hair = Stroke(
        "cabello",
        "sway",
        ((0.2, 0.2), (0.5, 0.2), (0.5, 0.6), (0.2, 0.6)),
        (0.35, 0.2),
        (0.35, 0.6),
    )

    def film(life: Life | None) -> list[np.ndarray]:
        out = tmp_path / f"{life is None}.mp4"
        takes = [
            Take(src, "photo", 0.0, 60, framing=WHOLE, life=life, at=at, total=120)
            for at in (0, 60)
        ]
        assert join_takes(takes, out, (270, 480), tmp_path / f"w{life is None}") == 4
        return [
            np.asarray(frame(out, s, tmp_path / "f.png").convert("L")).astype(int)
            for s in (0.0, 1.4, 1.5, 2.4, 3.95)
        ]

    moving, still = film(Life((hair,))), film(None)
    gaps = [abs(a - b)[90:290, 50:140].mean() for a, b in zip(moving, still, strict=True)]
    assert max(gaps[1:4]) > 20
    assert gaps[0] < 3 and gaps[-1] < 8  # it starts and ends as the photo, but for the encoder
    away = [abs(a - b)[330:, 160:].mean() for a, b in zip(moving, still, strict=True)]
    assert max(away) < 1.5  # the rest of the work is the same
