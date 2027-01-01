"""Panel of the draft with AI visuals: Crear, the scenes card, and the Google plan in Estado."""

from __future__ import annotations

import html as html_lib
import re

import pytest
from ai_support import add_note, add_picture, mark_ai
from conftest import NOW
from fastapi.testclient import TestClient
from sqlalchemy import select

from bscode_studio.db.models import Draft, Job, LocalIdea
from bscode_studio.db.session import record_event
from bscode_studio.doctor import Check
from bscode_studio.domain.enums import DraftState
from bscode_studio.jobs.queue import JobQueue
from bscode_studio.pipeline.batch import run_batch
from bscode_studio.pipeline.visuals import engines_of
from bscode_studio.visuals.plan import GooglePlan, load_plan
from bscode_studio.visuals.spec import Engine, VisualError
from bscode_studio.web import app as web_app
from bscode_studio.web.routes.status import friendly_error

BASE = "http://127.0.0.1"
HX = {"HX-Request": "true"}
PNG = ("mia.png", b"\x89PNG\r\n\x1a\n" + b"0" * 64, "image/png")


@pytest.fixture
def panel(make_svc, monkeypatch):
    """One ordinary draft waiting for the voice and two radar ideas left, "b" and "c"."""
    monkeypatch.setattr(web_app, "run_checks", lambda settings: [Check("ffmpeg", True, "ok")])
    svc = make_svc({"a": ["sql"], "b": ["python"], "c": ["git"]})
    svc.settings.drafts_per_batch = 1
    (draft_id,) = run_batch(svc, NOW)
    queue = JobQueue(svc.session_factory, media_dir=svc.settings.media_dir)  # never started
    app = web_app.create_app(svc, queue, io_queue=queue)
    return svc, draft_id, TestClient(app, base_url=BASE, headers={"Origin": BASE})


@pytest.fixture
def ai_panel(panel):
    svc, draft_id, client = panel
    mark_ai(svc, draft_id, "gemini", "huggingface")
    add_picture(svc, draft_id)
    return svc, draft_id, client


def _jobs(svc) -> list[str]:
    with svc.session_factory() as s:
        return [j.kind for j in s.scalars(select(Job))]


def _state(svc, draft_id, state) -> None:
    with svc.session_factory() as s:
        s.get(Draft, draft_id).state = state
        s.commit()


def _section(html: str, element_id: str) -> str:
    parts = html.split(f'id="{element_id}"', 1)
    return parts[1].split("</section>", 1)[0] if len(parts) == 2 else ""


def _text(html: str) -> str:
    return " ".join(html_lib.unescape(re.sub(r"<[^>]+>", " ", html)).split())


def _inputs(html: str, name: str) -> list[str]:
    return [i for i in re.findall(r"<input[^>]*>", html) if f'name="{name}"' in i]


def _create(client, **data):
    return client.post("/ai-drafts", data=data, headers=HX)


# --- Crear -----------------------------------------------------------------------------


def test_crear_offers_the_draft_first(panel):
    _, _, client = panel
    links = re.findall(r'class="create-card" href="([^"]+)"', client.get("/create").text)
    assert links[0] == "/create/ai"
    assert len(links) == 4


def test_the_form_lists_his_ideas_first_and_the_engines_ticked(panel):
    svc, _, client = panel
    with svc.session_factory() as s:
        s.add(
            LocalIdea(
                id="mine",
                platform="youtube",
                content_line="educacion",
                title_hint="Mi <b>idea</b>",
            )
        )
        s.commit()
    html = client.get("/create/ai").text
    ideas = _inputs(html, "idea")
    assert len(ideas) == 3
    assert 'value="manual:mine"' in ideas[0]
    assert ["checked" in i for i in ideas] == [True, False, False]
    assert "Mi &lt;b&gt;idea" in html
    assert 'value="radar:a"' not in html  # it already has a draft
    engines = _inputs(html, "engines")
    names = [re.search(r'value="(\w+)"', e)[1] for e in engines]
    assert names == ["claude", "gemini", "huggingface"]
    assert all("checked" in e for e in engines)


def test_higgsfield_is_shown_off_with_the_reason(panel):
    _, _, client = panel
    html = client.get("/create/ai").text
    (box,) = [i for i in re.findall(r"<input[^>]*>", html) if "disabled" in i]
    assert 'type="checkbox"' in box
    assert "Higgsfield" in _text(html) and "Pide un plan de pago" in _text(html)


def test_without_ideas_it_sends_him_to_write_one(panel):
    svc, _, client = panel
    svc.settings.drafts_per_batch = 5
    run_batch(svc, NOW)
    html = client.get("/create/ai").text
    assert _inputs(html, "idea") == []
    assert 'href="/create/idea"' in html
    assert 'action="/ai-drafts"' not in html


def test_a_broken_radar_does_not_break_the_page(panel, monkeypatch):
    svc, _, client = panel

    def broken(*_):
        raise RuntimeError("radar.db is locked")

    monkeypatch.setattr(svc.radar, "fetch_new", broken)
    res = client.get("/create/ai")
    assert res.status_code == 200
    assert "radar.db" not in res.text


def test_creating_opens_the_draft_and_queues_the_job(panel):
    svc, _, client = panel
    res = _create(client, idea="radar:b", engines=["gemini", "huggingface"])
    assert res.status_code == 200
    draft_id = res.headers["HX-Redirect"].rsplit("/", 1)[1]
    assert engines_of(svc, draft_id) == {Engine.gemini, Engine.huggingface}
    assert _jobs(svc) == ["ai_draft"]
    page = client.get(f"/drafts/{draft_id}")
    assert page.status_code == 200
    plain = client.post(
        "/ai-drafts", data={"idea": "radar:c", "engines": "gemini"}, follow_redirects=False
    )
    assert plain.status_code == 303 and plain.headers["location"].startswith("/drafts/")


def test_a_second_tap_does_not_make_another_draft(panel):
    svc, _, client = panel
    assert _create(client, idea="radar:b", engines="gemini").status_code == 200
    assert _create(client, idea="radar:b", engines="gemini").status_code == 409
    assert _jobs(svc) == ["ai_draft"]


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"idea": "radar:b"},
        {"engines": "gemini"},
        {"idea": "radar:b", "engines": "higgsfield"},
        {"idea": "radar:b", "engines": ["gemini", "otro"]},
        {"idea": "b", "engines": "gemini"},
    ],
)
def test_an_incomplete_form_is_refused(panel, data):
    svc, _, client = panel
    assert _create(client, **data).status_code == 422
    assert _jobs(svc) == []


# --- the scenes of the draft --------------------------------------------------------------


def test_only_ai_drafts_have_the_scenes_card(panel):
    svc, draft_id, client = panel
    assert _section(client.get(f"/drafts/{draft_id}").text, "ai-scenes") == ""
    mark_ai(svc, draft_id, "gemini")
    assert "Escenas con IA" in _text(_section(client.get(f"/drafts/{draft_id}").text, "ai-scenes"))


def test_a_scene_shows_its_picture_its_engine_and_the_three_buttons(ai_panel):
    _, draft_id, client = ai_panel
    card = _section(client.get(f"/drafts/{draft_id}").text, "ai-scenes")
    url = f"/drafts/{draft_id}/visuals/b1"
    assert f'src="{url}' in card
    assert "Gemini" in _text(card)
    for action in ("redo", "upload", "remove"):
        assert f'hx-post="{url}/{action}"' in card
    for label in ("Otra imagen", "Subir la mía", "Quitar"):
        assert label in _text(card)
    assert "b3/redo" not in card  # a code scene cannot carry a picture


def test_a_scene_without_picture_says_why_and_can_ask_for_one(panel):
    svc, draft_id, client = panel
    mark_ai(svc, draft_id, "gemini")
    add_note(svc, draft_id, "b1", "Gemini ya no tiene cuota por ahora.")
    card = _section(client.get(f"/drafts/{draft_id}").text, "ai-scenes")
    assert "Gemini ya no tiene cuota por ahora." in _text(card)
    assert "Crear imagen" in _text(card) and "Quitar" not in _text(card)
    assert "scene-thumb" not in card


def test_the_card_is_also_in_revisar(ai_panel):
    svc, draft_id, client = ai_panel
    (svc.media_dir(draft_id) / "final.mp4").write_bytes(b"x")
    _state(svc, draft_id, DraftState.ready_for_review)
    html = client.get(f"/drafts/{draft_id}?paso=revisar").text
    assert "visuals/b1/redo" in _section(html, "ai-scenes")


def test_when_it_cannot_change_it_says_why_and_has_no_buttons(ai_panel):
    svc, draft_id, client = ai_panel
    (svc.media_dir(draft_id) / "final.mp4").write_bytes(b"x")
    _state(svc, draft_id, DraftState.rejected)
    card = _section(client.get(f"/drafts/{draft_id}?paso=revisar").text, "ai-scenes")
    assert "no admite cambios" in _text(card)
    assert "hx-post" not in card


def test_the_picture_is_served_and_nothing_else(ai_panel):
    svc, draft_id, client = ai_panel
    res = client.get(f"/drafts/{draft_id}/visuals/b1")
    assert res.status_code == 200
    assert res.headers["content-type"] == "image/jpeg"
    for path in ("b2", "visuals.json", "..%2f..%2fstudio.db", "b1.jpg"):
        assert client.get(f"/drafts/{draft_id}/visuals/{path}").status_code == 404
    assert client.get("/drafts/nope/visuals/b1").status_code == 404


@pytest.mark.parametrize("action", ["redo", "remove"])
def test_changing_a_scene_goes_through_the_queue(ai_panel, action):
    svc, draft_id, client = ai_panel
    res = client.post(f"/drafts/{draft_id}/visuals/b1/{action}", headers=HX)
    assert res.status_code == 202
    assert _jobs(svc) == ["visual"]
    assert 'hx-get="/jobs/' in res.text


def test_a_second_change_waits_for_the_first(ai_panel):
    """A double tap would spend the free quota twice."""
    svc, draft_id, client = ai_panel
    url = f"/drafts/{draft_id}/visuals/b1"
    assert client.post(f"{url}/redo", headers=HX).status_code == 202
    assert client.post(f"{url}/redo", headers=HX).status_code == 409
    assert client.post(f"{url}/upload", files={"file": PNG}, headers=HX).status_code == 409
    assert _jobs(svc) == ["visual"]


def test_his_own_file_is_kept_until_the_job_uses_it_and_then_deleted(ai_panel, monkeypatch):
    svc, draft_id, client = ai_panel
    jobs, seen = [], []
    queue = client.app.state.queue
    real = queue.submit
    monkeypatch.setattr(
        queue, "submit", lambda kind, d, fn: jobs.append(fn) or real(kind, d, lambda: None)
    )
    monkeypatch.setattr(
        "bscode_studio.pipeline.visual_edits.replace_visual",
        lambda svc, d, beat, path: seen.append((d, beat, path, path.read_bytes())),
    )
    url = f"/drafts/{draft_id}/visuals/b1/upload"
    assert client.post(url, files={"file": PNG}, headers=HX).status_code == 202
    jobs[0]()
    ((d, beat, path, body),) = seen
    assert (d, beat, path.suffix, body) == (draft_id, "b1", ".png", PNG[1])
    assert path.is_relative_to(svc.settings.data_dir)
    assert not path.exists()


@pytest.mark.parametrize(
    "file",
    [("x.exe", b"MZ", "application/x-msdownload"), ("x.png", b"", "image/png"), None],
)
def test_a_wrong_or_empty_upload_is_refused(ai_panel, file):
    svc, draft_id, client = ai_panel
    files = {"file": file} if file else {"other": PNG}
    res = client.post(f"/drafts/{draft_id}/visuals/b1/upload", files=files, headers=HX)
    assert res.status_code == 422
    assert _jobs(svc) == []


def test_an_upload_over_200_mb_is_refused_before_reading_it(ai_panel):
    svc, draft_id, client = ai_panel
    res = client.post(
        f"/drafts/{draft_id}/visuals/b1/upload",
        content=b"x",
        headers=HX | {"Content-Length": str(201 * 1024 * 1024), "Content-Type": "image/png"},
    )
    assert res.status_code == 422
    assert "200 MB" in html_lib.unescape(res.text)


def test_changes_are_refused_when_they_make_no_sense(ai_panel):
    svc, draft_id, client = ai_panel
    base = f"/drafts/{draft_id}/visuals"
    assert client.post("/drafts/nope/visuals/b1/redo", headers=HX).status_code == 404
    assert client.post(f"{base}/b3/redo", headers=HX).status_code == 404  # a code scene
    assert client.post(f"{base}/b99/remove", headers=HX).status_code == 404
    _state(svc, draft_id, DraftState.processing_voice)
    assert client.post(f"{base}/b1/redo", headers=HX).status_code == 409
    assert _jobs(svc) == []


def test_the_reason_of_a_failed_job_reaches_him():
    raw = f"{VisualError.__name__}: Hugging Face no respondió."
    assert friendly_error(raw) == "Hugging Face no respondió."
    assert friendly_error("QuotaExhausted: Sin cuota.") == "Sin cuota."


# --- Estado ------------------------------------------------------------------------------


def test_he_changes_his_google_plan_in_estado(panel):
    svc, _, client = panel
    card = _section(client.get("/status").text, "ai-plan")
    assert "Imágenes con IA" in _text(card)
    pressed = re.findall(r'<button[^>]*?aria-pressed="(\w+)"[^>]*>\s*(AI \w+)', card, re.S)
    assert pressed == [("true", "AI Pro"), ("false", "AI Plus")]
    res = client.post("/ai-plan", data={"plan": "plus"}, headers=HX)
    assert res.status_code == 200
    assert load_plan(svc.settings.data_dir) is GooglePlan.plus
    assert re.search(r'aria-pressed="true"[^>]*>\s*AI Plus', res.text, re.S)
    assert 'id="ai-plan"' in res.text


def test_an_unknown_plan_changes_nothing(panel):
    svc, _, client = panel
    for data in ({"plan": "ultra"}, {}):
        assert client.post("/ai-plan", data=data, headers=HX).status_code == 422
    assert load_plan(svc.settings.data_dir) is GooglePlan.pro


def test_the_estado_card_says_what_the_plan_allows(panel):
    svc, _, client = panel
    pro = _text(_section(client.get("/status").text, "ai-plan"))
    client.post("/ai-plan", data={"plan": "plus"}, headers=HX)
    plus = _text(_section(client.get("/status").text, "ai-plan"))
    assert "hasta 3 imágenes de Gemini por borrador" in pro
    assert "1 imagen de Gemini por borrador" in plus


def test_other_sites_cannot_press_the_buttons(ai_panel):
    svc, draft_id, client = ai_panel
    evil = {"Origin": "https://evil.example"}
    for url in ("/ai-drafts", "/ai-plan", f"/drafts/{draft_id}/visuals/b1/redo"):
        assert client.post(url, headers=evil).status_code == 403
    assert _jobs(svc) == []


def test_the_failure_note_goes_away_when_the_scene_changes(panel):
    svc, draft_id, client = panel
    mark_ai(svc, draft_id, "gemini")
    add_note(svc, draft_id, "b1", "Falló la imagen.")
    with svc.session_factory() as s:
        record_event(s, draft_id, "visual_changed", {"beat_id": "b1"})
        s.commit()
    assert "Falló la imagen." not in client.get(f"/drafts/{draft_id}").text
