"""The panel shows what was learned, why a draft is proposed and what to record first."""

from __future__ import annotations

import html as html_lib
import re
from datetime import timedelta

import pytest
from conftest import NOW
from fastapi.testclient import TestClient
from learning_support import (
    AFTERNOON,
    DATA,
    IA,
    NIGHT,
    publish_history,
    publish_short,
    storyboard,
    timings,
)

from bscode_studio.db.models import Draft, Event
from bscode_studio.doctor import Check
from bscode_studio.domain.enums import DraftState
from bscode_studio.jobs.queue import JobQueue
from bscode_studio.pipeline.batch import run_batch
from bscode_studio.web import app as web_app
from bscode_studio.web import learned as web_learned

BASE = "http://127.0.0.1"
SQL_HOOK = "¿Por qué tarda tu consulta?"


@pytest.fixture
def panel(make_svc, monkeypatch):
    monkeypatch.setattr(web_app, "run_checks", lambda settings: [Check("ffmpeg", True, "ok")])
    svc = make_svc({"a": ["sql"]})
    queue = JobQueue(svc.session_factory, media_dir=svc.settings.media_dir)  # never started
    app = web_app.create_app(svc, queue, io_queue=queue)
    return svc, TestClient(app, base_url=BASE, headers={"Origin": BASE})


@pytest.fixture
def taught(panel):
    svc, client = panel
    with svc.session_factory() as s:
        publish_history(s)
        s.commit()
    return svc, client


def _wait(svc, name: str, sb, minutes: int, line: str = "educacion") -> str:
    """A draft that waits for a voice; the higher ``minutes``, the newer."""
    with svc.session_factory() as s:
        s.add(
            Draft(
                id=name,
                idea_id=name,
                idea_source="radar",
                content_line=line,
                state=DraftState.awaiting_voice,
                storyboard_json=sb.model_dump_json(),
                created_at=NOW + timedelta(minutes=minutes),
            )
        )
        s.commit()
    return name


def _section(page: str, element_id: str) -> str:
    parts = page.split(f'id="{element_id}"', 1)
    return parts[1].split("</section>", 1)[0] if len(parts) == 2 else ""


def _text(markup: str) -> str:
    return " ".join(html_lib.unescape(re.sub(r"<[^>]+>", " ", markup)).split())


# --- the page --------------------------------------------------------------------------------


def test_the_page_hangs_from_publications_without_a_new_tab(taught):
    _, client = taught
    assert 'href="/aprendizaje"' in client.get("/publications").text
    page = client.get("/aprendizaje").text
    nav = page.split('class="tabbar"', 1)[1].split("</nav>", 1)[0]
    assert re.findall(r'<a href="([^"]+)"', nav) == ["/", "/create", "/publications", "/status"]
    current = next(a for a in re.findall(r"<a [^>]*>", nav) if 'aria-current="page"' in a)
    assert 'href="/publications"' in current


def test_the_page_says_what_works_with_its_numbers(taught):
    _, client = taught
    page = client.get("/aprendizaje").text
    works, worse = _text(_section(page, "works")), _text(_section(page, "worse"))
    assert "El tema «inteligencia artificial»" in works
    assert "Se quedan 35 de cada 100, frente a 9" in works and "6 Shorts" in works
    assert "onfianza" in works
    assert "El tema «datos y SQL»" in worse and "El tema «datos y SQL»" not in works
    text = _text(page.split("<main", 1)[1])
    assert "12 Shorts" in text and "pistas" in text
    for word in ("_", "éxito", "garantiza", "viral"):
        assert word not in text


def test_the_page_lists_the_shorts_and_what_is_left_to_try(taught):
    _, client = taught
    page = client.get("/aprendizaje").text
    shorts = _section(page, "shorts")
    assert shorts.count('href="/drafts/') == 12
    assert "35 de cada 100" in _text(shorts)
    assert _text(shorts).index(IA) < _text(shorts).index(DATA)  # best first
    untried = _text(_section(page, "untried"))
    assert "segunda escena con una terminal" in untried
    assert "segunda escena con cajas" not in untried and "inteligencia artificial" not in untried


def test_the_page_says_where_people_leave(panel):
    svc, client = panel
    curve = [1.0] * 10 + [0.5] * 90
    with svc.session_factory() as s:
        for i in range(6):
            publish_short(
                s, f"v{i}", at=NIGHT + timedelta(days=i), alignment=timings(0, 3, 9, 30),
                curve=curve,
            )  # fmt: skip
        s.commit()
    assert "50 se van durante la segunda escena" in _text(
        _section(client.get("/aprendizaje").text, "leak")
    )


def test_the_page_with_too_few_shorts(panel):
    svc, client = panel
    with svc.session_factory() as s:
        publish_short(s, "v1")
        publish_short(s, "fresh", at=NOW - timedelta(hours=2))
        s.commit()
    page = client.get("/aprendizaje")
    assert page.status_code == 200
    text = _text(page.text)
    assert "Todavía no hay suficientes" in text and "1 de 5" in text
    assert "1 Short todavía no cuenta" in text
    assert _section(page.text, "works") == "" and IA in _text(_section(page.text, "shorts"))


def test_the_page_with_nothing_published(panel):
    _, client = panel
    page = client.get("/aprendizaje")
    assert page.status_code == 200 and "0 de 5" in _text(page.text)
    assert _section(page.text, "shorts") == ""


# --- Hoy -------------------------------------------------------------------------------------


def _voice_order(client) -> list[str]:
    group = _section(client.get("/").text, "group-voice")
    return re.findall(r'id="open-([^"]+)"', group)


def test_what_to_record_first(taught):
    svc, client = taught
    trial = storyboard(IA, "Un agente no adivina: mide.")
    _wait(svc, "sql", storyboard(DATA, SQL_HOOK), 50)
    _wait(svc, "trial", trial, 40)
    _wait(svc, "ia1", storyboard(IA), 30)
    _wait(svc, "ia2", storyboard(IA), 20)
    _wait(svc, "ia3", storyboard(IA), 10)
    assert _voice_order(client) == ["ia1", "ia2", "trial", "ia3", "sql"]
    group = _section(client.get("/").text, "group-voice")
    cards = {m[0]: _text(m[1]) for m in re.findall(r'id="open-(\w+)"(.*?)</a>', group, re.S)}
    assert "Se parece a lo que retuvo mejor" in cards["ia1"]
    assert "prueba algo nuevo" in cards["trial"] and "nuevo" not in cards["ia1"]
    assert "retuvo" not in cards["sql"] and "nuevo" not in cards["sql"]
    assert "lo aprendido" in _text(group.split("<ul", 1)[0])


def test_the_list_that_refreshes_keeps_the_order(taught):
    svc, client = taught
    _wait(svc, "sql", storyboard(DATA, SQL_HOOK), 20)
    _wait(svc, "ia1", storyboard(IA), 10)
    page = client.get("/today/list", headers={"HX-Request": "true"}).text
    assert re.findall(r'id="open-(\w+)"', page) == ["ia1", "sql"]


def test_without_enough_shorts_the_newest_goes_first(panel):
    svc, client = panel
    _wait(svc, "ia1", storyboard(IA), 10)
    _wait(svc, "sql", storyboard(DATA, SQL_HOOK), 20)
    assert _voice_order(client) == ["sql", "ia1"]
    assert "lo aprendido" not in client.get("/").text


def test_hoy_works_when_the_learning_breaks(taught, monkeypatch):
    svc, client = taught
    _wait(svc, "ia1", storyboard(IA), 10)
    _wait(svc, "sql", storyboard(DATA, SQL_HOOK), 20)

    def boom(*args, **kwargs):
        raise RuntimeError("broken model")

    monkeypatch.setattr(web_learned, "load_learned", boom)
    assert _voice_order(client) == ["sql", "ia1"]
    assert client.get("/drafts/ia1").status_code == 200
    page = client.get("/aprendizaje")
    assert page.status_code == 200 and "No se pudo" in _text(page.text)


# --- the draft ------------------------------------------------------------------------------


def test_a_new_draft_says_why_it_was_written_like_that(taught):
    svc, client = taught
    (draft_id,) = run_batch(svc, NOW)
    with svc.session_factory() as s:
        payload = s.query(Event).filter_by(draft_id=draft_id, type="learning").one().payload
    why = _section(client.get(f"/drafts/{draft_id}").text, "why")
    for reason in payload["reasons"]:
        assert reason in _text(why)
    assert "Sigue lo aprendido" in _text(why) and 'href="/aprendizaje"' in why
    lines = [_text(li).partition(": ")[2] for li in re.findall(r"<li>(.*?)</li>", why, re.S)]
    said = [line for line in lines if line]
    assert len(said) == len(set(said))  # nothing is told twice


def test_a_trial_says_so(taught):
    svc, client = taught
    svc.settings.explore_share = 1.0
    (draft_id,) = run_batch(svc, NOW)
    why = _text(_section(client.get(f"/drafts/{draft_id}").text, "why"))
    assert "Prueba algo nuevo" in why and "Es una prueba" in why


def test_an_older_draft_is_compared_with_what_is_published(taught):
    svc, client = taught
    _wait(svc, "old", storyboard(IA, "Un agente no adivina: mide."), 10)
    why = _text(_section(client.get("/drafts/old").text, "why"))
    assert "A favor: el tema «inteligencia artificial»" in why
    assert "Nuevo en el canal: gancho que afirma algo" in why


def test_no_reasons_when_there_is_nothing_to_say(panel, taught):
    svc, client = taught
    _wait(svc, "song", storyboard(IA), 10, line="terminal")
    assert 'id="why"' not in client.get("/drafts/song").text


def test_the_hour_is_a_hint_and_the_field_does_not_change(panel):
    svc, client = panel
    sb = storyboard(IA)
    _wait(svc, "d1", sb, 10)
    svc.media_dir("d1").mkdir(parents=True, exist_ok=True)
    (svc.media_dir("d1") / "final.mp4").write_bytes(b"x")
    with svc.session_factory() as s:
        s.get(Draft, "d1").state = DraftState.ready_for_review
        s.commit()
    before = client.get("/drafts/d1?paso=publicar").text
    assert "Pista:" not in before
    with svc.session_factory() as s:
        for i in range(8):
            publish_short(s, f"n{i}", stayed=70, at=NIGHT + timedelta(days=i))
            publish_short(s, f"t{i}", stayed=18, at=AFTERNOON + timedelta(days=i))
        s.commit()
    after = client.get("/drafts/d1?paso=publicar").text
    rows = {
        name: after.split(f'id="net-{name}"', 1)[1].split("</li>", 1)[0]
        for name in ("youtube", "instagram")
    }
    assert "Pista: los 8 Shorts publicados de noche" in _text(rows["youtube"])
    assert "Pista:" not in rows["instagram"]
    field = r'name="hora_youtube" value="([^"]+)"'
    assert re.search(field, before)[1] == re.search(field, after)[1]
