"""Choosing a style per engine in the panel: when creating, on the draft and scene by scene."""

from __future__ import annotations

import re

import pytest
from ai_support import add_picture, mark_ai
from PIL import Image
from test_ai_draft_panel import HX, _create, _inputs, _jobs, _section, _state, _text, panel

from bscode_studio.db.models import Draft
from bscode_studio.db.session import record_event
from bscode_studio.domain.enums import DraftState
from bscode_studio.pipeline import restyle as restyle_module
from bscode_studio.pipeline import visual_edits
from bscode_studio.pipeline.choice import AI_EVENT, choice_of
from bscode_studio.pipeline.cost import COST_EVENT
from bscode_studio.visuals.spec import Engine
from bscode_studio.visuals.styles import STYLES
from bscode_studio.web.ai_scenes import cost_line

__all__ = ["panel"]
MAX_THUMB = 40_000


def _values(html: str, name: str) -> list[str]:
    return [re.search(r'value="(\w+)"', i)[1] for i in _inputs(html, name)]


def _checked(html: str, name: str) -> list[str]:
    ticked = [i for i in _inputs(html, name) if re.search(r"\bchecked\b", i)]
    return [re.search(r'value="(\w+)"', i)[1] for i in ticked]


def _mark(svc, draft_id, engines, styles, used=None) -> None:
    payload = {"engines": engines, "styles": styles, "used": used or {}}
    with svc.session_factory() as s:
        record_event(s, draft_id, AI_EVENT, payload)
        s.commit()


@pytest.fixture
def mixed(panel):
    svc, draft_id, client = panel
    _mark(svc, draft_id, ["claude", "gemini"], {"claude": "auto"}, {"claude": "mixto"})
    add_picture(svc, draft_id, engine="claude")
    return svc, draft_id, client


# --- the pictures and words of each style -------------------------------------------------


@pytest.mark.parametrize("engine", list(Engine))
def test_every_style_has_its_small_vertical_picture(panel, engine):
    _, _, client = panel
    for key in ("auto", *(s.key for s in STYLES[engine])):
        res = client.get(f"/static/styles/{engine.value}-{key}.jpg")
        assert res.status_code == 200, key
        assert len(res.content) <= MAX_THUMB
        from io import BytesIO

        assert Image.open(BytesIO(res.content)).size == (180, 320)


@pytest.mark.parametrize("engine", list(Engine))
def test_the_form_offers_the_styles_of_each_engine_with_automatic_ticked(panel, engine):
    _, _, client = panel
    html = client.get("/create/ai").text
    name = f"style_{engine.value}"
    assert _values(html, name) == ["auto", *(s.key for s in STYLES[engine])]
    assert _checked(html, name) == ["auto"]
    assert all('type="radio"' in i for i in _inputs(html, name))
    text = _text(html)
    for style in STYLES[engine]:
        assert style.name in text and style.line in text
        assert f'src="/static/styles/{engine.value}-{style.key}.jpg"' in html
    assert "Automático" in text


def test_the_pictures_do_not_slow_the_page_and_are_not_read_aloud(panel):
    _, _, client = panel
    html = client.get("/create/ai").text
    thumbs = [i for i in re.findall(r"<img[^>]*>", html) if "/static/styles/" in i]
    assert len(thumbs) == 13
    for img in thumbs:
        assert 'loading="lazy"' in img and 'alt=""' in img
        assert 'width="180"' in img and 'height="320"' in img


# --- creating -----------------------------------------------------------------------------


def test_the_draft_keeps_the_chosen_styles(panel):
    svc, _, client = panel
    res = _create(
        client,
        idea="radar:b",
        engines=["claude", "gemini"],
        style_claude="mixto",
        style_gemini="papel",
        style_huggingface="camara",
    )
    draft_id = res.headers["HX-Redirect"].rsplit("/", 1)[1]
    choice = choice_of(svc, draft_id)
    assert choice.asked == {Engine.claude: "mixto", Engine.gemini: "papel"}


def test_without_a_style_it_is_automatic(panel):
    svc, _, client = panel
    res = _create(client, idea="radar:b", engines=["huggingface"])
    draft_id = res.headers["HX-Redirect"].rsplit("/", 1)[1]
    assert choice_of(svc, draft_id).asked == {Engine.huggingface: "auto"}


def test_an_unknown_style_is_refused_and_the_idea_stays_free(panel):
    svc, _, client = panel
    res = _create(client, idea="radar:b", engines=["claude"], style_claude="papel")
    assert res.status_code == 422
    assert "Estilo no reconocido" in _text(res.text)
    assert _create(client, idea="radar:b", engines=["claude"]).status_code < 400


# --- on the draft -------------------------------------------------------------------------


def test_the_draft_says_its_style_and_lets_him_change_it(mixed):
    _, draft_id, client = mixed
    card = _section(client.get(f"/drafts/{draft_id}").text, "ai-scenes")
    text = _text(card)
    assert "Estilo: Mixto (automático)" in text
    assert "Cambiar el estilo" in text and "Rehacer las escenas" in text
    assert f'hx-post="/drafts/{draft_id}/style"' in card
    assert _checked(card, "engines") == ["claude", "gemini"]
    assert _values(card, "engines") == ["claude", "gemini", "huggingface"]
    assert _checked(card, "style_claude") == ["auto"]
    assert "Conserva el guion y tu voz" in text


def test_a_style_he_chose_is_not_called_automatic(panel):
    svc, draft_id, client = panel
    _mark(svc, draft_id, ["gemini"], {"gemini": "papel"})
    add_picture(svc, draft_id)
    card = _section(client.get(f"/drafts/{draft_id}").text, "ai-scenes")
    assert "Estilo: Papel recortado" in _text(card)
    assert "(automático)" not in _text(card)
    assert _checked(card, "style_gemini") == ["papel"]


def test_when_nothing_can_change_there_is_no_style_form(mixed):
    svc, draft_id, client = mixed
    _state(svc, draft_id, DraftState.approved)
    card = _section(client.get(f"/drafts/{draft_id}").text, "ai-scenes")
    assert "Estilo: Mixto" in _text(card)
    assert "/style" not in card.replace("/static/styles/", "")


def _catch_jobs(client, monkeypatch, work: list) -> None:
    """The queue takes the job, but what it would do waits in ``work``."""
    queue = client.app.state.queue
    real = queue.submit

    def submit(kind, draft_id, fn):
        work.append((kind, draft_id, fn))
        return real(kind, draft_id, lambda: None)

    monkeypatch.setattr(queue, "submit", submit)


def test_changing_the_style_goes_through_the_queue(mixed, monkeypatch):
    svc, draft_id, client = mixed
    asked, work = [], []
    monkeypatch.setattr(restyle_module, "restyle", lambda *a: asked.append(a))
    _catch_jobs(client, monkeypatch, work)
    data = {"engines": ["gemini", "huggingface"], "style_gemini": "papel", "style_claude": "mixto"}
    res = client.post(f"/drafts/{draft_id}/style", data=data, headers=HX)
    assert res.status_code == 202
    ((kind, job_draft, fn),) = work
    assert (kind, job_draft) == ("visual", draft_id)
    fn()
    ((_, of, engines, styles),) = asked
    assert (of, engines) == (draft_id, frozenset({Engine.gemini, Engine.huggingface}))
    assert styles["gemini"] == "papel" and styles["huggingface"] == "auto"


@pytest.mark.parametrize(
    ("data", "says"),
    [
        ({}, "Elige al menos un motor de IA."),
        ({"engines": ["dalle"]}, "Motor de IA no reconocido."),
        ({"engines": ["claude"], "style_claude": "papel"}, "Estilo no reconocido."),
    ],
)
def test_a_wrong_style_form_is_refused(mixed, data, says):
    svc, draft_id, client = mixed
    res = client.post(f"/drafts/{draft_id}/style", data=data, headers=HX)
    assert res.status_code == 422
    assert says in _text(res.text)
    assert _jobs(svc) == []


def test_the_style_waits_for_other_jobs_and_respects_a_published_video(mixed):
    svc, draft_id, client = mixed
    url, data = f"/drafts/{draft_id}/style", {"engines": ["claude"]}
    assert client.post(url, data=data, headers=HX).status_code == 202
    assert client.post(url, data=data, headers=HX).status_code == 409
    assert _jobs(svc) == ["visual"]
    _state(svc, draft_id, DraftState.approved)
    assert client.post(url, data=data, headers=HX).status_code == 409
    assert client.post("/drafts/nope/style", data=data, headers=HX).status_code == 404


def test_an_ordinary_draft_has_no_style(panel):
    svc, draft_id, client = panel
    res = client.post(f"/drafts/{draft_id}/style", data={"engines": ["claude"]}, headers=HX)
    assert res.status_code == 409
    assert _jobs(svc) == []


# --- scene by scene -----------------------------------------------------------------------


def test_in_a_mixed_video_each_scene_says_how_it_is_and_can_change(mixed):
    _, draft_id, client = mixed
    card = _section(client.get(f"/drafts/{draft_id}").text, "ai-scenes")
    rows = re.findall(r'<li class="scene-row">.*?</li>', card, re.S)
    assert _checked(rows[0], "look") == ["3d"]
    assert _checked(rows[1], "look") == ["catalog"]
    assert _values(rows[0], "look") == ["3d", "2d", "catalog"]
    assert "Catálogo" in _text(rows[1]) and "Cambiar" in _text(rows[1])


def test_only_a_mixed_video_offers_it(panel):
    svc, draft_id, client = panel
    mark_ai(svc, draft_id, "claude")  # from before the styles: a 3D world
    add_picture(svc, draft_id, engine="claude")
    card = _section(client.get(f"/drafts/{draft_id}").text, "ai-scenes")
    assert _inputs(card, "look") == []
    assert "Estilo: Maqueta 3D" in _text(card)


def test_the_look_of_a_scene_reaches_the_job(mixed, monkeypatch):
    _, draft_id, client = mixed
    asked, work = [], []
    monkeypatch.setattr(visual_edits, "redo_visual", lambda *a: asked.append(a[1:]))
    _catch_jobs(client, monkeypatch, work)
    url = f"/drafts/{draft_id}/visuals/b1/redo"
    assert client.post(url, data={"wish": "x", "look": "catalog"}, headers=HX).status_code == 202
    work[0][2]()
    assert asked == [(draft_id, "b1", "x", "catalog")]
    assert client.post(url, data={"look": "4d"}, headers=HX).status_code == 422


# --- what it cost -------------------------------------------------------------------------


def test_the_cost_in_words():
    made = {"what": "draft", "seconds": 371.4, "claude_in": 60_100, "claude_out": 24_300}
    assert cost_line([made]) == "Costó 6 min 11 s y 84 mil tokens de Claude."
    pictures = {"what": "draft", "seconds": 59.6, "gemini_pictures": 1, "hf_clips": 2}
    assert cost_line([pictures]) == (
        "Costó 1 min 0 s, 1 imagen de Gemini y 2 clips de Hugging Face."
    )
    change = {"what": "scene", "seconds": 40, "hf_pictures": 1, "claude_out": 400}
    assert cost_line([change]) == (
        "Costó 40 s, menos de mil tokens de Claude y 1 imagen de Hugging Face."
    )
    assert cost_line([made, change]) == (
        "Costó 6 min 51 s, 85 mil tokens de Claude y 1 imagen de Hugging Face, con 1 cambio."
    )
    assert cost_line([made, change, change]).endswith(", con 2 cambios.")
    assert cost_line([]) == ""


def test_the_card_shows_what_the_draft_cost(mixed):
    svc, draft_id, client = mixed
    page = f"/drafts/{draft_id}"
    assert "Costó" not in _text(_section(client.get(page).text, "ai-scenes"))
    with svc.session_factory() as s:
        assert s.get(Draft, draft_id)
        record_event(s, draft_id, COST_EVENT, {"what": "draft", "seconds": 65, "claude_out": 9000})
        s.commit()
    text = _text(_section(client.get(page).text, "ai-scenes"))
    assert "Costó 1 min 5 s y 9 mil tokens de Claude." in text
