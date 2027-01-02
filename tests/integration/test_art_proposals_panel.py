"""Proposals in the batch page: asked, read, used, and never in the way of the rest."""

from __future__ import annotations

import json
import re

import pytest
from sqlalchemy import select
from test_art_panel import (  # noqa: F401 - fixtures
    SUNDAY,
    batch,
    make_panel,
    panel,
    part,
    text,
)
from test_art_plans import APART, TOGETHER, Claude, post, quick  # noqa: F401 - fixtures

from bscode_studio.art import posts
from bscode_studio.art.intake import batch_assets, create_batch
from bscode_studio.authoring.chain import ChainAuthor
from bscode_studio.db.models import ArtPlan, ArtPost
from bscode_studio.domain.enums import ArtState
from tests.art_support import saved_plan

pytestmark = pytest.mark.render
USE = "Usar esta propuesta"


@pytest.fixture
def claude(panel, quick) -> Claude:  # noqa: F811
    author = Claude()
    panel.svc.author = ChainAuthor([author])
    return author


@pytest.fixture
def full(panel, batch, claude) -> str:  # noqa: F811
    """Five clips and three photos."""
    for _ in range(5):
        panel.video(batch, 4.0)
    for _ in range(3):
        panel.photo(batch)
    return batch


@pytest.fixture
def ready(panel, full) -> str:  # noqa: F811
    """A proposal that he has not used yet."""
    return ask(panel, full)


def ask(panel, batch: str, hint: str = "") -> str:  # noqa: F811
    panel.send(f"/art/batches/{batch}/proposals", {"hint": hint})
    panel.work()
    return plans(panel, batch)[-1].id


def plans(panel, batch: str) -> list[ArtPlan]:  # noqa: F811
    with panel.svc.session_factory() as s:
        query = select(ArtPlan).where(ArtPlan.batch_id == batch).order_by(ArtPlan.created_at)
        return list(s.scalars(query))


def made(panel, batch: str) -> list[ArtPost]:  # noqa: F811
    with panel.svc.session_factory() as s:
        query = select(ArtPost).where(ArtPost.batch_id == batch).order_by(ArtPost.created_at)
        return list(s.scalars(query))


def section(panel, batch: str) -> str:  # noqa: F811
    return part(panel.get(f"/art/batches/{batch}"), "art-proposals")


def radios(html: str) -> list[str]:
    return re.findall(r'<input[^>]*type="radio"[^>]*>', html)


# --- asking ------


def test_a_batch_offers_to_propose_and_thinking_keeps_the_other_ways_open(panel, full, claude):  # noqa: F811
    url = f"/art/batches/{full}"
    first = section(panel, full)
    assert "Proponer publicaciones" in first and 'name="hint"' in first and not radios(first)
    answer = panel.send(f"{url}/proposals", {"hint": "junta las de Ana"}).text
    panel.send(f"{url}/proposals", {"hint": "otra vez"})  # a second tap
    assert len(plans(panel, full)) == 1
    page = panel.get(url)
    for html in (answer, part(page, "art-proposals"), panel.get(f"{url}/proposals")):
        assert "Estoy mirando tus piezas. Puedes salir; aquí quedará la propuesta" in text(html)
        assert "every 2s" in html and f"{url}/proposals" in html
    assert "Una por pieza" in page and "Juntar en una publicación" in page
    panel.work()
    done = panel.get(f"{url}/proposals")
    assert len(radios(done)) == 3 and "every 2s" not in done
    assert claude.calls == 1 and "junta las de Ana" in claude.asked[0]


def test_asking_says_what_is_wrong(panel, batch, claude):  # noqa: F811
    url = f"/art/batches/{batch}/proposals"
    assert "No quedan piezas para repartir" in text(panel.send(url, {}, 422).text)
    assert section(panel, batch) == ""  # nothing to share out, nothing to offer
    panel.photo(batch)
    assert "200 caracteres" in text(panel.send(url, {"hint": "x" * 201}, 422).text)
    panel.get("/art/batches/nada/proposals", 404)


# --- reading ------


def test_the_batch_shows_options_reasons_dates_and_unused(panel, full, ready):  # noqa: F811
    html = section(panel, full)
    flat = text(html)
    for words in (
        *(TOGETHER["title"], APART["title"], "Una por pieza"),
        *("Reel editado", "Carrusel de 3", "Falta la canción", "Obra 5", "#arte"),
        *("Por qué: cuenta la obra", "Basado en: criterio general", SUNDAY, "mar 1 dic, 19:00"),
        *("No uso la pieza 3: casi igual al 2", USE),
    ):
        assert words in flat, words
    assert flat.count("Recomendada") == 1 and html.count("/thumb") >= 8 + 8 + 8
    found = radios(html)
    assert [re.search(r'value="(\d)"', r).group(1) for r in found] == ["0", "1", "2"]
    assert [" checked" in r for r in found] == [True, False, False]
    assert "Tu nota no dice" not in flat  # it says «acuarela 23x30»
    for word in ("a mano", "manual", "desde la app"):
        assert word not in text(panel.get(f"/art/batches/{full}")).lower()


def test_it_says_what_it_did_not_know_and_what_it_removed(panel, claude):  # noqa: F811
    plain = create_batch(panel.svc, "marca_uno", "Retrato de Ana")
    panel.video(plain, 4.0)
    panel.photo(plain)
    bad = post("photo", [2], caption="Mira. Acuarela de 30x40.")
    claude.options = [{"title": "Dos", "posts": [bad, post("reel", [1])], "unused": []}]
    ask(panel, plain)
    flat = text(section(panel, plain))
    assert "Tu nota no dice la técnica ni las medidas: los textos no las mencionan" in flat
    assert "Quité una frase que mencionaba: acuarela" in flat and "30x40" in flat


def test_reasons_from_his_data_say_how_many_posts(panel, full):  # noqa: F811
    mine = post("edit", [1, 2, 3], basis="data", alt={}, removed=[])
    other = post("photo", [6], alt={}, removed=[])
    option = {"title": "Con datos", "recommended": True, "posts": [mine, other], "unused": {}}
    saved_plan(panel.svc, full, [option | {"results": 12}])
    flat = text(section(panel, full))
    assert "Basado en: tus datos (12 publicaciones)" in flat
    assert "Basado en: criterio general" in flat


def test_the_batch_works_without_claude(panel, full, claude):  # noqa: F811
    claude.options = None
    plan = ask(panel, full)
    html = section(panel, full)
    assert len(radios(html)) == 1
    assert "Claude no respondió: solo puedo proponerte una por pieza" in text(html)
    panel.send(f"/art/plans/{plan}/use", {"option": "0"})
    assert len(made(panel, full)) == 8


def test_a_failure_later_keeps_the_last_good_proposal(panel, full, ready, claude):  # noqa: F811
    claude.options = None
    ask(panel, full, "otra")
    html = section(panel, full)
    assert TOGETHER["title"] in text(html) and len(radios(html)) == 3
    assert f"/art/plans/{ready}/use" in html
    assert "Claude no respondió: te dejo la propuesta anterior" in text(html)


# --- using one ------


def test_using_one_makes_the_posts_and_prepares_them(panel, full, ready):  # noqa: F811
    url = f"/art/plans/{ready}/use"
    assert panel.send(url, {"option": "0"}).headers["HX-Refresh"] == "true"
    panel.send(url, {"option": "0"})  # a second tap
    panel.work()
    edit, carousel = made(panel, full)
    assert edit.state is ArtState.draft and carousel.state is ArtState.ready
    page = panel.get(f"/art/batches/{full}")
    html = part(page, "art-proposals")
    assert page.index('id="art-posts"') < page.index('id="art-proposals"')  # now it is his work
    assert "Cambiar de propuesta" in text(html) and text(html).count("En uso") == 1
    assert "Falta la canción" in text(part(page, "art-posts"))


def test_losing_changes_asks_first(panel, full, ready):  # noqa: F811
    url = f"/art/plans/{ready}/use"
    panel.send(url, {"option": "0"})
    panel.work()
    before = [p.id for p in made(panel, full)]
    posts.set_text(panel.svc, before[1], "Mi texto", [], {})
    answer = panel.send(url, {"option": "1"}, 409)
    message = json.loads(answer.headers["HX-Trigger"])["art-confirm"]
    assert "Carrusel de 3: el texto" in message and message.endswith("¿Cambiar de propuesta?")
    assert [p.id for p in made(panel, full)] == before
    panel.send(url, {"option": "1", "confirm": "1"})
    assert len(made(panel, full)) == 3


def test_an_option_with_pieces_that_he_used_cannot_be_chosen(panel, full, ready):  # noqa: F811
    with panel.svc.session_factory() as s:
        first = batch_assets(s, full)[0].id
    posts.create_post(panel.svc, full, [first])
    html = section(panel, full)
    assert all(" disabled" in r for r in radios(html)) and len(radios(html)) == 3
    assert "Ya usaste alguna de estas piezas" in text(html) and USE not in text(html)
    assert 'name="hint"' in html  # he can ask for another one
    refused = panel.send(f"/art/plans/{ready}/use", {"option": "0"}, 422)
    assert "Ya usaste alguna de estas piezas" in text(refused.text)


def test_an_option_that_does_not_exist(panel, full, ready):  # noqa: F811
    for option in ("9", "-1", "x", ""):
        refused = panel.send(f"/art/plans/{ready}/use", {"option": option}, 422)
        assert "Esa propuesta ya no existe" in text(refused.text)
    panel.send("/art/plans/nada/use", {"option": "0"}, 404)


# --- approving the ready ones ------


def test_the_ready_ones_are_approved_together(panel, batch, claude):  # noqa: F811
    ids = [panel.post(panel.photo(batch)) for _ in range(3)]
    for post_id in ids[:2]:
        posts.set_text(panel.svc, post_id, "Una obra", [], {})
    url = f"/art/batches/{batch}"
    html = part(panel.get(url), "art-posts")
    assert "Aprobar las listas (2)" in text(html)  # the one without text is not ready yet
    confirm = re.search(r'data-confirm="([^"]+)"', html).group(1)
    assert "¿Aprobar 2 publicaciones?" in confirm
    assert SUNDAY in confirm and "mar 1 dic, 19:00" in confirm
    answer = text(panel.send(f"{url}/approve-ready").text)
    assert "Aprobé 2 publicaciones" in answer
    assert "Foto: Falta el texto de la publicación" in answer
    states = [panel.row(p).state for p in ids]
    assert states == [ArtState.approved, ArtState.approved, ArtState.ready]
    assert "Aprobar las listas" not in panel.get(url)


def test_a_reel_is_not_counted_with_the_ready_ones(panel, batch):  # noqa: F811
    posts.set_text(panel.svc, panel.post(panel.photo(batch)), "Una obra", [], {})
    reel = panel.post(panel.video(batch))  # a reel is approved after hearing it
    posts.set_text(panel.svc, reel, "El proceso", [], {})
    html = text(panel.get(f"/art/batches/{batch}"))
    assert "Aprobar la lista" in html and "Aprobar las listas" not in html
