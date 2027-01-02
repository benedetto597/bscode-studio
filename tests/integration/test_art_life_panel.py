"""The button that moves the strokes of a work, in the page of its reel."""

from __future__ import annotations

import html as html_mod
import re

import pytest
from test_art_edit_panel import part
from test_art_life_edit import SIZE, Claude, box, lines, mark
from test_art_panel import batch, make_panel, panel, text  # noqa: F401 - fixtures
from test_art_panel_browser import art, browser, phone, wait_ready  # noqa: F401 - fixtures

from bscode_studio.art import posts
from bscode_studio.art.intake import add_asset, create_batch
from bscode_studio.art.posts import SoundSpec
from bscode_studio.authoring.chain import ChainAuthor
from bscode_studio.db.models import ArtPost
from tests.art_support import quick_edits

pytestmark = pytest.mark.render
TWO = [
    mark("Cabello largo", box(20, 20, 35, 60)),
    mark("humo <suave>", box(36, 20, 50, 60)),
]


def add_photo(svc, lot: str, folder, seed: int = 9) -> str:
    path = folder / "p.png"
    lines(seed, SIZE).save(path)
    return add_asset(svc, lot, path)


def make_reel(svc, lot: str, folder) -> str:
    post_id = posts.create_edit(svc, lot, [add_photo(svc, lot, folder)])
    posts.set_sound(svc, post_id, SoundSpec("none"))
    posts.prepare_post(svc, post_id)
    return post_id


@pytest.fixture
def claude(panel, monkeypatch) -> Claude:  # noqa: F811
    quick_edits(monkeypatch)
    author = Claude()
    author.marks = TWO
    panel.svc.author = ChainAuthor([author])
    return author


@pytest.fixture
def url(panel, batch, claude) -> str:  # noqa: F811
    return f"/art/posts/{make_reel(panel.svc, batch, panel.tmp)}"


def life(panel, url: str) -> dict:  # noqa: F811
    with panel.svc.session_factory() as session:
        return session.get(ArtPost, url.rsplit("/", 1)[1]).edit["life"]


def state(panel, url: str) -> str:  # noqa: F811
    return part(panel.get(url), "state")


def test_one_button_and_it_says_what_moves(panel, url):  # noqa: F811
    before = state(panel, url)
    assert before.count("Mover los trazos") == 1 and "Dejar quieta la obra" not in before
    assert "Ajustar" not in before
    sent = panel.send(f"{url}/life", {"on": "1"}).text
    flat = text(sent)
    assert "Claude está mirando qué puede moverse" in flat and "puedes salir de esta página" in flat
    assert 'hx-trigger="every 2s"' in sent and "Mover los trazos</button>" not in sent
    panel.work()
    after = state(panel, url)
    assert "Se mueven: cabello largo y humo <suave>" in html_mod.unescape(after)
    assert "<suave>" not in after  # the words of Claude are never markup
    assert "Dejar quieta la obra" in after and "Mover los trazos" not in after
    assert "<details" in after and "Ajustar" in after and "<details open" not in after


def test_it_goes_back_to_the_quiet_reel(panel, url, claude):  # noqa: F811
    panel.send(f"{url}/life", {"on": "1"})
    panel.work()
    asked = len(claude.asked)
    waiting = text(panel.send(f"{url}/life", {"on": "0"}).text)
    assert "Estoy armando el reel" in waiting and "qué puede moverse" not in waiting
    panel.work()
    quiet = state(panel, url)
    assert "Mover los trazos" in quiet and "Se mueven" not in quiet and "Ajustar" not in quiet
    waiting = text(panel.send(f"{url}/life", {"on": "1"}).text)
    assert "qué puede moverse" not in waiting  # he already has the marks: nobody is asked
    panel.work()
    assert "Se mueven" in state(panel, url) and len(claude.asked) == asked


def test_he_adjusts_it(panel, url):  # noqa: F811
    panel.send(f"{url}/life", {"on": "1"})
    panel.work()
    page = state(panel, url)
    (one, two) = re.findall(r'name="piece" value="([^"]+)"', page)
    assert page.count('type="checkbox"') == 2 and page.count("checked") == 3  # and «Normal»
    for name in ("Suave", "Normal", "Fuerte"):
        assert name in page
    panel.send(f"{url}/life/adjust", {"strength": "strong", "piece": [two]})
    panel.work()
    page = html_mod.unescape(state(panel, url))
    assert "Se mueven: humo <suave>" in page
    assert life(panel, url)["strength"] == "strong"
    assert re.search(r'value="strong"[^>]*checked', page)
    panel.send(f"{url}/life/adjust", {"strength": "soft", "piece": []})
    panel.work()
    assert "Mover los trazos" in state(panel, url) and life(panel, url)["on"] is False


@pytest.mark.parametrize(
    "data",
    [{"strength": "x", "piece": ["a:0"]}, {"strength": "soft", "piece": ["nope"]}, {}],
)
def test_a_wrong_adjustment_changes_nothing(panel, url, data):  # noqa: F811
    panel.send(f"{url}/life", {"on": "1"})
    panel.work()
    before = life(panel, url)
    panel.send(f"{url}/life/adjust", data, status=422)
    assert life(panel, url) == before


def test_it_says_when_nothing_moves_and_when_claude_is_away(panel, url, claude):  # noqa: F811
    claude.marks = []
    panel.send(f"{url}/life", {"on": "1"})
    panel.work()
    page = state(panel, url)
    assert "Esta obra queda mejor quieta" in page and "Mover los trazos</button>" in page
    claude.marks = None
    panel.send(f"{url}/life", {"on": "1"})
    panel.work()
    page = state(panel, url)
    assert "Claude no respondió: los trazos siguen quietos" in page
    assert "mejor quieta" not in page and "Mover los trazos</button>" in page


def test_only_reels_with_photos_have_the_button(panel, batch, url):  # noqa: F811
    only_video = posts.create_edit(panel.svc, batch, [panel.video(batch, 12.0)])
    posts.set_sound(panel.svc, only_video, SoundSpec("none"))
    posts.prepare_post(panel.svc, only_video)
    photo = panel.post(panel.photo(batch))
    for post_id in (only_video, photo):
        assert "Mover los trazos" not in panel.get(f"/art/posts/{post_id}")
        panel.send(f"/art/posts/{post_id}/life", {"on": "1"}, status=422)


@pytest.mark.browser
@pytest.mark.parametrize("width", [320, 360])
def test_it_works_on_a_phone(art, phone, tmp_path, monkeypatch, width):  # noqa: F811
    base, svc = art
    quick_edits(monkeypatch)
    author = Claude()
    author.marks = [mark("Mechón larguísimo que cae por el hombro", box(20, 20, 35, 60)), TWO[1]]
    svc.author = ChainAuthor([author])
    phone.set_viewport_size({"width": width, "height": 780})
    post_id = make_reel(svc, create_batch(svc, "marca_uno"), tmp_path)
    phone.goto(f"{base}/art/posts/{post_id}")
    button = phone.get_by_role("button", name="Mover los trazos")
    assert button.bounding_box()["height"] >= 44
    button.press("Enter")
    phone.get_by_text("Se mueven:").wait_for()
    wait_ready(phone)
    fold = phone.locator("#art-state summary", has_text="Ajustar")
    assert not phone.get_by_role("button", name="Aplicar ajustes").is_visible()
    fold.press("Enter")
    phone.get_by_label("humo").uncheck()
    phone.get_by_label("Suave", exact=True).check()
    assert phone.evaluate("() => document.documentElement.scrollWidth") <= width
    for row in phone.locator("#art-state .art-life label").all():
        assert row.bounding_box()["height"] >= 44
    phone.screenshot(path=str(tmp_path / f"life-{width}.png"), full_page=True)
    phone.get_by_role("button", name="Aplicar ajustes").press("Enter")
    moving = "Se mueven: mechón larguísimo que cae por el hombro"
    phone.get_by_text(moving, exact=True).wait_for()
    wait_ready(phone)
    phone.get_by_role("button", name="Dejar quieta la obra").press("Enter")
    phone.get_by_role("button", name="Mover los trazos").wait_for()
