"""Photos with a camera in the panel: how they are asked for, named, listed and seen."""

from __future__ import annotations

import html as html_mod
import io
import re

import pytest
from PIL import Image
from test_art_camera_edit import GOOD, Claude, row
from test_art_edit_panel import part
from test_art_panel import batch, make_panel, panel, text  # noqa: F401 - fixtures
from test_art_panel_browser import art, browser, phone, wait_ready  # noqa: F401 - fixtures

from bscode_studio.art import posts
from bscode_studio.art.intake import add_asset, create_batch
from bscode_studio.art.posts import SoundSpec
from bscode_studio.authoring.chain import ChainAuthor
from tests.art_support import BLUE, RED, clip, close, quick_edits, saved_plan, texture

pytestmark = pytest.mark.render
BIG = (1500, 2000)
FRAME = re.compile(r'src="(/art/assets/[^"]+/frame[^"]*)"')


@pytest.fixture
def claude(panel, monkeypatch) -> Claude:  # noqa: F811
    quick_edits(monkeypatch)
    author = Claude()
    panel.svc.author = ChainAuthor([author])
    return author


@pytest.fixture
def ready(panel, batch, claude) -> str:  # noqa: F811
    post_id = posts.create_edit(panel.svc, batch, [panel.photo(batch, BIG)])
    posts.set_sound(panel.svc, post_id, SoundSpec("none"))
    posts.prepare_post(panel.svc, post_id)
    return post_id


def picture(panel, url: str) -> Image.Image:  # noqa: F811
    answer = panel.http.get(html_mod.unescape(url))
    assert answer.status_code == 200 and answer.headers["content-type"] == "image/jpeg"
    return Image.open(io.BytesIO(answer.content)).convert("RGB")


def test_marked_photos_become_a_reel_that_moves(panel, batch, claude):  # noqa: F811
    ids = [panel.photo(batch, BIG) for _ in range(2)]
    page = panel.get(f"/art/batches/{batch}")
    assert "Hacer un reel con movimiento" in page and "Hacer un reel editado" not in page
    sent = panel.send(f"/art/batches/{batch}/posts", {"asset": ids, "mode": "edit"})
    url = sent.headers["HX-Redirect"]
    panel.work()
    page = panel.get(url)
    flat = text(page)
    assert "Foto con movimiento" in flat and "Reel editado" not in flat
    assert "Pon la canción para armar el reel" in part(page, "state") and "Armar reel" in page
    card = text(panel.get(f"/art/batches/{batch}"))
    assert "Foto con movimiento" in card and "Falta la canción" in card
    answer = text(panel.send(f"{url}/sound", {"sound": "none"}).text)
    assert "Estoy armando el reel" in answer and "el edit" not in answer


def test_with_clips_it_is_still_an_edit(panel, batch, claude):  # noqa: F811
    panel.video(batch, 8.0)
    panel.photo(batch, BIG)
    page = panel.get(f"/art/batches/{batch}")
    assert "Hacer un reel con movimiento" in page and "Hacer un reel editado" in page


def test_only_clips_have_no_camera(panel, batch, claude):  # noqa: F811
    panel.video(batch, 8.0)
    assert "Hacer un reel con movimiento" not in panel.get(f"/art/batches/{batch}")


def test_each_cut_says_how_it_looks_at_the_work(panel, ready):  # noqa: F811
    listed = part(panel.get(f"/art/posts/{ready}"), "cuts")
    rows = listed.split("data-cut ")[1:]
    assert len(rows) == len(GOOD)
    names = ("Obra completa", "Detalle", "Recorrido", "Obra completa")
    limits = (("1", "4"), ("0.8", "2.5"), ("2", "5"), ("1", "4"))
    for one, name, (low, high), frames in zip(rows, names, limits, (1, 1, 2, 1), strict=True):
        assert one.count(name) == 1 and "pieza 1" not in one.lower()  # there is only one
        assert f'data-min="{low}"' in one and f'data-max="{high}"' in one
        assert len(FRAME.findall(one)) == frames
        for url in FRAME.findall(one):
            width, height = picture(panel, url).size
            assert width / height == pytest.approx(9 / 16, abs=0.01) and width <= 400


def test_the_camera_decides_so_photos_have_no_crop(panel, batch, ready, claude):  # noqa: F811
    page = panel.get(f"/art/posts/{ready}")
    assert 'name="crop"' not in page and "Recortar" not in page
    mixed = posts.create_edit(panel.svc, batch, [panel.video(batch, 9.0), panel.photo(batch, BIG)])
    page = panel.get(f"/art/posts/{mixed}")
    assert page.count('name="crop"') == 1 and "sin marcar «Recortar»" in page  # only its clip


def test_the_picture_of_a_cut_is_what_will_be_seen(panel, batch, claude):  # noqa: F811
    image = Image.new("RGB", BIG, RED)
    image.paste(Image.new("RGB", (750, 2000), BLUE), (750, 0))
    for box, seed in (((100, 200, 600, 1700), 1), ((900, 200, 1400, 1700), 2)):  # something to see
        spots = (
            texture(seed, (box[2] - box[0], box[3] - box[1]))
            .convert("L")
            .point(lambda v: 40 if v > 150 else 0)
        )
        flat = Image.new("RGB", spots.size, "white")
        image.paste(flat, box[:2], spots)
    path = panel.tmp / "half.png"
    image.save(path)
    left, right = {"x": 24, "y": 50, "width": 48}, {"x": 76, "y": 50, "width": 48}
    claude.plan = [row(), row("detail", 6, [right]), row("travel", 12, [left, right]), row()]
    post_id = posts.create_edit(panel.svc, batch, [add_asset(panel.svc, batch, path)])
    posts.set_sound(panel.svc, post_id, SoundSpec("none"))
    posts.prepare_post(panel.svc, post_id)
    rows = part(panel.get(f"/art/posts/{post_id}"), "cuts").split("data-cut ")[1:]
    (whole,), (detail,) = (FRAME.findall(rows[n]) for n in (0, 1))
    seen = picture(panel, whole)
    w, h = seen.size
    assert not close(seen.getpixel((w // 2, 3)), (0xF7, 0xF3, 0xEA), 12)  # no margins
    assert seen.getpixel((3, h // 2))[0] > 180 and seen.getpixel((w - 4, h // 2))[2] > 120
    near = picture(panel, detail)
    for x in (4, near.width - 5):
        pixel = near.getpixel((x, near.height // 2))
        assert pixel[2] > pixel[0]  # only the blue half


def test_the_table_is_not_in_the_pictures(panel, batch, claude):  # noqa: F811
    image = Image.new("RGB", BIG, RED)
    image.paste(Image.new("RGB", (1100, 1300), (225, 232, 240)), (200, 300))
    for n in range(8):  # a drawing of blue stripes
        image.paste(Image.new("RGB", (700, 50), BLUE), (400, 500 + n * 107))
    path = panel.tmp / "table.png"
    image.save(path)
    drawn = {"left": 26, "top": 25, "right": 74, "bottom": 65}
    paper = {"left": 14, "top": 16, "right": 86, "bottom": 79}
    claude.works = [{"piece": 1, "work": drawn, "clean": paper}]
    up, down = {"x": 38, "y": 35, "width": 31}, {"x": 62, "y": 55, "width": 31}
    claude.plan = [row(), row("detail", 5, [up]), row("travel", 9, [down, up]), row()]
    post_id = posts.create_edit(panel.svc, batch, [add_asset(panel.svc, batch, path)])
    posts.set_sound(panel.svc, post_id, SoundSpec("none"))
    posts.prepare_post(panel.svc, post_id)
    urls = FRAME.findall(part(panel.get(f"/art/posts/{post_id}"), "cuts"))
    assert len(urls) == 5
    for url in urls:
        shown = picture(panel, url)
        for spot in ((1, 1), (shown.width - 2, 1), (1, shown.height - 2), (shown.width // 2, 9)):
            red, _, blue = shown.getpixel(spot)
            assert blue > red - 10, url  # paper or drawing, no margins and no table


def test_strange_frames_are_refused(panel, batch, ready):  # noqa: F811
    asset = panel.items(ready)[0]
    for query in ("x=2&y=0.5&w=0.5", "x=nan&y=0.5&w=0.5", "x=0.5&y=0.5&w=0", "x=a&y=0&w=1"):
        panel.get(f"/art/assets/{asset}/frame?{query}", 404)
    panel.get(f"/art/assets/{asset}/frame?x=0.5", 404)
    for scene in ("", "a", "0,0,1", "0,0,1,1,0,0,1,nan", "0.5,0,0.5,1,0,0,1,1", "0,0,2,1,0,0,1,1"):
        panel.get(f"/art/assets/{asset}/frame?scene={scene}", 404)
    video = panel.video(batch, 3.0)
    panel.get(f"/art/assets/{video}/frame", 404)
    assert (
        panel.http.get(f"/art/assets/{asset}/frame").headers["cache-control"].startswith("private")
    )


def test_cuts_of_photos_are_changed_like_the_others(panel, ready):  # noqa: F811
    data = {"version": "1", "cut": ["2", "3"], "seconds": ["4.5", "4"]}
    panel.send(f"/art/posts/{ready}/cuts", data)
    panel.work()
    listed = part(panel.get(f"/art/posts/{ready}"), "cuts")
    assert "con tus cambios" in listed and listed.count("data-cut ") == 2
    script = panel.get("/static/art.js")
    assert "necesita al menos un video" not in script


def test_a_proposal_says_it_by_its_name(panel, batch, claude):  # noqa: F811
    for _ in range(2):
        panel.photo(batch, BIG)
    both = {"kind": "edit", "pieces": [1, 2], "why": "se ve el detalle", "basis": "general",
            "caption": "De cerca", "hashtags": ["#arte"], "alt": {}, "removed": []}  # fmt: skip
    option = {"title": "Un reel", "recommended": True, "posts": [both], "unused": {}}
    saved_plan(panel.svc, batch, [option])
    page = text(panel.get(f"/art/batches/{batch}"))
    assert "1 foto con movimiento" in page.lower() and "reel editado" not in page.lower()


# --- on the phone ------------------------------------------------------------------------


@pytest.mark.browser
def test_from_the_photos_to_the_reel_on_a_phone(art, phone, tmp_path, monkeypatch):  # noqa: F811
    base, svc = art
    quick_edits(monkeypatch)
    svc.author = ChainAuthor([Claude()])
    phone.set_viewport_size({"width": 320, "height": 780})
    lot = create_batch(svc, "marca_uno")
    for n in range(2):
        texture(n, BIG).save(tmp_path / "p.jpg")
        add_asset(svc, lot, tmp_path / "p.jpg")
    add_asset(svc, lot, clip(tmp_path / "v.mp4", 9, tone=None))
    phone.goto(f"{base}/art/batches/{lot}")
    phone.locator("summary", has_text="Armarla yo").press("Enter")
    moves = phone.get_by_role("button", name="Hacer un reel con movimiento")
    edit = phone.get_by_role("button", name="Hacer un reel editado")
    boxes = phone.locator("#art-free input[type=checkbox]")
    assert not moves.is_visible() and not edit.is_visible()
    boxes.nth(0).check()
    assert moves.is_visible() and not edit.is_visible()
    boxes.nth(2).check()  # the clip
    assert edit.is_visible() and not moves.is_visible()
    boxes.nth(2).uncheck()
    moves.focus()
    phone.keyboard.press("Enter")
    phone.wait_for_url("**/art/posts/*")
    phone.locator("#art-sound select").select_option("none")
    phone.get_by_role("button", name="Armar reel").press("Enter")
    rows = phone.locator("#art-cuts [data-cut]")
    rows.first.wait_for()
    wait_ready(phone)
    assert rows.count() == len(GOOD)
    phone.wait_for_load_state("networkidle")
    broken = phone.evaluate(
        """() => [...document.querySelectorAll('#art-cuts img')]
        .filter(i => { i.loading = 'eager'; return i.complete && !i.naturalWidth; }).length"""
    )
    assert broken == 0
    assert phone.evaluate("() => document.documentElement.scrollWidth") <= 320
    shorter = phone.get_by_role("button", name="Acortar el tramo 3", exact=True)
    while shorter.is_enabled():
        shorter.click()
    assert float(rows.nth(2).locator("output").inner_text().split()[0]) >= 2
    phone.get_by_role("button", name="Quitar el tramo 1", exact=True).click()
    phone.get_by_role("button", name="Alargar el tramo 2", exact=True).click()
    phone.get_by_role("button", name="Aplicar cambios").press("Enter")
    phone.get_by_text("con tus cambios").wait_for()
