"""Proposals of a batch: asked once, used once, and never over what he did or approved."""

from __future__ import annotations

import threading
from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from bscode_studio.art import plans, posts, runner
from bscode_studio.art.build import load_pieces, needs_song
from bscode_studio.art.intake import ArtError, add_asset, create_batch
from bscode_studio.art.look import Look, Shot
from bscode_studio.art.plans import NeedsConfirm
from bscode_studio.art.posts import SoundSpec
from bscode_studio.art.propose import from_json
from bscode_studio.authoring.base import AuthorError
from bscode_studio.authoring.chain import ChainAuthor
from bscode_studio.db.models import ArtPlan, ArtPost, ArtPublication, SocialPost
from bscode_studio.domain.enums import ArtState, PlanState, Platform, PubStatus
from tests.art_support import clip, texture

pytestmark = pytest.mark.render


def post(kind: str, pieces: list[int], **more) -> dict:
    base = {"kind": kind, "pieces": pieces, "why": "cuenta la obra", "basis": "general"}
    return base | {"caption": f"Obra {pieces[0]}", "hashtags": ["#arte"]} | more


TOGETHER = {
    "title": "Dos publicaciones",
    "posts": [post("edit", [5, 1, 2, 4]), post("carousel", [8, 6, 7])],
    "unused": [{"piece": 3, "why": "casi igual al 2"}],
}
APART = {
    "title": "Un reel, un edit y un carrusel",
    "posts": [post("reel", [1]), post("edit", [2, 3, 4, 5]), post("carousel", [6, 7, 8])],
    "unused": [],
}


class Claude:
    """Shares out the pieces it is shown. ``options`` are for the whole batch."""

    name = "claude"

    def __init__(self) -> None:
        self.options, self.calls, self.asked, self.before = [TOGETHER, APART], 0, [], None

    def answer(self, prompt, schema, images=()):
        self.calls += 1
        self.asked.append(prompt)
        if self.before:
            self.before()
        if self.options is None:
            raise AuthorError("sin cuota")
        shown = schema["properties"]["pieces"]["items"]["properties"]["piece"]["enum"]
        texts = [
            {"piece": n, "caption": f"Pieza {n}", "hashtags": ["#arte"], "alt": f"Alt {n}"}
            for n in shown
        ]
        return {"pieces": texts, "options": self.options}


@pytest.fixture
def claude() -> Claude:
    return Claude()


@pytest.fixture
def svc(make_svc, claude):
    return make_svc(author=ChainAuthor([claude]))


@pytest.fixture
def quick(monkeypatch) -> None:
    def look(svc, assets):
        return Look([b"sheet"], [Shot(n, None, 0, 90) for n, _ in assets])

    monkeypatch.setattr(plans, "batch_look", look)


@pytest.fixture
def mixed(svc, tmp_path) -> str:
    """Five clips and three photos."""
    batch = create_batch(svc, "marca_uno", "Retrato de Ana")
    for _ in range(5):
        add_asset(svc, batch, clip(tmp_path / "v.mp4", 4, tone=None))
    for n in range(3):
        texture(n).save(tmp_path / "p.jpg")
        add_asset(svc, batch, tmp_path / "p.jpg")
    return batch


@pytest.fixture
def ready(svc, mixed, quick) -> str:
    """A proposal that he has not used yet."""
    plan, _ = plans.start_plan(svc, mixed)
    plans.think(svc, plan)
    return plan


@pytest.fixture
def used(svc, ready) -> list[str]:
    """The posts of the first option."""
    return plans.apply_option(svc, ready, 0)


def get(svc, model, key: str):
    with svc.session_factory() as session:
        return session.get(model, key)


def made(svc, batch: str) -> list[ArtPost]:
    with svc.session_factory() as session:
        query = select(ArtPost).where(ArtPost.batch_id == batch).order_by(ArtPost.created_at)
        return list(session.scalars(query))


def numbers(svc, batch: str, post_id: str) -> list[int]:
    """The pieces of a post by their number in the batch."""
    with svc.session_factory() as session:
        order = [a.id for a in plans.batch_assets(session, batch)]
        return [order.index(a.id) + 1 for _, a in load_pieces(session, post_id)]


def state(svc, plan: str, index: int) -> str:
    with svc.session_factory() as session:
        return plans.option_state(session, session.get(ArtPlan, plan), index)


def approve(svc, post_id: str) -> None:
    posts.prepare_post(svc, post_id)
    posts.approve_post(svc, post_id)


# --- asking ------


def test_a_batch_ends_in_posts_with_text_and_order(svc, mixed, claude):
    plan, new = plans.start_plan(svc, mixed, "  junta las de Ana ")
    assert new and get(svc, ArtPlan, plan).state is PlanState.thinking
    plans.think(svc, plan)  # with the real look: every piece is seen
    row = get(svc, ArtPlan, plan)
    assert (row.state, row.source, row.hint) == (PlanState.ready, "claude", "junta las de Ana")
    assert claude.calls == 1 and "junta las de Ana" in claude.asked[0]
    assert "Retrato de Ana" in claude.asked[0]
    options = from_json(row.options)
    assert [o.title for o in options] == [TOGETHER["title"], APART["title"], "Una por pieza"]
    assert made(svc, mixed) == []  # nothing is done until he chooses

    edit, carousel = plans.apply_option(svc, plan, 0)
    assert numbers(svc, mixed, edit) == [5, 1, 2, 4] and numbers(svc, mixed, carousel) == [8, 6, 7]
    one, two = (get(svc, ArtPost, p) for p in (edit, carousel))
    assert (one.format, one.caption, one.hashtags) == ("edit", "Obra 5", ["#arte"])
    assert needs_song(one) and one.state is two.state is ArtState.draft
    assert two.format is None and one.plan_id == two.plan_id == plan
    assert two.scheduled_at is None  # the date is given when he approves
    with svc.session_factory() as session:
        alts = [item.alt_text for item, _ in load_pieces(session, carousel)]
    assert alts == ["Alt 8", "Alt 6", "Alt 7"]
    assert get(svc, ArtPlan, plan).chosen == 0


def test_two_requests_share_one_plan(svc, mixed, quick, claude):
    first = plans.start_plan(svc, mixed)
    assert first[1] and plans.start_plan(svc, mixed, "otra cosa") == (first[0], False)
    plans.think(svc, first[0])
    plans.think(svc, first[0])  # a job repeated by mistake does not ask again
    assert claude.calls == 1
    second, new = plans.start_plan(svc, mixed, "otra cosa")
    assert new and second != first[0]


def test_what_cannot_be_asked(svc, mixed, quick):
    with pytest.raises(ArtError, match="200"):
        plans.start_plan(svc, mixed, "x" * 201)
    with pytest.raises(ArtError, match="Ese lote ya no existe"):
        plans.start_plan(svc, "nada")
    empty = create_batch(svc, "marca_uno")
    with pytest.raises(ArtError, match="No quedan piezas para repartir"):
        plans.start_plan(svc, empty)


def test_without_claude_there_is_one_per_piece_with_empty_texts(svc, mixed, quick, claude):
    claude.options = None
    plan, _ = plans.start_plan(svc, mixed)
    plans.think(svc, plan)
    row = get(svc, ArtPlan, plan)
    (only,) = from_json(row.options)
    assert (row.state, row.source, only.title) == (PlanState.ready, "rules", "Una por pieza")
    ids = plans.apply_option(svc, plan, 0)
    assert len(ids) == 8 and all(get(svc, ArtPost, i).caption == "" for i in ids)


def test_an_unexpected_failure_does_not_leave_it_thinking(svc, mixed, monkeypatch):
    def broken(svc, assets):
        raise RuntimeError("disco")

    monkeypatch.setattr(plans, "batch_look", broken)
    plan, _ = plans.start_plan(svc, mixed)
    with pytest.raises(RuntimeError):
        plans.think(svc, plan)
    row = get(svc, ArtPlan, plan)
    assert (row.state, row.source, len(row.options)) == (PlanState.ready, "rules", 1)


def test_restart_gives_the_button_back(svc, mixed, quick, claude):
    plan, _ = plans.start_plan(svc, mixed)
    runner.recover_art(svc)
    assert get(svc, ArtPlan, plan) is None
    plans.think(svc, plan)  # its job was still in the queue
    assert claude.calls == 0
    again, new = plans.start_plan(svc, mixed)
    plans.think(svc, again)
    assert new and get(svc, ArtPlan, again).state is PlanState.ready
    runner.recover_art(svc)
    assert get(svc, ArtPlan, again) is not None  # only the ones that were thinking


def test_he_can_keep_working_while_claude_thinks(svc, mixed, quick, claude):
    with svc.session_factory() as session:
        first = plans.batch_assets(session, mixed)[0].id
    claude.before = lambda: posts.create_post(svc, mixed, [first])
    plan, _ = plans.start_plan(svc, mixed)
    plans.think(svc, plan)
    assert get(svc, ArtPlan, plan).state is PlanState.ready and len(made(svc, mixed)) == 1
    assert state(svc, plan, 0) == "taken"  # it was shared out with a piece that he used


def test_an_invented_text_is_asked_again_and_then_removed(svc, mixed, quick, claude):
    bad = post("edit", [5, 1, 2, 4], caption="Mira. Acuarela de 30x40.")
    claude.options = [TOGETHER | {"posts": [bad, TOGETHER["posts"][1]]}]
    plan, _ = plans.start_plan(svc, mixed)
    plans.think(svc, plan)
    assert claude.calls == 2 and "acuarela" in claude.asked[1]
    first = from_json(get(svc, ArtPlan, plan).options)[0].posts[0]
    assert (first.caption, first.removed) == ("Mira.", ["acuarela", "30x40"])


def test_his_texts_and_numbers_reach_claude(svc, mixed, quick, claude):
    now = svc.clock()
    other = create_batch(svc, "marca_uno")
    with svc.session_factory() as session:
        for n in range(12):
            social = dict(account_key="marca_uno", published_at=now - timedelta(days=5 + n))
            social |= dict(fetched_at=now, reach=100 + n, saves=1, shares=1)
            session.add(
                SocialPost(
                    network="instagram", external_id=f"m{n}", caption_short=f"Texto {n}", **social
                )
            )
            session.add(
                SocialPost(
                    network="facebook", external_id=f"f{n}", caption_short=f"Texto {n}", **social
                )
            )
            if n < 10:
                mine = ArtPost(batch_id=other, account_key="marca_uno", state=ArtState.approved)
                mine.format = "edit"  # its format is written: it does not need its pieces
                session.add(mine)
                session.flush()
                pub = dict(post_id=mine.id, status=PubStatus.published, scheduled_at=now)
                session.add(ArtPublication(network=Platform.instagram, external_id=f"m{n}", **pub))
        session.add(
            SocialPost(
                network="instagram",
                external_id="x",
                caption_short="De otra cuenta",
                account_key="marca_ia",
                fetched_at=now,
                published_at=now,
            )
        )
        session.commit()
    claimed = [post("edit", [5, 1, 2, 4], basis="data"), TOGETHER["posts"][1]]
    claude.options = [TOGETHER | {"posts": claimed}]
    plan, _ = plans.start_plan(svc, mixed)
    plans.think(svc, plan)
    (asked,) = claude.asked
    assert asked.count("Texto 3") == 1 and "De otra cuenta" not in asked  # once, not per network
    assert "10 publicaciones" in asked and "104" in asked  # median of 100 to 109, rounded
    first = get(svc, ArtPlan, plan).options[0]
    assert first["posts"][0]["basis"] == "data" and first["results"] == 10


# --- using one ------


def test_two_taps_make_the_posts_once(svc, mixed, ready):
    gate, found = threading.Barrier(2), []

    def tap():
        gate.wait()
        found.append(plans.apply_option(svc, ready, 0))

    threads = [threading.Thread(target=tap) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert found[0] == found[1] == plans.apply_option(svc, ready, 0)
    assert [p.id for p in made(svc, mixed)] == found[0]
    assert state(svc, ready, 0) == "used" and state(svc, ready, 1) == "free"


def test_an_option_that_does_not_exist(svc, mixed, ready):
    for index in (-1, 9):
        with pytest.raises(ArtError, match="Esa propuesta ya no existe"):
            plans.apply_option(svc, ready, index)
    with pytest.raises(ArtError, match="Esa propuesta ya no existe"):
        plans.apply_option(svc, "nada", 0)
    thinking, _ = plans.start_plan(svc, mixed)
    with pytest.raises(ArtError, match="Esa propuesta ya no existe"):
        plans.apply_option(svc, thinking, 0)


def test_changing_option_is_free_while_he_changed_nothing(svc, mixed, ready, used):
    posts.prepare_post(svc, used[1])  # the studio worked on them, not him
    ids = plans.apply_option(svc, ready, 1)
    assert [p.id for p in made(svc, mixed)] == ids and len(ids) == 3
    assert not (set(ids) & set(used)) and state(svc, ready, 0) == "free"
    with svc.session_factory() as session:
        folder = posts.post_dir(svc, ArtPost(id=used[1], batch_id=mixed))
        assert session.get(ArtPost, used[1]) is None and not folder.exists()


@pytest.mark.parametrize(
    "change, lost",
    [
        (lambda s, e, c: posts.set_text(s, c, "Mi texto", ["arte"], {}), "el texto"),
        (lambda s, e, c: posts.set_text(s, c, "Obra 8", ["otro"], {}), "el texto"),
        (lambda s, e, c: posts.set_sound(s, e, SoundSpec("none")), "la música"),
        (
            lambda s, e, c: posts.set_plan(s, c, s.clock() + timedelta(days=9), ["instagram"]),
            "fecha",
        ),
        (lambda s, e, c: posts.set_items(s, c, _ids(s, c)[:2]), "las piezas"),
        (
            lambda s, e, c: posts.set_piece(s, c, _ids(s, c)[0], crop=True, facebook_reel=False),
            "recorte",
        ),
    ],
)
def test_changing_option_asks_before_losing_what_he_did(svc, mixed, ready, used, change, lost):
    change(svc, *used)
    before = [p.id for p in made(svc, mixed)]
    with pytest.raises(NeedsConfirm) as raised:
        plans.apply_option(svc, ready, 1)
    (only,) = raised.value.lost
    assert lost in only and ("Carrusel" in only or "Reel editado" in only)
    assert [p.id for p in made(svc, mixed)] == before
    assert len(plans.apply_option(svc, ready, 1, confirm=True)) == 3


def _ids(svc, post_id: str) -> list[str]:
    with svc.session_factory() as session:
        return [a.id for _, a in load_pieces(session, post_id)]


def test_an_approved_post_is_never_touched(svc, mixed, ready, used, claude):
    approve(svc, used[1])
    assert state(svc, ready, 0) == "used" and state(svc, ready, 1) == "taken"
    with pytest.raises(ArtError, match="Ya usaste alguna de estas piezas"):
        plans.apply_option(svc, ready, 1, confirm=True)
    claude.options = [{"title": "Lo que queda", "posts": [post("reel", [3])], "unused": []}]
    plan, _ = plans.start_plan(svc, mixed)
    plans.think(svc, plan)
    row = get(svc, ArtPlan, plan)
    assert row.source == "claude" and len(from_json(row.options)) == 1  # only the free piece
    (new,) = plans.apply_option(svc, plan, 0)
    assert [p.id for p in made(svc, mixed)] == [*used, new]
    assert get(svc, ArtPost, used[1]).state is ArtState.approved


def test_a_piece_used_by_him_takes_the_option_away(svc, mixed, ready, claude):
    with svc.session_factory() as session:
        first = plans.batch_assets(session, mixed)[0].id
    mine = posts.create_post(svc, mixed, [first])
    assert [state(svc, ready, n) for n in range(3)] == ["taken"] * 3
    with pytest.raises(ArtError, match="Ya usaste alguna de estas piezas"):
        plans.apply_option(svc, ready, 0)
    with svc.session_factory() as session:
        assert first not in {a.id for a in plans.open_pieces(session, mixed)}
    assert [p.id for p in made(svc, mixed)] == [mine]


def test_deleted_posts_give_the_option_back(svc, mixed, ready, used):
    posts.delete_post(svc, used[0])
    assert plans.apply_option(svc, ready, 0) == [used[1]]  # what is left of it
    posts.delete_post(svc, used[1])
    assert state(svc, ready, 0) == "free"
    assert len(plans.apply_option(svc, ready, 0)) == 2


def test_a_failure_in_the_middle_leaves_nothing_half_done(svc, mixed, ready, used):
    with svc.session_factory() as session:
        row = session.get(ArtPlan, ready)
        options = [dict(o) for o in row.options]
        options[1] = options[1] | {
            "posts": [*options[1]["posts"], post("edit", [6, 6]) | {"alt": {}, "removed": []}]
        }
        row.options = options
        session.commit()
    with pytest.raises(ArtError):
        plans.apply_option(svc, ready, 1)
    assert [p.id for p in made(svc, mixed)] == used and get(svc, ArtPlan, ready).chosen == 0


# --- dates and approval ------


def test_suggested_dates_skip_taken_days(svc, mixed, ready, used):
    tz = ZoneInfo(svc.settings.timezone)
    first = [d.astimezone(tz) for d in plans.suggested_dates(svc, "marca_uno", 3)]
    assert [d.weekday() for d in first] == [6, 1, 3] and {d.hour for d in first} == {19}
    approve(svc, used[1])  # it takes that sunday
    later = [d.astimezone(tz) for d in plans.suggested_dates(svc, "marca_uno", 3)]
    assert later[:2] == first[1:] and later[2].date() == first[0].date() + timedelta(days=7)


def test_approve_ready_leaves_reels_and_says_what_is_missing(svc, mixed, quick, claude):
    claude.options = [
        {
            "title": "Separadas",
            "posts": [
                *(post("photo", [n]) for n in (6, 7, 8)),
                *(post("reel", [n]) for n in range(1, 6)),
            ],
            "unused": [],
        }
    ]
    plan, _ = plans.start_plan(svc, mixed)
    plans.think(svc, plan)
    ids = plans.apply_option(svc, plan, 0)
    for post_id in (*ids[:3], ids[3]):
        posts.prepare_post(svc, post_id)
    posts.set_text(svc, ids[1], "", [], {})
    count, reasons = plans.approve_ready(svc, mixed)
    assert count == 2 and reasons == ["Foto: Falta el texto de la publicación"]
    states = [get(svc, ArtPost, p).state for p in ids[:4]]
    assert states == [ArtState.approved, ArtState.ready, ArtState.approved, ArtState.ready]
    with svc.session_factory() as session:
        days = [p.scheduled_at for p in session.scalars(select(ArtPublication))]
    assert len(set(days)) == 2  # one day each
