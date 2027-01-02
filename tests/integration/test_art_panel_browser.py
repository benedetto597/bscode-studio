"""Art section in a real browser, on a phone screen: uploads, typing, keyboard and layout."""

from __future__ import annotations

import json
import socket
import threading
import time
from pathlib import Path

import pytest
import uvicorn
from sqlalchemy import select
from test_panel_behavior import browser  # noqa: F401 - fixture
from test_panel_csp_browser import WATCH
from test_panel_mobile_a11y import _FOCUS_PROBLEMS, _SMALL_TARGETS, MIN_TARGET

from bscode_studio.art import plans, posts
from bscode_studio.art.intake import add_asset, create_batch
from bscode_studio.authoring.chain import ChainAuthor
from bscode_studio.db.models import ArtAsset, ArtPost, ArtPostItem, ArtPublication
from bscode_studio.doctor import Check
from bscode_studio.domain.enums import ArtState, PubStatus
from bscode_studio.jobs.queue import JobQueue
from bscode_studio.voice.clean import run_ffmpeg
from bscode_studio.web import app as web_app
from bscode_studio.web import pin as pin_mod
from tests.art_support import clip, media, quick_edits, saved_plan, texture

pytestmark = [pytest.mark.browser, pytest.mark.render]
AXE = Path(__file__).resolve().parents[1] / "assets" / "axe-core" / "axe.min.js"
SUNDAY = "dom 29 nov, 19:00"


@pytest.fixture
def art(make_svc, monkeypatch):
    """(base url, services) of a running panel whose queue works."""
    monkeypatch.setattr(web_app, "run_checks", lambda settings: [Check("ffmpeg", True, "ok")])
    svc = make_svc({"a": ["sql"]})
    svc.settings.art_accounts = {"marca_uno": "Página Uno", "marca_ia": "Página IA"}
    queue = JobQueue(svc.session_factory)
    queue.start()
    app = web_app.create_app(svc, queue)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started:
        assert time.monotonic() < deadline, "panel did not start"
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}", svc
    server.should_exit = True
    thread.join(timeout=10)
    queue.stop()


@pytest.fixture
def phone(browser):  # noqa: F811
    context = browser.new_context(viewport={"width": 360, "height": 780}, reduced_motion="reduce")
    page = context.new_page()
    page.add_init_script(WATCH)
    page.set_default_timeout(20_000)
    failures: list[str] = []
    page.on("pageerror", lambda exc: failures.append(str(exc)))
    yield page
    assert failures == []
    context.close()


@pytest.fixture
def pieces(tmp_path) -> list[str]:
    """Two photos and a video, as files of the phone."""
    paths = [tmp_path / name for name in ("uno.jpg", "dos.jpg", "video.mp4")]
    texture(1).save(paths[0])
    texture(2, (300, 400)).save(paths[1])
    clip(paths[2], 4)
    return [str(p) for p in paths]


def fill_batch(svc, paths: list[str], tmp_path) -> tuple[str, list[str]]:
    """A batch already uploaded, keeping the files."""
    batch, ids = create_batch(svc, "marca_uno", "retrato"), []
    for path in paths:
        copy = tmp_path / f"copy{Path(path).suffix}"
        copy.write_bytes(Path(path).read_bytes())
        ids.append(add_asset(svc, batch, copy))
    return batch, ids


def ready_post(svc, batch: str, ids: list[str]) -> str:
    post_id = posts.create_post(svc, batch, ids)
    posts.prepare_post(svc, post_id)
    return post_id


def new_edit(svc, tmp_path) -> str:
    """An edited reel of two clips and a photo that waits for its song."""
    clips = [clip(tmp_path / f"c{n}.mp4", 8, tone=None) for n in range(2)]
    texture(7).save(tmp_path / "c.jpg")
    batch, ids = fill_batch(svc, [*map(str, clips), str(tmp_path / "c.jpg")], tmp_path)
    return posts.create_edit(svc, batch, ids)


def cuts(svc, post_id: str) -> list[dict]:
    return row(svc, post_id).edit["cuts"]


def row(svc, post_id: str) -> ArtPost:
    with svc.session_factory() as s:
        return s.get(ArtPost, post_id)


def wait_ready(page) -> None:
    page.locator("#art-state").get_by_text("Lista para revisar").wait_for()


def test_from_the_files_of_the_phone_to_a_programmed_reel(art, phone, pieces, tmp_path):
    base, svc = art
    sent = {"n": 0}

    def flaky(route):
        """The connection drops during the second file."""
        sent["n"] += 1
        route.abort() if sent["n"] == 2 else route.continue_()

    phone.route("**/assets", flaky)
    phone.goto(f"{base}/art/marca_uno")
    phone.get_by_label("Nota").fill("retrato, acuarela")
    phone.locator("#art-upload input[type=file]").set_input_files(pieces)
    phone.get_by_role("button", name="Subir lote").click()
    retry = phone.get_by_role("button", name="Reintentar")
    retry.first.wait_for()
    phone.wait_for_function("() => document.querySelectorAll('#art-upload .up-done').length === 2")
    assert retry.count() == 1 and sent["n"] == 3  # the third one did not wait for him
    retry.click()
    phone.wait_for_url("**/art/batches/*")
    assert sent["n"] == 4
    assert phone.locator("#art-free input[type=checkbox]").count() == 3
    with svc.session_factory() as s:
        assert len(list(s.scalars(select(ArtAsset)))) == 3
        video = s.scalars(select(ArtAsset).where(ArtAsset.kind == "video")).one().id

    phone.get_by_text("Armarla yo").click()
    phone.locator(f'#art-free input[value="{video}"]').check()
    phone.get_by_role("button", name="Juntar en una publicación").click()
    phone.wait_for_url("**/art/posts/*")
    wait_ready(phone)
    song = tmp_path / "song.wav"
    run_ffmpeg(["-y", "-f", "lavfi", "-t", "8", "-i", "sine=frequency=880", str(song)])
    sound = phone.locator("#art-sound")
    sound.locator("select").select_option("file")
    sound.locator("input[type=file]").set_input_files(str(song))
    before = phone.locator("#art-state video").get_attribute("src")
    phone.get_by_role("button", name="Poner este sonido").click()
    phone.wait_for_function(
        "old => { const v = document.querySelector('#art-state video'); return v && "
        "v.getAttribute('src') !== old; }",
        arg=before,
    )
    final = tmp_path / "final.mp4"
    src = phone.locator("#art-state video").get_attribute("src")
    final.write_bytes(phone.request.get(base + src).body())  # what he hears is what goes out
    info = media(final)
    assert info["audio"] and (info["video"]["width"], info["video"]["height"]) == (1080, 1920)

    phone.get_by_label("Texto", exact=True).fill("Retrato en acuarela")
    phone.get_by_role("button", name="Aprobar").click()  # without leaving the field first
    phone.get_by_text(f"Programada: {SUNDAY}").wait_for()
    post_id = phone.url.rsplit("/", 1)[1]
    assert row(svc, post_id).caption == "Retrato en acuarela"
    assert phone.evaluate("window.__csp") == []


def test_a_refused_file_and_a_locked_phone_are_explained(art, phone, pieces, tmp_path):
    base, svc = art
    bad = tmp_path / "nota.jpg"
    bad.write_text("no soy una foto")
    phone.goto(f"{base}/art/marca_uno")
    phone.locator("#art-upload input[type=file]").set_input_files([str(bad), pieces[0]])
    phone.get_by_role("button", name="Subir lote").click()
    phone.get_by_text("No pude leer el archivo").wait_for()
    phone.get_by_role("link", name="Ver el lote").click()  # the good one is there
    phone.wait_for_url("**/art/batches/*")
    assert phone.locator("#art-free input[type=checkbox]").count() == 1

    pin_mod.set_pin(svc.settings.secrets_dir, "493817")
    phone.get_by_text("Añadir piezas").click()
    phone.locator("#art-upload input[type=file]").set_input_files(pieces[1])
    phone.locator("#art-upload").get_by_role("button", name="Añadir").click()
    phone.locator("#art-upload").get_by_text("bloqueado").wait_for()
    with svc.session_factory() as s:
        assert len(list(s.scalars(select(ArtAsset)))) == 1


def test_what_he_types_is_never_lost(art, phone, pieces, tmp_path, monkeypatch):
    base, svc = art
    batch, ids = fill_batch(svc, pieces, tmp_path)
    post_id = posts.create_post(svc, batch, ids)
    phone.goto(f"{base}/art/posts/{post_id}")
    caption = phone.get_by_label("Texto", exact=True)
    caption.click()
    caption.press_sequentially("Escribo mientras")
    posts.prepare_post(svc, post_id)  # the copies are finished while he types
    wait_ready(phone)
    assert caption.input_value() == "Escribo mientras"
    assert phone.evaluate("() => document.activeElement.name") == "caption"
    caption.press_sequentially(" se prepara")
    with phone.expect_navigation():
        phone.get_by_role("button", name="Subir la pieza 2").click()  # reloads the page
    assert caption.input_value() == "Escribo mientras se prepara"
    assert row(svc, post_id).caption == "Escribo mientras se prepara"


def test_approve_does_not_forget_an_unsaved_cut(art, phone, pieces, tmp_path):
    base, svc = art
    batch, ids = fill_batch(svc, pieces, tmp_path)
    post_id = ready_post(svc, batch, [ids[2]])
    posts.set_text(svc, post_id, "Una obra", [], {})
    phone.goto(f"{base}/art/posts/{post_id}")
    phone.get_by_label("Hasta", exact=True).fill("0:03")
    phone.get_by_role("button", name="Aprobar").click()
    phone.get_by_text("Falta guardar este cambio").first.wait_for()
    assert row(svc, post_id).state is ArtState.ready
    phone.keyboard.press("Enter")  # it left him on the button that saves it
    phone.locator("#art-video").get_by_text("Guardado").wait_for()
    wait_ready(phone)
    phone.get_by_role("button", name="Aprobar").click()
    phone.get_by_text(f"Programada: {SUNDAY}").wait_for()
    assert row(svc, post_id).trim_end == 3


def test_reorder_with_the_keyboard(art, phone, pieces, tmp_path):
    base, svc = art
    batch, ids = fill_batch(svc, pieces, tmp_path)
    post_id = ready_post(svc, batch, ids)
    phone.goto(f"{base}/art/posts/{post_id}")
    phone.get_by_role("button", name="Bajar la pieza 1").focus()
    with phone.expect_navigation():
        phone.keyboard.press("Enter")
    with svc.session_factory() as s:
        query = select(ArtPostItem.asset_id).where(ArtPostItem.post_id == post_id)
        assert list(s.scalars(query.order_by(ArtPostItem.position))) == [ids[1], ids[0], ids[2]]


def test_the_frame_on_screen_becomes_the_cover(art, phone, pieces, tmp_path):
    base, svc = art
    batch, ids = fill_batch(svc, pieces, tmp_path)
    post_id = ready_post(svc, batch, [ids[2]])
    phone.goto(f"{base}/art/posts/{post_id}")
    phone.evaluate(  # this browser cannot play H.264
        "() => Object.defineProperty(document.querySelector('#art-state video'), 'currentTime',"
        " {value: 2.54})"
    )
    with phone.expect_response("**/video"):
        phone.get_by_role("button", name="Usar este cuadro como portada").click()
    assert row(svc, post_id).cover_second == pytest.approx(2.54, abs=0.05)


def test_an_edit_from_the_batch_to_its_cuts(art, phone, tmp_path, monkeypatch):
    """All of it with the keyboard, on a 320 px phone."""
    base, svc = art
    quick_edits(monkeypatch)
    phone.set_viewport_size({"width": 320, "height": 780})
    post_id = new_edit(svc, tmp_path)
    batch = row(svc, post_id).batch_id
    posts.delete_post(svc, post_id)
    phone.goto(f"{base}/art/batches/{batch}")
    button = phone.get_by_role("button", name="Hacer un reel editado")
    boxes = phone.locator("#art-free input[type=checkbox]")
    phone.locator("summary", has_text="Armarla yo").press("Enter")
    boxes.nth(2).check()  # the photo
    assert not button.is_visible()
    boxes.nth(0).check()
    boxes.nth(1).check()
    button.focus()
    phone.keyboard.press("Enter")
    phone.wait_for_url("**/art/posts/*")
    post_id = phone.url.rsplit("/", 1)[1]
    phone.locator("#art-state").get_by_text("Pon la canción para armar el edit").wait_for()
    assert not phone.locator("#art-cuts").is_visible()

    sound = phone.locator("#art-sound")
    assert sound.locator("option").count() == 3  # not the sound of the video
    sound.locator("select").select_option("none")
    phone.get_by_role("button", name="Armar edit").press("Enter")
    rows = phone.locator("#art-cuts [data-cut]")
    rows.first.wait_for()  # the list comes by itself when the video is ready
    wait_ready(phone)
    first = cuts(svc, post_id)
    assert rows.count() == len(first) >= 4
    total = phone.locator("#art-cuts [data-total]")
    before = float(total.inner_text().split()[0])

    def seconds(n: int) -> float:
        return float(rows.nth(n).locator("output").inner_text().split()[0])

    def press(name: str) -> None:
        phone.get_by_role("button", name=name, exact=True).press("Enter")

    apply = phone.get_by_role("button", name="Aplicar cambios")
    assert apply.is_disabled()
    was = seconds(1)
    press("Alargar el tramo 2")
    assert seconds(1) == was + 0.5 and float(total.inner_text().split()[0]) == before + 0.5
    press("Acortar el tramo 2")
    press("Acortar el tramo 2")
    assert seconds(1) == was - 0.5
    press("Bajar el tramo 1")
    focused = phone.evaluate("() => document.activeElement.getAttribute('aria-label')")
    assert focused == "Bajar el tramo 2"  # it goes with its cut, ready to go on
    press("Quitar el tramo 3")
    assert rows.count() == len(first) - 1
    assert phone.evaluate("() => !!document.activeElement.closest('#art-cuts')")
    phone.get_by_role("button", name="Aprobar").click()
    phone.get_by_text("Falta guardar este cambio").first.wait_for()
    assert row(svc, post_id).state is ArtState.ready
    press("Otra versión")
    phone.get_by_text("Aplica o deshaz tus cambios").first.wait_for()
    assert rows.count() == len(first) - 1  # what he was doing is still there

    wide = phone.evaluate("() => document.documentElement.scrollWidth")
    assert wide <= 320
    apply.press("Enter")
    phone.wait_for_function(
        "n => document.querySelectorAll('#art-cuts [aria-current=true]').length === 1 && "
        "document.querySelector('#art-cuts [aria-current=true]').textContent.trim() === n",
        arg="2",
    )
    wait_ready(phone)
    now = cuts(svc, post_id)
    wanted = [first[1], first[0], *first[3:]]
    assert [(c["asset_id"], c["start"]) for c in now] == [
        (c["asset_id"], c["start"]) for c in wanted
    ]
    assert now[0]["seconds"] == first[1]["seconds"] - 0.5
    assert phone.evaluate("() => document.activeElement !== document.body")
    assert phone.evaluate("window.__csp") == []


def test_cuts_out_of_limits_cannot_be_applied_and_say_why(art, phone, tmp_path, monkeypatch):
    base, svc = art
    quick_edits(monkeypatch)
    post_id = new_edit(svc, tmp_path)
    posts.set_sound(svc, post_id, posts.SoundSpec("none"))
    posts.prepare_post(svc, post_id)
    phone.goto(f"{base}/art/posts/{post_id}")
    rows = phone.locator("#art-cuts [data-cut]")
    while sum(c["seconds"] for c in cuts(svc, post_id)[-rows.count() :]) >= 8:
        phone.get_by_role("button", name="Quitar el tramo 1", exact=True).click()
    assert phone.get_by_role("button", name="Aplicar cambios").is_disabled()
    assert phone.get_by_text("Un reel editado dura entre 8 y 60 segundos").is_visible()
    phone.get_by_role("button", name="Deshacer").click()
    assert rows.count() == len(cuts(svc, post_id))
    assert not phone.get_by_text("Un reel editado dura entre 8 y 60 segundos").is_visible()


def proposed(kind: str, pieces: list[int], **more) -> dict:
    """One post of a saved proposal."""
    base = {"kind": kind, "pieces": pieces, "why": "abre con la obra terminada", "basis": "general"}
    texts = {"caption": "Una obra " * 12, "hashtags": ["#arte", "#retrato"], "alt": {}}
    return base | texts | {"removed": []} | more


def proposals() -> list[dict]:
    """Two ways to share out six pieces: two photos and a video, twice."""
    first = [
        proposed("edit", [3, 6, 1], basis="data", removed=["acuarela", "30x40"]),
        proposed("carousel", [2, 4]),
    ]
    each = [proposed("reel" if n in (3, 6) else "photo", [n]) for n in range(1, 7)]
    return [
        {
            "title": "Un reel editado y un carrusel con lo mejor",
            "recommended": True,
            "posts": first,
            "unused": {"5": "se parece mucho a la pieza 2"},
            "results": 12,
        },
        {"title": "Una por pieza", "recommended": False, "posts": each, "unused": {}, "results": 0},
    ]


def test_upload_proposes_and_uses_at_320_px_with_the_keyboard(art, phone, pieces):
    """From the files of the phone to the posts, without touching the screen."""
    base, svc = art
    phone.set_viewport_size({"width": 320, "height": 780})
    answer = {
        "pieces": [
            {"piece": n, "caption": f"Pieza {n}", "hashtags": [], "alt": ""} for n in (1, 2, 3)
        ],
        "options": [
            {
                "title": "Juntas",
                "posts": [
                    {"kind": "carousel", "pieces": [2, 1], "why": "van juntas", "basis": "general"}
                    | {"caption": "Las dos", "hashtags": []},
                    {"kind": "reel", "pieces": [3], "why": "se explica solo", "basis": "general"}
                    | {"caption": "El proceso", "hashtags": []},
                ],
                "unused": [],
            }
        ],
    }

    class Claude:
        name = "claude"

        def answer(self, prompt, schema, images=()):
            return answer

    svc.author = ChainAuthor([Claude()])
    phone.goto(f"{base}/art/marca_uno")
    phone.locator("#art-upload input[type=file]").set_input_files(pieces)
    phone.get_by_role("button", name="Subir lote").press("Enter")
    phone.wait_for_url("**/art/batches/*")
    radios = phone.locator("#art-proposals input[type=radio]")
    radios.first.wait_for()  # nobody had to ask for it
    assert radios.count() == 2 and radios.nth(0).is_checked()
    together = phone.locator("#art-proposals").get_by_text("Las dos")
    apart = phone.locator("#art-proposals").get_by_text("Pieza 1", exact=True)
    assert together.is_visible() and not apart.first.is_visible()  # one at a time
    radios.nth(0).focus()
    phone.keyboard.press("ArrowDown")
    assert radios.nth(1).is_checked() and not together.is_visible()
    phone.keyboard.press("ArrowUp")
    wide = phone.evaluate("() => document.documentElement.scrollWidth")
    assert wide <= 320
    use = phone.get_by_role("button", name="Usar esta propuesta")
    use.press("Enter")
    posts_list = phone.locator("#art-posts")
    posts_list.get_by_text("Carrusel de 2").wait_for()
    assert posts_list.get_by_text("Reel", exact=True).count() == 1

    def made() -> list[str]:
        with svc.session_factory() as s:
            return sorted(p.id for p in s.scalars(select(ArtPost)))

    before = made()
    posts.set_text(svc, _carousel(svc), "Mi texto", [], {})
    phone.locator("#art-proposals summary").first.press("Enter")
    radios.nth(1).check()
    use.press("Enter")
    dialog = phone.locator("#confirm-dialog")
    dialog.get_by_text("Carrusel de 2: el texto").wait_for()
    dialog.locator("[data-confirm-cancel]").press("Enter")
    dialog.wait_for(state="hidden")
    assert made() == before
    use.press("Enter")  # it asks again: the no of before is not a yes
    dialog.get_by_text("Carrusel de 2: el texto").wait_for()
    dialog.locator("[data-confirm-ok]").press("Enter")
    posts_list.get_by_text("Foto", exact=True).first.wait_for()
    assert len(made()) == 3 and not set(made()) & set(before)
    assert phone.evaluate("window.__csp") == []


def _carousel(svc) -> str:
    with svc.session_factory() as s:
        return s.scalar(select(ArtPost.id).where(ArtPost.caption == "Las dos"))


@pytest.fixture
def screens(art, pieces, tmp_path, monkeypatch):
    """Every kind of page of the section."""
    base, svc = art
    quick_edits(monkeypatch)
    batch, ids = fill_batch(svc, pieces, tmp_path)
    second, more = fill_batch(svc, [*pieces, *pieces], tmp_path)
    reel, carousel = ready_post(svc, batch, [ids[2]]), ready_post(svc, second, more[:5])
    approved = ready_post(svc, batch, [ids[0]])
    posts.set_text(svc, approved, "Una obra " * 30, ["#" + "acuarela" * 6], {})
    posts.approve_post(svc, approved)
    failed = posts.create_post(svc, batch, [ids[1]])
    with svc.session_factory() as s:
        s.get(ArtPost, failed).state = ArtState.failed
        s.get(ArtPost, failed).error = "No pude leer la foto"
        s.commit()
    third, last = fill_batch(svc, pieces[:2], tmp_path)
    for asset_id, status in zip(last, (PubStatus.failed, PubStatus.published), strict=True):
        sent = ready_post(svc, third, [asset_id])
        posts.set_text(svc, sent, "Una obra", [], {})
        posts.approve_post(svc, sent)
        with svc.session_factory() as s:
            for pub in s.scalars(select(ArtPublication).where(ArtPublication.post_id == sent)):
                pub.status, pub.published_at = status, svc.clock()
                pub.url = "https://example.com/p"
                pub.last_error = pub.notice = "Meta dijo que no puede con este archivo " * 3
            s.commit()
    paths = ["/", "/art/marca_uno", f"/art/batches/{batch}", f"/art/batches/{second}"]
    paths += [f"/art/posts/{p}" for p in (reel, carousel, approved, failed, sent)]
    waiting, edited = (new_edit(svc, tmp_path) for _ in range(2))
    posts.set_sound(svc, edited, posts.SoundSpec("none"))
    posts.prepare_post(svc, edited)
    posts.change_cuts(svc, edited, 1, [(n, c["seconds"]) for n, c in enumerate(cuts(svc, edited))])
    posts.prepare_post(svc, edited)
    photos, near = fill_batch(svc, pieces[:2], tmp_path)
    texture(9, (1500, 2000)).save(tmp_path / "big.jpg")
    near.append(add_asset(svc, photos, tmp_path / "big.jpg"))
    moving = posts.create_edit(svc, photos, near)
    posts.set_sound(svc, moving, posts.SoundSpec("none"))
    posts.prepare_post(svc, moving)
    paths += [f"/art/posts/{p}" for p in (waiting, edited, moving)]
    for state in ("ready", "used", "thinking", "nothing"):
        lot, _ = fill_batch(svc, [*pieces, *pieces], tmp_path)
        if state in ("ready", "used"):
            plan = saved_plan(svc, lot, proposals())
        if state == "used":
            plans.apply_option(svc, plan, 0)
        if state == "thinking":
            plans.start_plan(svc, lot)
        paths.append(f"/art/batches/{lot}")
    return base, paths


def _open(page, url: str) -> None:
    page.goto(url)
    page.wait_for_load_state("networkidle")
    page.evaluate("() => document.fonts.ready")
    page.evaluate("() => document.querySelectorAll('details').forEach(d => { d.open = true; })")


def test_every_screen_fits_a_phone_and_is_accessible(screens, phone):
    base, paths = screens
    problems: dict[str, list] = {}
    for path in paths:
        found = problems.setdefault(path, [])
        for width in (320, 412, 360):
            phone.set_viewport_size({"width": width, "height": 780})
            _open(phone, base + path)
            wide = phone.evaluate("() => document.documentElement.scrollWidth")
            found += [f"{wide} px at {width}"] if wide > width else []
        found += phone.evaluate(_SMALL_TARGETS, MIN_TARGET)
        phone.evaluate(AXE.read_text(encoding="utf-8"))
        result = phone.evaluate("async () => (await axe.run(document)).violations")
        found += [
            json.dumps([v["id"], [n["html"][:120] for n in v["nodes"]]])
            for v in result
            if v["impact"] in ("serious", "critical")
        ]
        found += phone.evaluate("window.__csp")
    assert {k: v for k, v in problems.items() if v} == {}


def test_keyboard_reaches_everything_and_shows_where_it_is(screens, phone):
    base, paths = screens
    problems = {}
    for path in paths:
        _open(phone, base + path)
        stops = 0
        for _ in range(120):
            phone.keyboard.press("Tab")
            phone.evaluate("() => new Promise(requestAnimationFrame)")
            found = phone.evaluate(_FOCUS_PROBLEMS)
            if found is None:
                break
            stops += 1
            if found:
                problems.setdefault(path, []).append(found)
        assert stops >= 6, path
    assert problems == {}


def test_images_load(screens, phone):
    base, paths = screens
    for path in paths:
        _open(phone, base + path)
        phone.evaluate(
            "() => document.querySelectorAll('img').forEach(i => { i.loading='eager'; })"
        )
        phone.wait_for_function("() => [...document.images].every(i => i.complete)")
        broken = phone.evaluate(
            "() => [...document.images].filter(i => !i.naturalWidth).map(i => i.src)"
        )
        assert broken == [], path
        assert phone.evaluate("() => [...document.images].every(i => i.hasAttribute('alt'))"), path
