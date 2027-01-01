"""Art section of the panel: upload a batch, build posts and approve them."""

from __future__ import annotations

import html as html_lib
import io
import re
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

from bscode_studio.art import intake, posts
from bscode_studio.art.accounts import save_art_token
from bscode_studio.art.intake import ArtError, add_asset, create_batch
from bscode_studio.db.models import ArtAsset, ArtBatch, ArtPost, ArtPostItem, ArtPublication
from bscode_studio.doctor import Check
from bscode_studio.domain.enums import ArtState, PubStatus
from bscode_studio.jobs.queue import JobQueue
from bscode_studio.publish.meta_auth import MetaToken
from bscode_studio.voice.clean import run_ffmpeg
from bscode_studio.web import app as web_app
from tests.art_support import clip, phone_exif, texture

pytestmark = pytest.mark.render
BASE = "http://127.0.0.1"
HX = {"HX-Request": "true"}
SUNDAY = "dom 29 nov, 19:00"  # first free day after conftest.NOW


class Panel:
    """The panel with two art accounts. ``work`` runs what is waiting in the queue."""

    def __init__(self, svc, tmp_path):
        self.svc, self.tmp = svc, tmp_path
        self.queue = JobQueue(svc.session_factory)
        app = web_app.create_app(svc, self.queue, io_queue=JobQueue(svc.session_factory))
        self.http = TestClient(app, base_url=BASE, headers={"Origin": BASE}, follow_redirects=False)
        self._seed = 0

    def work(self) -> None:
        self.queue.start()
        self.queue.join()
        self.queue.stop()

    def photo(self, batch: str, size=(400, 300)) -> str:
        self._seed += 1
        path = self.tmp / "p.jpg"
        texture(self._seed, size).save(path, exif=phone_exif())
        return add_asset(self.svc, batch, path)

    def video(self, batch: str, seconds: float = 3.0, **kw) -> str:
        return add_asset(self.svc, batch, clip(self.tmp / "v.mp4", seconds, **kw))

    def get(self, url: str, status: int = 200) -> str:
        response = self.http.get(url)
        assert response.status_code == status, (url, response.status_code)
        return response.text

    def send(self, url: str, data: dict | None = None, status: int = 200, **kw):
        response = self.http.post(url, data=data or {}, headers=HX, **kw)
        assert response.status_code == status, (url, response.status_code, response.text[:300])
        return response

    def post(self, *asset_ids: str) -> str:
        """A post with its copies ready."""
        with self.svc.session_factory() as s:
            batch = s.get(ArtAsset, asset_ids[0]).batch_id
        post_id = posts.create_post(self.svc, batch, list(asset_ids))
        posts.prepare_post(self.svc, post_id)
        return post_id

    def row(self, post_id: str) -> ArtPost:
        with self.svc.session_factory() as s:
            return s.get(ArtPost, post_id)

    def items(self, post_id: str) -> list[str]:
        with self.svc.session_factory() as s:
            query = select(ArtPostItem.asset_id).where(ArtPostItem.post_id == post_id)
            return list(s.scalars(query.order_by(ArtPostItem.position)))


@pytest.fixture
def make_panel(make_svc, monkeypatch, tmp_path):
    monkeypatch.setattr(web_app, "run_checks", lambda settings: [Check("ffmpeg", True, "ok")])

    def make(accounts: dict[str, str]) -> Panel:
        svc = make_svc({"a": ["sql"]})
        svc.settings.art_accounts = accounts
        return Panel(svc, tmp_path)

    return make


@pytest.fixture
def panel(make_panel) -> Panel:
    return make_panel({"marca_uno": "Página Uno", "marca_ia": "Página IA"})


@pytest.fixture
def batch(panel) -> str:
    return create_batch(panel.svc, "marca_uno", "retrato, acuarela 23x30")


def text(html: str) -> str:
    return " ".join(html_lib.unescape(re.sub(r"<[^>]+>", " ", html)).split())


def part(html: str, element_id: str) -> str:
    """What is inside the <section> or <form> with that id ('' if it is not there)."""
    match = re.search(rf'<(\w+)[^>]*\bid="{element_id}".*?</\1>', html, re.DOTALL)
    return match.group(0) if match else ""


def files_in(html: str) -> list[str]:
    return re.findall(r'src="(/art/posts/[^"]+/files/[^"]+)"', html)


# --- section and accounts ----------------------------------------------------------------


def test_no_accounts_no_tab(make_panel):
    panel = make_panel({})
    assert 'href="/art"' not in panel.get("/")
    panel.get("/art", 404)
    panel.get("/art/marca_uno", 404)


def test_tab_and_account_selector(panel):
    assert re.search(r'<a href="/art"[^>]*>.*?Arte', panel.get("/"), re.DOTALL)
    assert panel.http.get("/art").headers["location"] == "/art/marca_uno"
    html = panel.get("/art/marca_ia")
    assert 'href="/art/marca_uno"' in html
    assert re.search(r'<a[^>]*href="/art/marca_ia"[^>]*aria-current', html)
    panel.get("/art/otra", 404)


def test_account_page_says_when_publishing_is_not_authorized(panel):
    html = panel.get("/art/marca_uno")
    assert 'href="/status#art-accounts"' in html
    token = MetaToken(
        page_id="100",
        page_name="Página Uno",
        page_token="SECRET",
        ig_user_id="IG100",
        ig_username="cuenta",
        user_token_expires_at=None,
        connected_at=datetime(2026, 11, 1, tzinfo=UTC),
    )
    save_art_token(panel.svc.settings.secrets_dir, "marca_uno", token)
    html = panel.get("/art/marca_uno")
    assert 'href="/status#art-accounts"' not in html and "SECRET" not in html


# --- upload ------------------------------------------------------------------------------


def jpeg(seed: int) -> bytes:
    out = io.BytesIO()
    texture(seed).save(out, "JPEG", exif=phone_exif())
    return out.getvalue()


def test_upload_a_mixed_batch(panel, tmp_path):
    made = panel.send("/art/marca_uno/batches", {"note": " óleo <b>30x40</b> "}, 201).json()
    assert made["url"] == f"/art/batches/{made['id']}"
    to = f"{made['url']}/assets"
    for seed in (1, 2):
        panel.send(to, status=201, files={"file": ("IMG 1.jpg", jpeg(seed), "image/jpeg")})
    movie = clip(tmp_path / "m.mp4", 3).read_bytes()
    answer = panel.send(to, status=201, files={"file": ("VID.mp4", movie, "video/mp4")}).json()

    html = panel.get(made["url"])
    assert "óleo &lt;b&gt;30x40&lt;/b&gt;" in html
    assert html.count("/thumb") == 3 and f"/art/assets/{answer['id']}/thumb" in html
    assert "0:03" in text(html)
    assert not list((panel.svc.settings.data_dir / "tmp").glob("*"))  # nothing left behind
    assert "3 piezas" in text(panel.get("/art/marca_uno"))


def test_a_refused_file_says_why_and_the_rest_stay(panel, batch):
    to = f"/art/batches/{batch}/assets"
    panel.photo(batch)
    answer = panel.send(to, status=422, files={"file": ("a.jpg", b"no soy una foto", "image/jpeg")})
    assert "No pude leer el archivo" in answer.json()["error"]
    assert "file" not in answer.json()["error"].lower() and "Traceback" not in answer.text
    assert panel.send(to, status=422).json()["error"]  # no file at all
    assert panel.get(f"/art/batches/{batch}").count("/thumb") == 1


def test_a_huge_upload_is_refused_before_reading_it(panel, batch, monkeypatch):
    def never(*args, **kw):
        raise AssertionError("it was read")

    monkeypatch.setattr(intake, "_inspect_media", never)
    answer = panel.http.post(
        f"/art/batches/{batch}/assets",
        content=b"x",
        headers={
            **HX,
            "content-type": "multipart/form-data; boundary=x",
            "content-length": str(400 * 1024 * 1024),
        },
    )
    assert answer.status_code == 422 and "300 MB" in answer.json()["error"]


def test_a_batch_shows_what_was_not_used_and_the_near_copies(panel, batch):
    first = panel.photo(batch)
    path = panel.tmp / "again.jpg"
    texture(1).save(path, quality=60)
    add_asset(panel.svc, batch, path)
    used = panel.photo(batch)
    posts.create_post(panel.svc, batch, [used])
    free = part(panel.get(f"/art/batches/{batch}"), "art-free")
    assert "muy parecida a la pieza 1" in text(free).lower()
    assert free.count('type="checkbox"') == 2 and f'value="{first}"' in free
    assert f'value="{used}"' not in free


def test_thumbs_are_small_upright_and_private(panel, batch):
    path = panel.tmp / "side.heic"
    texture(3, (800, 600)).save(path, exif=phone_exif(6))
    ids = [add_asset(panel.svc, batch, path), panel.video(batch, size=(640, 360))]
    sizes = []
    for asset_id in ids:
        answer = panel.http.get(f"/art/assets/{asset_id}/thumb")
        assert answer.headers["content-type"] == "image/jpeg"
        assert "private" in answer.headers["cache-control"]
        with Image.open(io.BytesIO(answer.content)) as image:
            assert max(image.size) <= 480 and not image.getexif()
            sizes.append(image.size)
    assert sizes[0][1] > sizes[0][0] and sizes[1][0] > sizes[1][1]
    panel.get("/art/assets/no-existe/thumb", 404)


# --- build -------------------------------------------------------------------------------


def test_one_post_or_one_per_piece(panel, batch):
    pieces = [panel.photo(batch) for _ in range(4)]
    to = f"/art/batches/{batch}/posts"
    assert "HX-Retarget" in panel.send(to, {"mode": "one"}, 422).headers  # nothing ticked
    answer = panel.send(to, {"mode": "one", "asset": [pieces[1], pieces[0]]})
    first = answer.headers["HX-Redirect"].rsplit("/", 1)[1]
    assert panel.items(first) == [pieces[0], pieces[1]]  # in the order of the batch
    panel.send(to, {"mode": "each"})
    with panel.svc.session_factory() as s:
        made = list(s.scalars(select(ArtPost)))
    assert sorted(len(panel.items(p.id)) for p in made) == [1, 1, 2]
    panel.work()
    assert {panel.row(p.id).state for p in made} == {ArtState.ready}
    html = panel.get(f"/art/batches/{batch}")
    assert part(html, "art-free") == "" or 'type="checkbox"' not in part(html, "art-free")
    for post in made:
        assert f'href="/art/posts/{post.id}"' in html
    assert "Carrusel de 2" in text(html)


def test_preparing_page_waits_and_then_shows_the_final_files(panel, batch):
    pieces = [panel.photo(batch), panel.video(batch)]
    answer = panel.send(f"/art/batches/{batch}/posts", {"mode": "one", "asset": pieces})
    url = answer.headers["HX-Redirect"]
    waiting = part(panel.get(url), "art-state")
    assert "Preparando" in text(waiting) and f'hx-get="{url}/state"' in waiting
    assert files_in(waiting) == []
    panel.work()
    state = panel.get(f"{url}/state")
    assert 'id="art-state"' in state and "hx-get" not in state
    assert "Lista para revisar" in text(state)
    found = files_in(state)
    assert [re.sub(r"\?.*", "", f).rsplit("/", 1)[1] for f in found] == ["01.jpg", "02.mp4"]
    kinds = [panel.http.get(f).headers["content-type"] for f in found]
    assert kinds == ["image/jpeg", "video/mp4"]


def test_photo_editor_has_no_music(panel, batch):
    carousel = panel.post(panel.photo(batch), panel.photo(batch))
    for post_id in (panel.post(panel.photo(batch)), carousel):
        html = panel.get(f"/art/posts/{post_id}")
        assert part(html, "art-sound") == "" and part(html, "art-video") == ""
        assert "música" not in text(html).lower()


def test_reel_sound_warns_about_commercial_songs(panel, batch):
    post_id = panel.post(panel.video(batch))
    html = panel.get(f"/art/posts/{post_id}")
    sound = part(html, "art-sound")
    assert re.findall(r'<option value="(\w+)"', sound) == ["video", "link", "file", "none"]
    assert "Meta puede silenciar" in text(sound)
    answer = panel.send(f"/art/posts/{post_id}/sound", {"sound": "link", "sound_link": "x"}, 422)
    assert "links https" in answer.text
    panel.send(f"/art/posts/{post_id}/sound", {"sound": "none"})
    panel.work()
    assert panel.row(post_id).state is ArtState.ready
    sound = part(panel.get(f"/art/posts/{post_id}"), "art-sound")
    assert re.search(r'<option value="none"[^>]*selected', sound)


def test_song_file_with_its_start(panel, batch):
    song = panel.tmp / "song.mp3"
    run_ffmpeg(["-y", "-f", "lavfi", "-t", "8", "-i", "sine=frequency=880", str(song)])
    post_id = panel.post(panel.video(batch))
    panel.send(
        f"/art/posts/{post_id}/sound",
        {"sound": "file", "sound_start": "0:02"},
        files={"sound_file": ("mi canción.mp3", song.read_bytes(), "audio/mpeg")},
    )
    panel.work()
    row = panel.row(post_id)
    assert row.state is ArtState.ready and row.sound["start"] == "0:02"
    panel.send(f"/art/posts/{post_id}/sound", {"sound": "file", "sound_start": "0:03"})
    panel.work()
    assert panel.row(post_id).state is ArtState.ready  # the same song, another moment


def test_cut_and_cover(panel, batch):
    post_id = panel.post(panel.video(batch, 8))
    data = {"start": "0:02", "end": "6", "cover": "1.5"}
    panel.send(f"/art/posts/{post_id}/video", data)
    row = panel.row(post_id)
    assert (row.trim_start, row.trim_end, row.cover_second) == (2, 6, 1.5)
    form = part(panel.get(f"/art/posts/{post_id}"), "art-video")
    assert 'value="0:02"' in form and 'value="0:06"' in form and "0:08" in text(form)
    for wrong in ({"start": "abc"}, {"start": "0:07"}, {"cover": "-1"}):
        answer = panel.send(f"/art/posts/{post_id}/video", wrong, 422)
        assert answer.headers["HX-Retarget"] == "#toast"
    assert panel.row(post_id).trim_start == 2


def test_text_alt_and_plan(panel, batch):
    one, two = panel.photo(batch), panel.photo(batch)
    post_id = panel.post(one, two)
    url = f"/art/posts/{post_id}"
    answer = panel.send(
        f"{url}/text",
        {
            "caption": "Una <b>obra</b>\r\nsegunda",
            "hashtags": "#óleo retrato, #óleo",
            f"alt_{two}": "Un gato",
        },
    )
    assert 'id="art-state"' in answer.text
    row = panel.row(post_id)
    assert row.caption == "Una <b>obra</b>\nsegunda" and row.hashtags == ["#óleo", "#retrato"]
    assert row.state is ArtState.ready  # the copies are still good
    html = panel.get(url)
    form = part(html, "art-text")
    assert "Una &lt;b&gt;obra&lt;/b&gt;\nsegunda</textarea>" in form
    assert "#óleo #retrato" in form and 'value="Un gato"' in form and f'name="alt_{one}"' in form

    panel.send(f"{url}/plan", {"networks": ["instagram"], "when": "2026-12-24T18:30"})
    row = panel.row(post_id)
    assert row.networks == ["instagram"]
    assert row.scheduled_at == datetime(2026, 12, 25, 0, 30, tzinfo=UTC)
    assert 'value="2026-12-24T18:30"' in part(panel.get(url), "art-plan")
    panel.send(f"{url}/plan", {"networks": ["tiktok"], "when": ""}, 422)
    panel.send(f"{url}/plan", {"networks": ["instagram"], "when": "mañana"}, 422)
    panel.send(f"{url}/plan", {"networks": ["instagram", "facebook"], "when": ""})
    assert panel.row(post_id).scheduled_at is None
    assert SUNDAY in text(part(panel.get(url), "art-plan"))  # what "automatic" means today


def test_reorder_remove_and_add(panel, batch):
    a, b, c, d = [panel.photo(batch) for _ in range(4)]
    post_id, other = panel.post(a, b, c), panel.post(d)
    to = f"/art/posts/{post_id}/items"

    def move(do: str, asset: str, status: int = 200) -> list[str]:
        answer = panel.send(to, {"do": do, "asset": asset}, status)
        if status == 200:
            assert answer.headers["HX-Refresh"] == "true"
        return panel.items(post_id)

    assert move("up", c) == [a, c, b]
    assert move("down", a) == [c, a, b]
    assert move("up", c) == [c, a, b]  # already first
    assert move("remove", a) == [c, b]
    html = panel.get(f"/art/posts/{post_id}")
    for label in ("Bajar la pieza 1", "Subir la pieza 2", "Quitar la pieza 1"):
        assert f'aria-label="{label}"' in html
    assert "otra publicación" in text(part(html, "art-add"))
    assert move("add", d) == [c, b, d]
    assert panel.row(other) is None  # it was left empty
    move("nada", b, 422)
    move("remove", "no-existe", 404)
    panel.work()
    assert panel.row(post_id).state is ArtState.ready
    move("remove", c), move("remove", b)
    assert move("remove", d, 422) == [d]  # a post keeps at least one piece


def test_piece_options(panel, batch):
    photo, video = panel.photo(batch), panel.video(batch)
    post_id = panel.post(photo, video)
    html = part(panel.get(f"/art/posts/{post_id}"), "art-pieces")
    assert html.count('name="crop"') == 2
    assert html.count('name="facebook_reel"') == 1  # only the video
    panel.send(f"/art/posts/{post_id}/piece", {"asset": video, "facebook_reel": "on"})
    with panel.svc.session_factory() as s:
        item = s.get(ArtPostItem, (post_id, video))
        assert item.facebook_reel and not item.crop
    panel.work()
    state = panel.get(f"/art/posts/{post_id}/state")
    assert "02-reel.mp4" in state


def test_long_video_and_mixed_carousel_are_explained(panel, batch):
    reel = panel.post(panel.video(batch, 95, size=(64, 48), fps=2, tone=None))
    assert "1:30" in text(panel.get(f"/art/posts/{reel}/state"))
    mixed = panel.post(panel.photo(batch), panel.video(batch))
    assert "Facebook" in text(panel.get(f"/art/posts/{mixed}/state"))


# --- approve -----------------------------------------------------------------------------


def test_approve_shows_the_date_and_change_brings_it_back(panel, batch):
    post_id = panel.post(panel.photo(batch))
    url = f"/art/posts/{post_id}"
    refused = panel.send(f"{url}/approve", status=422)
    assert refused.headers["HX-Retarget"] == "#toast" and "texto" in text(refused.text)
    panel.send(f"{url}/text", {"caption": "Una obra", "hashtags": ""})
    assert panel.send(f"{url}/approve").headers["HX-Refresh"] == "true"

    html = panel.get(url)
    assert f"Programada: {SUNDAY}" in text(html)
    assert "Instagram" in text(html) and "Facebook" in text(html) and "Una obra" in text(html)
    assert "<textarea" not in html and "/approve" not in html
    assert SUNDAY in text(panel.get(f"/art/batches/{batch}"))

    panel.send(f"{url}/unapprove")
    html = panel.get(url)
    assert "<textarea" in html and "/approve" in html
    with panel.svc.session_factory() as s:
        assert s.scalars(select(ArtPublication)).all() == []


def test_an_old_tab_does_not_take_the_approval_away(panel, batch):
    piece = panel.photo(batch)
    post_id = panel.post(piece)
    url = f"/art/posts/{post_id}"
    posts.set_text(panel.svc, post_id, "Una obra", [], {})
    posts.approve_post(panel.svc, post_id)
    for path, data in (
        ("text", {"caption": "Otro texto"}),
        ("plan", {"networks": ["instagram"], "when": ""}),
        ("piece", {"asset": piece, "crop": "on"}),
        ("prepare", {}),
    ):
        assert "Cambiar" in text(panel.send(f"{url}/{path}", data, 422).text)
    row = panel.row(post_id)
    assert row.state is ArtState.approved and row.caption == "Una obra"


def test_a_failed_copy_says_why_and_can_be_repeated(panel, batch, monkeypatch):
    piece = panel.photo(batch)
    post_id = posts.create_post(panel.svc, batch, [piece])
    good = posts.fit_photo

    def broken(*args, **kw):
        raise ArtError("No pude leer <la> foto")

    monkeypatch.setattr(posts, "fit_photo", broken)
    posts.prepare_post(panel.svc, post_id)
    state = panel.get(f"/art/posts/{post_id}/state")
    assert "No pude leer &lt;la&gt; foto" in state and "hx-get" not in state
    monkeypatch.setattr(posts, "fit_photo", good)
    panel.send(f"/art/posts/{post_id}/prepare")
    panel.work()
    assert panel.row(post_id).state is ArtState.ready


def test_what_started_to_go_out_is_read_only(panel, batch):
    post_id = panel.post(panel.photo(batch))
    url = f"/art/posts/{post_id}"
    posts.set_text(panel.svc, post_id, "Una obra", [], {})
    posts.approve_post(panel.svc, post_id)
    with panel.svc.session_factory() as s:
        for row in s.scalars(select(ArtPublication)):
            row.status = PubStatus.published
            row.url = f"https://example.com/{row.network.value}"
            row.published_at = panel.svc.clock() + timedelta(minutes=1)
        s.commit()
    html = panel.get(url)
    assert 'href="https://example.com/instagram"' in html and "Publicada" in text(html)
    for action in ("approve", "unapprove", "delete", "items"):
        assert f"{url}/{action}" not in html
    for action in ("unapprove", "delete"):
        assert "public" in text(panel.send(f"{url}/{action}", status=422).text)


def test_delete_goes_back_to_the_batch(panel, batch):
    piece = panel.photo(batch)
    post_id = panel.post(piece)
    html = panel.get(f"/art/posts/{post_id}")
    assert re.search(rf'hx-post="/art/posts/{post_id}/delete"[^>]*data-confirm=', html, re.DOTALL)
    answer = panel.send(f"/art/posts/{post_id}/delete")
    assert answer.headers["HX-Redirect"] == f"/art/batches/{batch}"
    assert f'value="{piece}"' in part(panel.get(f"/art/batches/{batch}"), "art-free")


def test_account_page_lists_what_needs_him(panel, batch):
    post_id = panel.post(panel.photo(batch))
    create_batch(panel.svc, "marca_ia")
    html = panel.get("/art/marca_uno")
    assert f'href="/art/posts/{post_id}"' in part(html, "art-review")
    assert f'href="/art/batches/{batch}"' in html and "retrato, acuarela 23x30" in html
    assert f'href="/art/batches/{batch}"' not in panel.get("/art/marca_ia")


# --- safety ------------------------------------------------------------------------------


def test_ids_of_another_batch_and_paths_are_refused(panel, batch):
    other = create_batch(panel.svc, "marca_uno")
    mine, foreign = panel.photo(batch), panel.photo(other)
    post_id = panel.post(mine)
    url = f"/art/posts/{post_id}"
    panel.send(f"/art/batches/{batch}/posts", {"mode": "one", "asset": [foreign]}, 422)
    panel.send(f"{url}/items", {"do": "add", "asset": foreign}, 422)
    panel.send(f"{url}/piece", {"asset": foreign, "crop": "on"}, 422)
    names = ("..%2F..%2Foriginals", "../../originals", "02.jpg", "01.JPG", "final.mp4", ".")
    for name in names:
        assert panel.http.get(f"{url}/files/{name}").status_code == 404, name
    for path in ("/art/batches/no", "/art/posts/no", "/art/posts/no/state"):
        panel.get(path, 404)
    for path in ("/art/batches/no/assets", "/art/posts/no/approve", "/art/posts/no/text"):
        panel.send(path, status=404)
    panel.send("/art/otra/batches", status=404)
    with panel.svc.session_factory() as s:
        assert {b.id for b in s.scalars(select(ArtBatch))} == {batch, other}


def test_an_account_removed_from_the_settings_disappears(panel, batch):
    post_id = panel.post(panel.photo(batch))
    panel.svc.settings.art_accounts = {"marca_ia": "Página IA"}
    for path in (f"/art/batches/{batch}", f"/art/posts/{post_id}", "/art/marca_uno"):
        panel.get(path, 404)


def test_nothing_in_art_ends_in_manual_work(panel, batch):
    video, photo = panel.video(batch), panel.photo(batch)
    reel, single = panel.post(video), panel.post(photo)
    posts.set_text(panel.svc, single, "Una obra", [], {})
    posts.approve_post(panel.svc, single)
    pages = ["/art/marca_uno", f"/art/batches/{batch}"]
    pages += [f"/art/posts/{p}" for p in (reel, single)]
    for page in pages:
        words = text(panel.get(page)).lower()
        for banned in ("a mano", "desde la app", "manual", "súbela tú"):
            assert banned not in words, (page, banned)
