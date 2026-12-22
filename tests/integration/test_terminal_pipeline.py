"""Terminal draft end to end with fakes: panel form -> review, sound options, publishing rules."""

from __future__ import annotations

import io
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

from bscode_studio.authoring.base import AuthorError
from bscode_studio.db.models import Draft, Job, PlatformText, Publication
from bscode_studio.domain.enums import DraftState, Platform, PubStatus
from bscode_studio.jobs.queue import JobQueue
from bscode_studio.pipeline import terminal
from bscode_studio.pipeline.approval import publisher_for
from bscode_studio.pipeline.discard import _idea_status_after
from bscode_studio.pipeline.services import FINAL, THUMB, load_storyboard
from bscode_studio.pipeline.terminal import SoundChoice
from bscode_studio.terminal_art.spec import TerminalArtError
from bscode_studio.voice.clean import _resolve
from bscode_studio.web import app as web_app

BASE = "http://127.0.0.1:8000"


class Renderer:
    def __init__(self):
        self.calls = []

    def __call__(self, script, out, *, brand_dir, poster, audio):
        self.calls.append(audio)
        out.write_bytes(b"mp4 %d" % len(self.calls))
        poster.write_bytes(b"png")
        return out


class ApiPublisher:
    mode = "api"

    def __init__(self, platform):
        self.platform = platform


def ffmpeg(*args) -> None:
    subprocess.run([_resolve("ffmpeg"), "-v", "error", "-y", *map(str, args)], check=True)


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    root = tmp_path_factory.mktemp("media")
    source = ("-f", "lavfi", "-i", "testsrc2=size=160x160:rate=30:duration=3")
    tone = ("-f", "lavfi", "-i", "sine=frequency=300:duration=3")
    ffmpeg(*source, *tone, "-pix_fmt", "yuv420p", root / "clip.mp4")
    ffmpeg(*source, "-pix_fmt", "yuv420p", root / "mute.mp4")
    ffmpeg(*tone, root / "song.mp3")
    Image.linear_gradient("L").save(root / "photo.png")
    return root


@pytest.fixture
def take(media, tmp_path):
    """A private copy of a file: drafts take ownership of what they are given."""

    def _take(name: str) -> Path:
        dst = tmp_path / "in" / name
        dst.parent.mkdir(exist_ok=True)
        dst.write_bytes((media / name).read_bytes())
        return dst

    return _take


def no_fetch(*a, **k):
    raise AssertionError("nothing to download")


def state_of(svc, draft_id):
    with svc.session_factory() as s:
        d = s.get(Draft, draft_id)
        return DraftState(d.state), d.audio_rights, d.error


def test_file_with_its_own_sound_is_ready_and_goes_through_the_api(make_svc, take):
    svc, render = make_svc(), Renderer()
    svc.publishers[Platform.instagram] = ApiPublisher(Platform.instagram)
    draft_id = terminal.create_terminal_draft(svc, subject="Olas del mar", file=take("clip.mp4"))
    terminal.build_terminal_draft(svc, draft_id, fetch=no_fetch, render=render)
    assert state_of(svc, draft_id) == (DraftState.ready_for_review, "original", None)
    mdir = svc.media_dir(draft_id)
    assert (mdir / FINAL).is_file() and (mdir / THUMB).is_file()
    assert (mdir / "art" / "olas.py").is_file() and (mdir / "art" / "olas.webp").is_file()
    assert render.calls[0].path.name == "upload.mp4"
    with svc.session_factory() as s:
        draft = s.get(Draft, draft_id)
        assert publisher_for(svc, draft, Platform.instagram).mode == "api"
        assert _idea_status_after(draft) == "discarded"
        assert not load_storyboard(draft.storyboard_json).sound
        assert len(list(s.scalars(select(PlatformText)))) == len(Platform)
        assert not list(s.scalars(select(Publication)))  # nothing is published by itself


@pytest.mark.parametrize(
    ("file", "sound"), [("photo.png", "reference"), ("mute.mp4", "reference"), ("clip.mp4", "none")]
)
def test_without_sound_instagram_and_facebook_are_manual(make_svc, take, file, sound):
    svc, render = make_svc(), Renderer()
    svc.publishers[Platform.facebook] = ApiPublisher(Platform.facebook)
    draft_id = terminal.create_terminal_draft(svc, file=take(file), sound=SoundChoice(sound))
    terminal.build_terminal_draft(svc, draft_id, fetch=no_fetch, render=render)
    assert render.calls == [None]
    assert state_of(svc, draft_id)[:2] == (DraftState.ready_for_review, "library_only")
    with svc.session_factory() as s:
        assert publisher_for(svc, s.get(Draft, draft_id), Platform.facebook).mode == "manual"


def test_links_are_downloaded_once_and_the_song_starts_where_asked(make_svc, media):
    svc, render, asked = make_svc(), Renderer(), []

    def fetch(url, folder, *, audio_only=False):
        asked.append((url, audio_only))
        folder.mkdir(parents=True)
        out = folder / ("download.mp3" if audio_only else "download.mp4")
        out.write_bytes((media / ("song.mp3" if audio_only else "clip.mp4")).read_bytes())
        return out

    draft_id = terminal.create_terminal_draft(
        svc,
        link="https://youtu.be/abc",
        start="0:01",
        sound=SoundChoice("link", link="https://youtu.be/song", start="0:01"),
    )
    terminal.build_terminal_draft(svc, draft_id, fetch=fetch, render=render)
    assert asked == [("https://youtu.be/abc", False), ("https://youtu.be/song", True)]
    assert render.calls[0].start == 1.0 and render.calls[0].path.name == "download.mp3"
    terminal.rebuild_terminal_draft(svc, draft_id, fetch=fetch, render=render)
    assert len(asked) == 2


def test_changing_the_sound_keeps_the_texts_and_a_failure_keeps_the_video(make_svc, take):
    svc, render = make_svc(), Renderer()
    draft_id = terminal.create_terminal_draft(svc, file=take("clip.mp4"))
    terminal.build_terminal_draft(svc, draft_id, render=render)
    with svc.session_factory() as s:
        s.get(PlatformText, (draft_id, Platform.tiktok)).body_es = "Mi texto"
        s.commit()
    terminal.change_options(
        svc, draft_id, start="", sound=SoundChoice("file", file=take("song.mp3"))
    )
    terminal.rebuild_terminal_draft(svc, draft_id, render=render)
    assert render.calls[-1].path.name == "upload.mp3"
    # the uploaded song is reused when only its start changes
    terminal.change_options(svc, draft_id, start="", sound=SoundChoice("file", start="0:01"))
    terminal.rebuild_terminal_draft(svc, draft_id, render=render)
    assert render.calls[-1].start == 1.0
    with svc.session_factory() as s:
        assert s.get(PlatformText, (draft_id, Platform.tiktok)).body_es == "Mi texto"

    def broken(*a, **k):
        raise TerminalArtError("El sitio pide iniciar sesión")

    terminal.change_options(
        svc, draft_id, start="", sound=SoundChoice("link", link="https://youtu.be/x")
    )
    with pytest.raises(TerminalArtError):
        terminal.rebuild_terminal_draft(svc, draft_id, fetch=broken, render=render)
    state, _, error = state_of(svc, draft_id)
    assert state is DraftState.ready_for_review and "iniciar sesión" in error
    assert (svc.media_dir(draft_id) / FINAL).read_bytes() == b"mp4 3"


def test_a_failed_link_fails_the_draft_with_its_reason(make_svc):
    svc = make_svc()

    def broken(*a, **k):
        raise TerminalArtError("El sitio pide iniciar sesión")

    draft_id = terminal.create_terminal_draft(svc, link="https://www.instagram.com/reel/x/")
    with pytest.raises(TerminalArtError):
        terminal.build_terminal_draft(svc, draft_id, fetch=broken, render=Renderer())
    assert state_of(svc, draft_id)[0] is DraftState.failed
    assert state_of(svc, draft_id)[2] == "El sitio pide iniciar sesión"


def test_the_draft_does_not_depend_on_the_author(make_svc, take):
    class Down:
        name = "down"

        def describe_reference(self, image, hint="", error=None):
            assert image.startswith(b"\xff\xd8") and hint == "Un gato"
            raise AuthorError("no quota")

    svc = make_svc(author=Down())
    draft_id = terminal.create_terminal_draft(svc, subject="Un gato", file=take("photo.png"))
    terminal.build_terminal_draft(svc, draft_id, render=Renderer())
    assert state_of(svc, draft_id)[0] is DraftState.ready_for_review
    assert (svc.media_dir(draft_id) / "art" / "gato.py").is_file()


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"link": "https://example.com/a.mp4"},
        {"link": "https://youtu.be/a", "start": "abc"},
        {"link": "https://youtu.be/a", "sound": SoundChoice("link", link="https://example.com")},
        {"link": "https://youtu.be/a", "sound": SoundChoice("file")},
        {"link": "https://youtu.be/a", "sound": SoundChoice("otro")},
    ],
)
def test_bad_requests_leave_no_draft(make_svc, bad):
    svc = make_svc()
    with pytest.raises(TerminalArtError):
        terminal.create_terminal_draft(svc, **bad)
    with svc.session_factory() as s:
        assert not list(s.scalars(select(Draft)))


# --- panel ---------------------------------------------------------------------------------


@pytest.fixture
def panel(make_svc, monkeypatch):
    svc, render = make_svc(), Renderer()
    build = terminal.build_terminal_draft
    monkeypatch.setattr(
        terminal, "build_terminal_draft", lambda s, d: build(s, d, no_fetch, render)
    )
    queue = JobQueue(svc.session_factory, media_dir=svc.settings.media_dir)
    queue.start()
    app = web_app.create_app(svc, queue, io_queue=JobQueue(svc.session_factory))
    yield svc, queue, TestClient(app, base_url=BASE, headers={"Origin": BASE, "HX-Request": "true"})
    queue.stop()


def wait_idle(svc, draft_id):
    import time

    for _ in range(300):
        with svc.session_factory() as s:
            jobs = list(s.scalars(select(Job).where(Job.draft_id == draft_id)))
            if jobs and all(j.status.value in ("done", "failed") for j in jobs):
                return [j.status.value for j in jobs]
        time.sleep(0.1)
    raise AssertionError("job did not finish")


def test_panel_uploads_creates_and_changes_the_sound(panel, media):
    svc, _, client = panel
    form = client.get("/create/art").text
    assert "Arte en terminal" in form and "Sin sonido, lo añado al publicar" in form
    files = {"file": ("Ref.MP4", (media / "clip.mp4").read_bytes(), "video/mp4")}
    res = client.post("/terminal", data={"subject": "Olas", "sound": "none"}, files=files)
    assert res.status_code == 200, res.text
    url = res.headers["HX-Redirect"]
    draft_id = url.rsplit("/", 1)[1]
    assert wait_idle(svc, draft_id) == ["done"]
    page = client.get(url).text
    assert "Video final en bucle" in page and "Cambiar momento o sonido" in page
    assert "teleprompter" not in page and "Regenerar borrador" not in page
    assert not any((svc.settings.data_dir / "tmp").iterdir())

    files = {"sound_file": ("s.mp3", (media / "song.mp3").read_bytes(), "audio/mpeg")}
    res = client.post(f"/drafts/{draft_id}/terminal", data={"sound": "file"}, files=files)
    assert res.status_code == 202
    assert wait_idle(svc, draft_id) == ["done", "done"]
    assert "ya lleva sonido" in client.get(f"{url}?paso=publicar").text
    assert state_of(svc, draft_id)[1] == "original"


def test_panel_explains_bad_files_without_creating_a_draft(panel):
    svc, _, client = panel
    cases = [
        ({"file": ("x.exe", b"MZ", "application/octet-stream")}, {}, "Ese tipo de archivo"),
        ({"file": ("x.png", b"nope", "image/png")}, {}, "sube un video, un GIF"),
        ({"file": ("x.png", io.BytesIO(b""), "image/png")}, {}, "vacío"),
        ({"file": ("", b"", "application/octet-stream")}, {}, "Sube un archivo"),
        (None, {"link": "https://example.com/x"}, "Solo acepto links"),
    ]
    for files, data, message in cases:
        res = client.post("/terminal", data={"sound": "none", **data}, files=files)
        assert res.status_code == 422 and message in res.text, (files, res.text)
    with svc.session_factory() as s:
        assert not list(s.scalars(select(Draft)))


def test_panel_refuses_to_redo_a_scheduled_video(panel, media):
    svc, _, client = panel
    files = {"file": ("a.png", (media / "photo.png").read_bytes(), "image/png")}
    draft_id = client.post("/terminal", files=files).headers["HX-Redirect"].rsplit("/", 1)[1]
    wait_idle(svc, draft_id)
    with svc.session_factory() as s:
        s.add(
            Publication(
                draft_id=draft_id,
                platform=Platform.youtube,
                status=PubStatus.scheduled,
                adapter="api",
            )
        )
        s.commit()
    assert client.post(f"/drafts/{draft_id}/terminal", data={"sound": "none"}).status_code == 409
    assert client.post("/drafts/nope/terminal", data={"sound": "none"}).status_code == 404
