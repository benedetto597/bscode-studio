"""The edited reel in the panel: born in the batch, waits for its song, and shows its cuts."""

from __future__ import annotations

import re

import pytest
from test_art_edit import PLAN, Claude, row
from test_art_panel import batch, make_panel, panel, text  # noqa: F401 - fixtures

from bscode_studio.art import posts
from bscode_studio.art.posts import SoundSpec
from bscode_studio.authoring.chain import ChainAuthor
from bscode_studio.domain.enums import ArtState
from tests.art_support import quick_edits

pytestmark = pytest.mark.render


@pytest.fixture
def claude(panel, monkeypatch) -> Claude:  # noqa: F811
    quick_edits(monkeypatch)
    author = Claude()
    panel.svc.author = ChainAuthor([author])
    return author


@pytest.fixture
def edit(panel, batch, claude) -> str:  # noqa: F811
    return posts.create_edit(panel.svc, batch, [panel.video(batch, 8.0) for _ in range(3)])


@pytest.fixture
def ready(panel, edit) -> str:  # noqa: F811
    posts.set_sound(panel.svc, edit, SoundSpec("none"))
    posts.prepare_post(panel.svc, edit)
    return edit


def cuts(panel, post_id: str) -> list[dict]:  # noqa: F811
    return panel.row(post_id).edit["cuts"]


def part(html: str, name: str) -> str:
    """The section with that id, up to the next one of the editor."""
    return re.split(rf'id="art-(?!{name})[a-z]+"', html.split(f'id="art-{name}"', 1)[1])[0]


def test_marked_pieces_become_an_edit_that_waits_for_its_song(panel, batch, claude):  # noqa: F811
    clips = [panel.video(batch, 8.0) for _ in range(2)]
    other = panel.photo(batch)
    page = panel.get(f"/art/batches/{batch}")
    assert "Hacer un reel editado" in page and page.count("data-video") == 2
    sent = panel.send(f"/art/batches/{batch}/posts", {"asset": clips, "mode": "edit"})
    url = sent.headers["HX-Redirect"]
    assert url.startswith("/art/posts/")
    panel.work()
    page = panel.get(url)
    state = part(page, "state")
    assert "Pon la canción para armar el edit" in state and "every 2s" not in state
    assert "Falta la canción" in state and "Reel editado" in text(page)
    assert "Armar edit" in page and "El del video" not in page
    assert 'name="start"' not in page and 'name="cover"' in page  # a cover, but no trim
    assert "Subir la pieza" not in page and "Quitar la pieza 1" in page  # the cuts have the order
    card = text(panel.get(f"/art/batches/{batch}"))
    assert "Reel editado" in card and "Falta la canción" in card
    assert panel.row(url.rsplit("/", 1)[1]).edit == {}  # nothing is cut before the song
    refused = panel.send(f"/art/batches/{batch}/posts", {"asset": [other], "mode": "edit"}, 422)
    assert "necesita al menos un video" in text(refused.text)


def test_a_batch_of_photos_has_no_edit(panel, batch):  # noqa: F811
    panel.photo(batch)
    assert "Hacer un reel editado" not in panel.get(f"/art/batches/{batch}")


def test_the_song_makes_it_and_the_cuts_arrive_with_the_video(panel, edit):  # noqa: F811
    url = f"/art/posts/{edit}"
    answer = panel.send(f"{url}/sound", {"sound": "none"}).text
    assert "every 2s" in answer and "Estoy armando el edit" in answer
    assert 'id="art-cuts"' not in panel.get(f"{url}/state")  # not yet: nothing to list
    panel.work()
    done = panel.get(f"{url}/state")
    assert "every 2s" not in done and "<video" in done
    assert re.search(
        r'id="art-cuts"[^>]*hx-swap-oob="true"|hx-swap-oob="true"[^>]*id="art-cuts"', done
    )
    assert part(done, "cuts").count("data-cut") == len(PLAN)
    text_saved = panel.send(f"{url}/text", {"caption": "Una obra", "hashtags": ""}).text
    assert 'id="art-cuts"' not in text_saved  # what he is doing with the cuts is not replaced


def test_the_page_lists_the_cuts_with_what_they_show(panel, ready):  # noqa: F811
    page = panel.get(f"/art/posts/{ready}")
    listed = part(page, "cuts")
    flat = text("<p " + listed)
    for words in ("primeros trazos", "el rostro", "obra terminada", "Pieza 2", "2 s", "3 s", "4 s"):
        assert words in flat, words
    assert "cuenta la obra" in flat and "12 s" in flat
    assert re.findall(r'name="cut"[^>]*value="(\d)"', listed) == ["0", "1", "2", "3"]
    assert 'data-step="0.5"' in listed
    assert listed.count('aria-current="true"') == 1
    assert "hx-swap-oob" not in listed
    for word in ("a mano", "manual", "desde la app"):
        assert word not in text(page).lower()


def test_cuts_routes_change_order_version_and_hint(panel, ready, claude):  # noqa: F811
    url, first = f"/art/posts/{ready}", cuts(panel, ready)
    mine = {"version": "1", "cut": ["3", "1", "2"], "seconds": ["3", "3.5", "4"]}
    answer = panel.send(f"{url}/cuts", mine).text
    assert "every 2s" in answer and "<fieldset disabled" in part(answer, "cuts")
    panel.work()
    now = cuts(panel, ready)
    assert [c["asset_id"] for c in now] == [first[n]["asset_id"] for n in (3, 1, 2)]
    assert [c["seconds"] for c in now] == [3, 3.5, 4]

    panel.send(f"{url}/cuts/version", {"n": "1"})
    panel.work()
    assert cuts(panel, ready) == first

    claude.plan = [PLAN[0], row(2, 0, 10, "la mirada"), PLAN[3]]
    panel.send(f"{url}/cuts/again", {"hint": "más la mirada"})
    panel.work()
    assert "más la mirada" in claude.asked and claude.calls == 2
    page = text("<p " + part(panel.get(url), "cuts"))
    assert "la mirada" in page and "más la mirada" in page
    assert panel.row(ready).edit["current"] == 3


def test_bad_changes_are_explained(panel, ready):  # noqa: F811
    url = f"/art/posts/{ready}/cuts"
    for data, reason in (
        ({"version": "1", "cut": ["0"], "seconds": ["2"]}, "entre 8 y 60 segundos"),
        ({"version": "7", "cut": ["0"], "seconds": ["9"]}, "recarga la página"),
        ({"version": "x", "cut": ["0"], "seconds": ["9"]}, "recarga la página"),
        ({"version": "1", "cut": ["0", "1"], "seconds": ["9"]}, "recarga la página"),
        ({"version": "1", "cut": ["a"], "seconds": ["9"]}, "recarga la página"),
        ({"version": "1", "cut": ["0"], "seconds": ["inf"]}, "recarga la página"),
        ({}, "recarga la página"),
    ):
        assert reason in text(panel.send(url, data, 422).text), data
    assert "ya no existe" in text(panel.send(f"{url}/version", {"n": "9"}, 422).text)
    assert "ya no existe" in text(panel.send(f"{url}/version", {"n": "?"}, 422).text)
    assert panel.row(ready).state is ArtState.ready


def test_an_old_tab_cannot_change_an_approved_edit(panel, ready):  # noqa: F811
    posts.set_text(panel.svc, ready, "Una obra", [], {})
    posts.approve_post(panel.svc, ready)
    url, before = f"/art/posts/{ready}/cuts", panel.row(ready).edit
    for path, data in (
        ("", {"version": "1", "cut": ["3", "1", "2"], "seconds": ["3", "3", "4"]}),
        ("/again", {"hint": ""}),
        ("/version", {"n": "1"}),
    ):
        assert "Cambiar" in text(panel.send(url + path, data, 422).text)
    row_now = panel.row(ready)
    assert row_now.state is ArtState.approved and row_now.edit == before
    assert 'id="art-cuts"' not in panel.get(f"/art/posts/{ready}")


def test_the_cover_of_an_edit_is_saved_without_a_trim(panel, ready):  # noqa: F811
    panel.send(f"/art/posts/{ready}/video", {"cover": "0:05"})
    panel.work()
    assert panel.row(ready).cover_second == 5 and panel.row(ready).state is ArtState.ready
    assert 'name="cover"' in panel.get(f"/art/posts/{ready}")


def test_what_the_edit_warns_is_on_the_page(panel, edit, claude):  # noqa: F811
    claude.plan = None
    posts.set_sound(panel.svc, edit, SoundSpec("none"))
    posts.prepare_post(panel.svc, edit)
    page = text(panel.get(f"/art/posts/{edit}"))
    assert "Este edit salió sin Claude" in page
    assert "Pieza 1" in page  # without words, the piece says what it is
