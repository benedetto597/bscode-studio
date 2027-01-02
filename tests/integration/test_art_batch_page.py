"""The page of a batch: short, in order, and with one thing to decide at a time."""

from __future__ import annotations

import re

import pytest
from PIL import Image
from sqlalchemy import select
from test_art_panel import SUNDAY, batch, make_panel, panel, part, text  # noqa: F401 - fixtures
from test_art_panel_browser import (  # noqa: F401 - fixtures
    art,
    fill_batch,
    phone,
    pieces,
    proposals,
)
from test_art_plans import post
from test_panel_behavior import browser  # noqa: F401 - fixture

from bscode_studio.art import plans, posts
from bscode_studio.db.models import ArtPost, ArtPublication
from bscode_studio.domain.enums import ArtState
from tests.art_support import quick_edits, saved_plan

pytestmark = pytest.mark.render
LINK = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


def option(title: str, *made: dict, **more) -> dict:
    made = [p | {"alt": {}, "removed": []} for p in made]
    return {"title": title, "recommended": False, "posts": made, "unused": {}, "results": 0} | more


@pytest.fixture
def lot(panel, batch) -> str:  # noqa: F811
    """Two clips and three photos with a proposal that he has not used."""
    for _ in range(2):
        panel.video(batch, 5.0)
    for _ in range(3):
        panel.photo(batch)
    first = option(
        "Un edit y un carrusel",
        post("edit", [1, 2], caption="El proceso"),
        post("carousel", [3, 4], caption="La obra"),
        recommended=True,
        unused={"5": "se ve casi igual que la 4"},
    )
    second = option("Todo junto", post("carousel", [3, 4, 5], caption="Las tres"))
    saved_plan(panel.svc, batch, [first, second])
    return batch


def use(panel, batch: str, index: int = 0) -> list[ArtPost]:  # noqa: F811
    with panel.svc.session_factory() as s:
        plan = s.scalar(select(plans.ArtPlan.id).where(plans.ArtPlan.batch_id == batch))
    panel.send(f"/art/plans/{plan}/use", {"option": str(index)})
    with panel.svc.session_factory() as s:
        query = select(ArtPost).where(ArtPost.batch_id == batch).order_by(ArtPost.created_at)
        return list(s.scalars(query))


def details(html: str) -> dict[str, str]:
    """What each folded part has inside, by its summary."""
    found = {}
    for start in re.finditer(r"<details[^>]*>", html):
        assert " open" not in start.group(0), start.group(0)
        depth, end = 0, len(html)
        for tag in re.finditer(r"<(/?)details\b", html[start.start() :]):
            depth += -1 if tag.group(1) else 1
            if depth == 0:
                end = start.start() + tag.start()
                break
        inside = html[start.end() : end]
        summary, _, body = inside.partition("</summary>")
        found.setdefault(text(summary), body)
    return found


# --- before choosing ------


def test_the_page_asks_one_thing_and_folds_the_rest(panel, lot):  # noqa: F811
    page = panel.get(f"/art/batches/{lot}")
    assert text(re.search(r"<h1.*?</h1>", page, re.DOTALL).group(0)) == "retrato, acuarela 23x30"
    flat = text(page)
    assert "¿Cómo la publicamos?" in flat and "5 piezas" in flat
    order = ['id="art-proposals"', 'id="art-free"', 'id="art-upload"', f"{lot}/delete"]
    places = [page.index(mark) for mark in order]
    assert places == sorted(places)
    folded = details(page)
    assert 'name="hint"' in folded["Pedir otra propuesta"]
    assert 'id="art-free"' in folded["Armarla yo 5 piezas"]
    assert 'id="art-upload"' in folded["Añadir piezas caben 15 más"]


def test_each_option_holds_its_own_posts(panel, lot):  # noqa: F811
    html = part(panel.get(f"/art/batches/{lot}"), "art-proposals")
    marks = ["Un edit y un carrusel", ">El proceso<", ">La obra<", "Todo junto", ">Las tres<"]
    places = [html.index(mark) for mark in marks]
    assert places == sorted(places)
    assert "No uso la pieza 5: se ve casi igual que la 4" in text(html)
    more = details(html)["Ver todo"]
    assert "Por qué: cuenta la obra" in text(more) and "Basado en: criterio general" in text(more)
    assert more.count("/thumb") == 2
    outside = text(re.sub(r"<details.*?</details>", "", html, flags=re.DOTALL))
    assert "Por qué" not in outside and "Basado en" not in outside


def test_while_it_thinks_there_is_no_other_proposal_to_ask(panel, batch):  # noqa: F811
    panel.photo(batch)
    plans.start_plan(panel.svc, batch)
    page = panel.get(f"/art/batches/{batch}")
    assert "Pedir otra propuesta" not in page and "Armarla yo" in page


# --- his posts ------


def test_his_posts_come_first_and_say_what_is_missing(panel, lot):  # noqa: F811
    edit, carousel = use(panel, lot)
    page = panel.get(f"/art/batches/{lot}")
    html = part(page, "art-posts")
    assert "Tus publicaciones" in text(html)
    assert page.index('id="art-posts"') < page.index('id="art-proposals"')
    folded = details(page)
    assert "Un edit y un carrusel" in folded["Cambiar de propuesta"]
    assert 'id="art-free"' in folded["Piezas sin usar 1"]
    first, second = (part(html, f"art-card-{p.id}") for p in (edit, carousel))
    assert "Reel editado" in text(first) and "El proceso" in text(first) and "#arte" in text(first)
    assert SUNDAY in text(first) and "mar 1 dic, 19:00" in text(second)
    assert 'name="sound_link"' in first and "every 2s" not in first  # it waits for his song
    assert "every 2s" in second and f"/art/posts/{carousel.id}/card" in second
    assert 'name="sound_link"' not in second
    panel.work()
    answer = panel.get(f"/art/posts/{carousel.id}/card")
    card = part(answer, f"art-card-{carousel.id}")
    assert "Lista para aprobar" in text(card) and "every 2s" not in card
    bar = answer.replace(card, "")
    assert 'id="art-approve-bar"' in bar and "hx-swap-oob" in bar
    assert "Aprobar la lista" in text(bar) and SUNDAY in bar
    assert "hx-swap-oob" not in panel.get(f"/art/batches/{lot}")


def test_the_song_is_given_in_the_card(panel, lot):  # noqa: F811
    edit, _ = use(panel, lot)
    url = f"/art/posts/{edit.id}"
    answer = panel.send(f"{url}/card", {"sound_link": LINK, "sound_start": "0:12"}).text
    card = part(answer, f"art-card-{edit.id}")
    assert "every 2s" in card and "Armando" in text(card)
    saved = panel.row(edit.id).sound
    assert (saved["kind"], saved["link"]) == ("link", LINK)
    assert panel.row(edit.id).state is ArtState.draft
    panel.send(f"{url}/card", {"sound_link": ""}, 422)


def test_a_reel_is_heard_before_it_is_approved(panel, batch):  # noqa: F811
    reel = panel.post(panel.video(batch))
    posts.set_text(panel.svc, reel, "Una obra", [], {})
    html = part(panel.get(f"/art/batches/{batch}"), "art-posts")
    card = part(html, f"art-card-{reel}")
    assert "Ver y aprobar" in text(card) and f'href="/art/posts/{reel}"' in card
    assert "Aprobar la lista" not in html


def test_an_approved_post_says_when_it_goes_out(panel, batch):  # noqa: F811
    photo = panel.post(panel.photo(batch))
    posts.set_text(panel.svc, photo, "Una obra", [], {})
    url = f"/art/batches/{batch}"
    assert "Aprobar la lista" in panel.get(url)
    answer = panel.send(f"{url}/approve-ready").text
    card = part(answer, f"art-card-{photo}")
    assert "Programada" in text(card) and SUNDAY in text(card)
    assert "Aprobé 1 publicación" in text(answer) and "Aprobar la lista" not in answer


def test_the_rhythm_is_folded_and_says_what_it_is(panel):  # noqa: F811
    folded = details(panel.get("/art/marca_uno"))
    assert 'id="art-rhythm"' in folded["Ritmo mar, jue y dom, 19:00"]


# --- on the phone ------

HEIGHT = "() => document.documentElement.scrollHeight"
WIDER = "() => document.documentElement.scrollWidth - innerWidth"
LONG_TAGS = [
    "#arte",
    "#artista",
    "#ilustracionbotanica",
    "#acuarelasobrepapel",
    "#artistsoninstagram",
]
LINES = """() => [...document.querySelectorAll('.art-clamp')]
  .filter(e => e.checkVisibility())
  .map(e => Math.round(e.clientHeight / parseFloat(getComputedStyle(e).lineHeight)))"""


@pytest.mark.browser
def test_a_batch_fits_in_two_screens(art, phone, pieces, tmp_path):  # noqa: F811
    base, svc = art
    lot, _ = fill_batch(svc, [*pieces, *pieces], tmp_path)
    options = proposals()
    for made in (p for o in options for p in o["posts"]):
        made["hashtags"] = LONG_TAGS
    saved_plan(svc, lot, options)
    phone.goto(f"{base}/art/batches/{lot}")
    phone.wait_for_load_state("networkidle")
    assert phone.evaluate(WIDER) <= 0  # five real hashtags do not push the card out
    assert phone.evaluate(HEIGHT) <= 1400  # it was 2900
    lines = phone.evaluate(LINES)
    assert lines and max(lines) <= 2
    radios = phone.locator("#art-proposals input[type=radio]")
    panels = phone.locator("#art-proposals .art-prop-panel")
    assert [p.is_visible() for p in panels.all()] == [True, False]
    radios.nth(1).check()
    assert [p.is_visible() for p in panels.all()] == [False, True]
    box = phone.get_by_role("button", name="Usar esta propuesta").bounding_box()
    assert box["height"] >= 44


@pytest.mark.browser
def test_what_he_types_in_a_card_survives_the_others(art, phone, pieces, tmp_path, monkeypatch):  # noqa: F811
    base, svc = art
    quick_edits(monkeypatch)
    lot, ids = fill_batch(svc, [*pieces, *pieces], tmp_path)
    edit = posts.create_edit(svc, lot, [ids[1], ids[2], ids[5]])
    photo = posts.create_post(svc, lot, [ids[0]])
    posts.set_text(svc, photo, "Una obra", [], {})
    phone.goto(f"{base}/art/batches/{lot}")
    song = phone.locator(f"#art-card-{edit} input[name=sound_link]")
    song.fill("https://youtu.be/a")
    posts.prepare_post(svc, photo)
    phone.locator("#art-approve-bar").get_by_role("button", name="Aprobar la lista").wait_for()
    phone.locator(f"#art-card-{photo}").get_by_text("Lista para aprobar").wait_for()
    assert song.input_value() == "https://youtu.be/a"


@pytest.mark.browser
def test_from_the_photos_to_programmed_in_four_taps(art, phone, tmp_path):  # noqa: F811
    """Upload, use, approve, yes."""
    base, svc = art
    files = []
    for n, color in enumerate(("#a33", "#3a3")):
        files.append(str(tmp_path / f"{n}.png"))
        image = Image.new("RGB", (640, 480), color)
        image.paste("white", (40 + 200 * n, 60, 240 + 200 * n, 300))
        image.save(files[-1])
    phone.goto(f"{base}/art/marca_uno")
    phone.get_by_label("Nota").fill("Retrato de Ana")
    phone.locator("#art-upload input[type=file]").set_input_files(files)
    phone.get_by_role("button", name="Subir lote").click()
    phone.wait_for_url("**/art/batches/*")
    phone.get_by_role("button", name="Usar esta propuesta").click()
    approve = phone.locator("#art-approve-bar").get_by_role("button")
    phone.get_by_role("button", name="Aprobar las listas (2)").wait_for()  # without reloading
    approve.click()
    phone.locator("#confirm-dialog [data-confirm-ok]").click()
    phone.get_by_text("Aprobé 2 publicaciones").wait_for()
    with svc.session_factory() as s:
        assert {p.state for p in s.scalars(select(ArtPost))} == {ArtState.approved}
        assert len(list(s.scalars(select(ArtPublication)))) == 4
    assert phone.evaluate("window.__csp") == []
