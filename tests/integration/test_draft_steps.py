"""The draft page as steps (Grabar/Crear, Revisar, Publicar) and publishing in one go."""

from __future__ import annotations

import html as html_lib
import json
import re
import threading
from dataclasses import asdict
from datetime import UTC, datetime, timedelta

import pytest
from conftest import NOW
from fastapi.testclient import TestClient
from sqlalchemy import select

from bscode_studio.db.models import Draft, Job, Publication
from bscode_studio.domain.enums import DraftState, Platform, PubStatus
from bscode_studio.jobs.queue import JobQueue
from bscode_studio.pipeline import terminal
from bscode_studio.pipeline.batch import run_batch
from bscode_studio.pipeline.platforms import paused_platforms, set_paused
from bscode_studio.web import app as web_app
from bscode_studio.web.routes import drafts as drafts_routes

BASE = "http://127.0.0.1"
HX = {"HX-Request": "true"}
CLOCK = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)  # 06:00 in Honduras
WHEN = "2026-11-25T18:00"
LIVE, READY, APPROVED = PubStatus.published, DraftState.ready_for_review, DraftState.approved
YT, IG, FB, TT = Platform.youtube, Platform.instagram, Platform.facebook, Platform.tiktok


@pytest.fixture
def env(make_svc):
    svc = make_svc({"a": ["sql"]}, clock=lambda: CLOCK)
    (draft_id,) = run_batch(svc, NOW)
    queue = JobQueue(svc.session_factory, media_dir=svc.settings.media_dir)  # never started
    io_queue = JobQueue(svc.session_factory)
    io_queue.start()
    app = web_app.create_app(svc, queue, io_queue=io_queue)
    yield svc, draft_id, TestClient(app, base_url=BASE, headers={"Origin": BASE}), io_queue
    io_queue.stop()


def _set(svc, draft_id, state, line=None, final=True, **pubs):
    if line == terminal.LINE:
        request = svc.media_dir(draft_id) / terminal.REQUEST
        request.write_text(json.dumps(asdict(terminal.TerminalRequest())), encoding="utf-8")
    if final:
        for name in ("final.mp4", "thumb.png"):
            (svc.media_dir(draft_id) / name).write_bytes(b"x" * 64)
    with svc.session_factory() as s:
        d = s.get(Draft, draft_id)
        d.state = state
        if line:
            d.content_line = line
        for name, status in pubs.items():
            s.add(
                Publication(
                    draft_id=draft_id,
                    platform=Platform(name),
                    status=status,
                    adapter="api",
                    scheduled_at=CLOCK + timedelta(hours=8),
                    url=f"https://example.com/{name}" if status is LIVE else None,
                )
            )
        s.commit()


def _pubs(svc, draft_id):
    with svc.session_factory() as s:
        rows = s.scalars(select(Publication).where(Publication.draft_id == draft_id))
        return {Platform(p.platform): p for p in rows}


def _jobs(svc):
    with svc.session_factory() as s:
        return list(s.scalars(select(Job)))


def _form(when=WHEN, **nets):
    """Fields of the publish form: _form(youtube=None, tiktok="2026-…")."""
    data = {}
    for name, at in nets.items():
        data[f"red_{name}"] = "1"
        data[f"hora_{name}"] = at or when
    return data


def _text(markup: str) -> str:
    return " ".join(html_lib.unescape(re.sub(r"<[^>]+>", " ", markup)).split())


def _steps(page: str) -> list[tuple[str, str]]:
    """[(label, "actual" | "enlace" | "cerrado")] in order."""
    stepper = page.split('class="stepper"', 1)[1].split("</ol>", 1)[0]
    out = []
    for tag, attrs, body in re.findall(r"<(a|span) ([^>]*class=\"step-link[^>]*)>(.*?)</li>",
                                       stepper, re.S):  # fmt: skip
        label = re.search(r'class="step-label">([^<]+)<', body)[1].strip()
        if tag == "span":
            assert 'aria-disabled="true"' in attrs
            out.append((label, "cerrado"))
        else:
            out.append((label, "actual" if 'aria-current="step"' in attrs else "enlace"))
    return out


def _row(page: str, platform: Platform) -> str:
    return page.split(f'id="net-{platform.value}"', 1)[1].split("</li>", 1)[0]


def _checkbox(page: str, platform: Platform) -> str | None:
    m = re.search(rf'<input[^>]*name="red_{platform.value}"[^>]*>', page)
    return m[0] if m else None


# --- the steps ---------------------------------------------------------------------------------


def test_steps_of_a_short(env):
    svc, draft_id, client, _ = env
    url = f"/drafts/{draft_id}"
    assert _steps(client.get(url).text) == [
        ("Grabar", "actual"), ("Revisar", "cerrado"), ("Publicar", "cerrado"),
    ]  # fmt: skip
    _set(svc, draft_id, READY)
    assert _steps(client.get(url).text) == [
        ("Grabar", "enlace"), ("Revisar", "actual"), ("Publicar", "enlace"),
    ]  # fmt: skip
    for step in ("grabar", "revisar", "publicar"):
        page = client.get(f"{url}?paso={step}").text
        assert [s for s, kind in _steps(page) if kind == "actual"] == [step.capitalize()]
        assert f'href="{url}?paso={step}"' in page


@pytest.mark.parametrize(
    ("state", "pubs", "current"),
    [
        (DraftState.processing_voice, {}, "Grabar"),
        (READY, {}, "Revisar"),
        (READY, {"youtube": PubStatus.rejected}, "Revisar"),
        (READY, {"youtube": LIVE}, "Publicar"),
        (APPROVED, {"youtube": PubStatus.scheduled}, "Publicar"),
        (APPROVED, dict.fromkeys(["youtube", "instagram", "facebook", "tiktok"], LIVE), "Publicar"),
        (DraftState.failed, {}, "Grabar"),
        (DraftState.rejected, {}, "Revisar"),
    ],
)
def test_the_page_opens_on_the_step_that_is_next(env, state, pubs, current):
    svc, draft_id, client, _ = env
    _set(svc, draft_id, state, final=state is not DraftState.processing_voice, **pubs)
    steps = _steps(client.get(f"/drafts/{draft_id}").text)
    assert [s for s, kind in steps if kind == "actual"] == [current]


def test_a_step_that_is_not_open_yet_falls_back(env):
    _, draft_id, client, _ = env
    for step in ("publicar", "revisar", "nada", ""):
        r = client.get(f"/drafts/{draft_id}?paso={step}")
        assert r.status_code == 200 and _steps(r.text)[0] == ("Grabar", "actual"), step


@pytest.mark.parametrize("line", ["lyrics", "terminal"])
def test_lyrics_and_art_are_created_not_recorded(env, line):
    svc, draft_id, client, _ = env
    _set(svc, draft_id, DraftState.authoring, line=line, final=False)
    assert _steps(client.get(f"/drafts/{draft_id}").text)[0] == ("Crear", "actual")
    _set(svc, draft_id, READY)
    page = client.get(f"/drafts/{draft_id}").text
    assert _steps(page) == [("Creado", "enlace"), ("Revisar", "actual"), ("Publicar", "enlace")]
    assert "Grabar" not in page and "teleprompter" not in page


def test_each_step_shows_only_its_own(env):
    svc, draft_id, client, _ = env
    _set(svc, draft_id, READY)
    marks = {
        "grabar": ['id="teleprompter"', "data-recorder"],
        "revisar": ["<video", 'id="beats"'],
        "publicar": ['id="publish-form"', 'role="tablist"', 'id="net-youtube"'],
    }
    for step in marks:
        page = client.get(f"/drafts/{draft_id}?paso={step}").text
        for other, elements in marks.items():
            for element in elements:
                if step == "grabar" and element == "<video":
                    continue  # the silent preview may be offered there, folded
                assert (element in page) is (other == step), (step, element)


def test_the_header_poll_keeps_the_step(env):
    svc, draft_id, client, _ = env
    _set(svc, draft_id, DraftState.processing_voice, final=False)
    page = client.get(f"/drafts/{draft_id}").text
    (url,) = re.findall(r'hx-get="(/drafts/[^"]+/header[^"]*)" hx-trigger="every 5s"', page)
    assert _steps(client.get(html_lib.unescape(url), headers=HX).text)[0] == ("Grabar", "actual")


# --- Publicar: what it says ----------------------------------------------------------------------


def test_every_open_network_is_ticked_with_its_time(env):
    svc, draft_id, client, _ = env
    _set(svc, draft_id, READY)
    page = client.get(f"/drafts/{draft_id}?paso=publicar").text
    for platform, at in ((YT, "18:00"), (IG, "19:00"), (FB, "19:00"), (TT, "20:00")):
        assert " checked" in _checkbox(page, platform)
        assert f'value="2026-11-24T{at}"' in _row(page, platform)
    assert "Programar en 4 redes" in _text(page)
    assert "Aprobar" not in page


def test_each_network_says_what_will_really_happen(env):
    svc, draft_id, client, _ = env

    class Api:
        mode, native_schedule = "api", False

    svc.publishers[IG] = Api()
    svc.publishers[TT] = Api()
    _set(svc, draft_id, READY)
    page = client.get(f"/drafts/{draft_id}?paso=publicar").text
    assert "Se sube ahora y se hace público a esa hora" in _text(_row(page, YT))
    assert "El panel lo publica a esa hora" in _text(_row(page, IG))
    assert "paquete" in _text(_row(page, FB))
    assert "bandeja de TikTok" in _text(_row(page, TT))
    assert page.count("Se sube ahora") == 1


def test_decided_networks_show_their_state_and_no_form(env):
    svc, draft_id, client, _ = env
    _set(svc, draft_id, APPROVED, **dict.fromkeys(Platform, LIVE))
    page = client.get(f"/drafts/{draft_id}").text
    assert all(_checkbox(page, p) is None for p in Platform)
    assert "Programar en" not in page and "Aprobar" not in page
    assert page.count("https://example.com/") == 4
    assert 'href="/publications"' in page.split("action-bar", 1)[1]


def test_a_paused_network_is_not_offered_but_can_be_resumed_there(env):
    svc, draft_id, client, _ = env
    _set(svc, draft_id, READY)
    set_paused(svc, TT, True)
    page = client.get(f"/drafts/{draft_id}?paso=publicar").text
    assert _checkbox(page, TT) is None and "En pausa" in _text(_row(page, TT))
    assert "Programar en 3 redes" in _text(page)
    assert 'hx-post="/networks/tiktok"' in _row(page, TT)
    r = client.post("/networks/tiktok", data={"paused": "0", "refresh": "1"}, headers=HX)
    assert r.headers["hx-refresh"] == "true" and paused_platforms(svc) == frozenset()


def test_a_network_ruled_out_can_be_ticked_again(env):
    svc, draft_id, client, io_queue = env
    _set(svc, draft_id, READY, youtube=PubStatus.rejected)
    page = client.get(f"/drafts/{draft_id}?paso=publicar").text
    assert " checked" not in _checkbox(page, YT) and "No se publica" in _text(_row(page, YT))
    assert "Programar en 3 redes" in _text(page)
    client.post(f"/drafts/{draft_id}/publish", data=_form(youtube=None), headers=HX)
    io_queue.join()
    assert _pubs(svc, draft_id)[YT].status == PubStatus.scheduled


def test_not_here_leaves_one_network_out_of_this_video(env):
    svc, draft_id, client, _ = env
    _set(svc, draft_id, READY, youtube=LIVE, instagram=LIVE, facebook=LIVE)
    r = client.post(f"/drafts/{draft_id}/platforms/tiktok/reject", headers=HX)
    assert r.status_code == 200
    assert 'id="net-tiktok"' in r.text and " checked" not in _checkbox(r.text, TT)
    assert "No se publica" in _text(r.text) and 'id="net-youtube"' not in r.text
    with svc.session_factory() as s:
        assert s.get(Draft, draft_id).state == APPROVED
    assert paused_platforms(svc) == frozenset()


# --- Publicar: the one button -------------------------------------------------------------------


def test_publish_schedules_the_chosen_networks_with_their_times(env):
    svc, draft_id, client, io_queue = env
    _set(svc, draft_id, READY)
    data = _form(youtube=None, instagram="2026-11-26T09:30") | {"hora_facebook": WHEN}
    r = client.post(f"/drafts/{draft_id}/publish", data=data, headers=HX)
    assert r.status_code == 202 and 'id="job-' in r.text
    io_queue.join()
    pubs = _pubs(svc, draft_id)
    assert set(pubs) == {YT, IG}  # unticked ones stay open, their time is ignored
    assert pubs[YT].scheduled_at == datetime(2026, 11, 26, 0, 0, tzinfo=UTC)
    assert pubs[IG].scheduled_at == datetime(2026, 11, 26, 15, 30, tzinfo=UTC)
    page = client.get(f"/drafts/{draft_id}").text
    assert _checkbox(page, YT) is None and " checked" in _checkbox(page, FB)
    assert "Programar en 2 redes" in _text(page)


def test_a_network_can_be_added_to_a_finished_video(env):
    svc, draft_id, client, io_queue = env
    _set(svc, draft_id, APPROVED, youtube=LIVE, instagram=LIVE, facebook=LIVE)
    page = client.get(f"/drafts/{draft_id}").text
    assert " checked" in _checkbox(page, TT)
    button = page.split('id="publish-button"', 1)[1].split("</button>", 1)[0]
    assert "Programar en TikTok" in button
    assert client.post(f"/drafts/{draft_id}/publish", data=_form(tiktok=None)).status_code == 202
    io_queue.join()
    assert _pubs(svc, draft_id)[TT].status == PubStatus.manual


@pytest.mark.parametrize(
    ("bad", "says"),
    [
        ({"instagram": "2026-11-20T18:00"}, "Instagram: esa hora ya pasó"),
        ({"instagram": "mañana"}, "Instagram: fecha u hora inválida"),
        ({"youtube": "2026-11-24T06:05"}, "15 minutos"),
    ],
)
def test_one_bad_time_schedules_nothing(env, bad, says):
    svc, draft_id, client, _ = env
    _set(svc, draft_id, READY)
    data = _form(youtube=None, instagram=None, facebook=None) | _form(**bad)
    r = client.post(f"/drafts/{draft_id}/publish", data=data, headers=HX)
    assert r.status_code == 422 and says in _text(r.text)
    assert r.headers["hx-retarget"] == "#toast"
    assert _pubs(svc, draft_id) == {} and _jobs(svc) == []


def test_refusals(env):
    svc, draft_id, client, _ = env
    url = f"/drafts/{draft_id}/publish"
    assert client.post(url, data=_form(youtube=None)).status_code == 409  # no voice yet
    _set(svc, draft_id, READY)
    r = client.post(url, data={"hora_youtube": WHEN})
    assert r.status_code == 422 and "al menos una red" in r.text
    set_paused(svc, TT, True)  # paused while the page was open
    r = client.post(url, data=_form(youtube=None, tiktok=None))
    assert r.status_code == 409 and "TikTok está en pausa" in r.text
    del svc.publishers[FB]
    assert client.post(url, data=_form(facebook=None)).status_code == 409
    assert client.post("/drafts/nope/publish", data=_form(youtube=None)).status_code == 404
    assert _pubs(svc, draft_id) == {} and _jobs(svc) == []


def test_everything_already_decided(env):
    svc, draft_id, client, _ = env
    _set(svc, draft_id, APPROVED, **dict.fromkeys(Platform, LIVE))
    r = client.post(f"/drafts/{draft_id}/publish", data=_form(youtube=None), headers=HX)
    assert r.status_code == 409 and _jobs(svc) == []


def test_a_double_tap_is_one_publication_per_network(env):
    svc, draft_id, client, io_queue = env
    _set(svc, draft_id, READY)
    codes = []

    def post():
        data = _form(youtube=None, instagram=None)
        codes.append(client.post(f"/drafts/{draft_id}/publish", data=data).status_code)

    threads = [threading.Thread(target=post) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    io_queue.join()
    assert set(codes) <= {202, 409}, codes
    assert set(_pubs(svc, draft_id)) == {YT, IG}
    assert len(svc.publishers[YT].submits) == 1


def test_a_failed_job_can_be_retried_with_the_same_choices(env, monkeypatch):
    svc, draft_id, client, io_queue = env
    _set(svc, draft_id, READY)
    real = drafts_routes.approval.approve_many

    def boom(*a, **k):
        raise RuntimeError("network down")

    monkeypatch.setattr(drafts_routes.approval, "approve_many", boom)
    client.post(f"/drafts/{draft_id}/publish", data=_form(youtube=None, instagram=None))
    io_queue.join()
    monkeypatch.setattr(drafts_routes.approval, "approve_many", real)
    (job,) = _jobs(svc)
    card = client.get(f"/jobs/{job.id}").text
    assert f'hx-post="/drafts/{draft_id}/publish"' in card
    vals = json.loads(html_lib.unescape(re.search(r"hx-vals='([^']+)'", card)[1]))
    assert vals == _form(youtube=None, instagram=None)
    assert client.post(f"/drafts/{draft_id}/publish", data=vals).status_code == 202
    io_queue.join()
    assert set(_pubs(svc, draft_id)) == {YT, IG}


def test_the_song_is_explained_where_it_is_needed(env):
    """Lyrics go without audio: the steps to add the song belong next to the publish button."""
    from bscode_studio.pipeline.services import load_storyboard

    svc, draft_id, client, _ = env
    _set(svc, draft_id, READY, line="lyrics")
    with svc.session_factory() as s:
        d = s.get(Draft, draft_id)
        sound = {"title": "Dame Hombro", "artist": "Bulin 47", "start_seconds": 47.0,
                 "end_seconds": 60.0}  # fmt: skip
        d.storyboard_json = json.dumps(json.loads(d.storyboard_json) | {"sound": sound})
        assert load_storyboard(d.storyboard_json).sound is not None
        s.commit()
    page = client.get(f"/drafts/{draft_id}?paso=publicar").text
    assert "Dame Hombro" in page and "0:47" in page


def test_cuts_not_rendered_yet_are_said_before_publishing(env):
    """Moved cuts are not in the final video until it is rendered again."""
    svc, draft_id, client, _ = env
    _set(svc, draft_id, READY)
    page = client.get(f"/drafts/{draft_id}?paso=publicar").text
    assert "cortes sin renderizar" not in page
    with svc.session_factory() as s:
        s.get(Draft, draft_id).alignment_json = json.dumps({"beats": [], "dirty": True})
        s.commit()
    page = client.get(f"/drafts/{draft_id}?paso=publicar").text
    assert "cortes sin renderizar" in page
    assert f'href="/drafts/{draft_id}?paso=revisar' in page.split("cortes sin renderizar", 1)[1]


def test_texts_of_an_uploaded_network_are_not_editable(env):
    svc, draft_id, client, _ = env
    _set(svc, draft_id, READY, youtube=LIVE)
    page = client.get(f"/drafts/{draft_id}?paso=publicar").text
    youtube = page.split('id="pf-youtube"', 1)[1].split('id="pf-instagram"', 1)[0]
    assert "<form" not in youtube and "Ya se subió" in youtube
    assert "<form" in page.split('id="pf-instagram"', 1)[1]
    assert re.search(r'id="tab-instagram"[^>]*aria-selected="true"', page)


def test_art_already_cleaned_up_still_opens(env):
    """Art published before the cleanup kept its options file: the page opens all the same."""
    svc, draft_id, client, _ = env
    _set(svc, draft_id, APPROVED, line=terminal.LINE, youtube=LIVE)
    (svc.media_dir(draft_id) / terminal.REQUEST).unlink()
    for step in ("", "?paso=crear", "?paso=revisar", "?paso=publicar"):
        assert client.get(f"/drafts/{draft_id}{step}").status_code == 200
