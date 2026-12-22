"""Panel sections: Crear, Hoy by what is left to do, networks on pause, one card per video."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta

import pytest
from conftest import NOW
from fastapi.testclient import TestClient
from sqlalchemy import select

from bscode_studio.db.models import Draft, LocalIdea, Publication
from bscode_studio.doctor import Check
from bscode_studio.domain.enums import DraftState, Platform, PubStatus
from bscode_studio.jobs.queue import JobQueue
from bscode_studio.pipeline.batch import run_batch
from bscode_studio.pipeline.platforms import paused_platforms, set_paused
from bscode_studio.web import app as web_app

BASE = "http://127.0.0.1"
CLOCK = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)
HX = {"HX-Request": "true"}
LIVE, READY = PubStatus.published, DraftState.ready_for_review
KEYWORDS = ["sql", "python", "git", "docker", "redis", "linux"]


@pytest.fixture
def panel(make_svc, monkeypatch):
    """Six drafts waiting for a voice; each test moves them where it needs."""
    monkeypatch.setattr(web_app, "run_checks", lambda settings: [Check("ffmpeg", True, "ok")])
    svc = make_svc({k: [k] for k in KEYWORDS}, clock=lambda: CLOCK)
    svc.settings.drafts_per_batch = len(KEYWORDS)
    drafts = run_batch(svc, NOW)
    assert len(drafts) == len(KEYWORDS)
    queue = JobQueue(svc.session_factory, media_dir=svc.settings.media_dir)  # never started
    app = web_app.create_app(svc, queue, io_queue=queue)
    return svc, drafts, TestClient(app, base_url=BASE, headers={"Origin": BASE})


def _set(svc, draft_id, state, line=None, **pubs):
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
                    published_at=CLOCK if status is LIVE else None,
                    url=f"https://example.com/{name}" if status is LIVE else None,
                )
            )
        s.commit()


def _section(html: str, element_id: str) -> str:
    """The <section> with that id, or '' when it is not on the page."""
    parts = html.split(f'id="{element_id}"', 1)
    return parts[1].split("</section>", 1)[0] if len(parts) == 2 else ""


def _card(html: str, draft_id: str) -> str:
    cards = html.replace("</section>", '<li class="draft-card').split('<li class="draft-card')
    (card,) = [c for c in cards if f'id="open-{draft_id}"' in c]
    return card


def _text(html: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


# --- navigation and Crear --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "current"),
    [
        ("/", "/"),
        ("/create", "/create"),
        ("/create/art", "/create"),
        ("/create/lyrics", "/create"),
        ("/create/idea", "/create"),
        ("/publications", "/publications"),
        ("/status", "/status"),
    ],
)
def test_four_sections_and_the_current_one(panel, path, current):
    _, _, client = panel
    nav = client.get(path).text.split('class="tabbar"', 1)[1].split("</nav>", 1)[0]
    assert re.findall(r'<a href="([^"]+)"', nav) == ["/", "/create", "/publications", "/status"]
    links = re.findall(r"<a [^>]*>", nav)
    assert [link for link in links if 'aria-current="page"' in link] == [
        link for link in links if f'href="{current}"' in link
    ]


def test_creating_lives_in_its_own_section(panel):
    _, _, client = panel
    today = client.get("/").text
    for form in ('"/terminal"', '"/lyrics"', '"/ideas"'):
        assert f"action={form}" not in today and f"hx-post={form}" not in today
    index = client.get("/create").text
    for path in ("/create/art", "/create/lyrics", "/create/idea"):
        assert f'href="{path}"' in index
    assert 'hx-post="/terminal"' in client.get("/create/art").text
    lyrics = client.get("/create/lyrics").text
    assert 'hx-post="/lyrics"' in lyrics and 'hx-get="/lyrics/suggestions"' in lyrics
    assert 'hx-post="/ideas"' in client.get("/create/idea").text


def test_create_lists_the_latest_lyrics_and_art_only(panel):
    svc, drafts, client = panel
    _set(svc, drafts[0], READY, line="lyrics")
    _set(svc, drafts[1], DraftState.authoring, line="terminal")
    _set(svc, drafts[2], DraftState.rejected, line="terminal")
    recent = _section(client.get("/create").text, "recent")
    assert f"/drafts/{drafts[0]}" in recent and f"/drafts/{drafts[1]}" in recent
    assert f"/drafts/{drafts[2]}" not in recent and f"/drafts/{drafts[3]}" not in recent


def test_an_idea_is_saved_and_confirmed_in_place(panel):
    svc, _, client = panel
    r = client.post("/ideas", data={"title": "Big O"}, headers=HX, follow_redirects=False)
    assert r.status_code == 200 and r.headers["hx-redirect"].startswith("/create/idea")
    assert "Idea guardada" in client.get(r.headers["hx-redirect"]).text
    plain = client.post("/ideas", data={"title": "Grafos"}, follow_redirects=False)
    assert plain.status_code == 303 and plain.headers["location"].startswith("/create/idea")
    with svc.session_factory() as s:
        assert len(list(s.scalars(select(LocalIdea)))) == 2


def test_lyrics_errors_stay_on_the_form(panel):
    _, _, client = panel
    r = client.post("/lyrics", data={"artist": "", "title": ""}, headers=HX)
    assert r.status_code == 422 and r.headers["hx-retarget"] == "#toast"


def test_new_lyrics_open_their_draft(panel):
    _, _, client = panel
    data = {"artist": "Bulin 47", "title": "Dame Hombro"}
    r = client.post("/lyrics", data=data, headers=HX, follow_redirects=False)
    assert r.status_code == 200 and r.headers["hx-redirect"].startswith("/drafts/")


# --- Hoy -------------------------------------------------------------------------------------


def test_today_is_classified_by_what_is_left(panel):
    svc, drafts, client = panel
    review, missing, manual, sched, failed, _voice = drafts
    _set(svc, review, READY)
    _set(svc, missing, READY, youtube=LIVE, instagram=LIVE, facebook=LIVE)
    _set(svc, manual, READY, youtube=LIVE, instagram=PubStatus.manual)
    _set(svc, sched, DraftState.approved, **dict.fromkeys(Platform, PubStatus.scheduled))
    _set(svc, failed, READY, youtube=PubStatus.failed)
    html = client.get("/").text
    order = re.findall(r'id="group-(\w+)"', html)
    assert order == ["review", "manual", "missing", "voice", "scheduled", "failed"]
    where = dict(zip(["review", "missing", "manual", "scheduled", "failed", "voice"], drafts,
                     strict=True))  # fmt: skip
    for key, draft_id in where.items():
        assert f"open-{draft_id}" in _section(html, f"group-{key}"), key
        assert html.count(f'id="open-{draft_id}"') == 1, key


def test_missing_networks_are_grouped_by_combination(panel):
    svc, drafts, client = panel
    only_tt = dict(youtube=LIVE, instagram=LIVE, facebook=LIVE)
    _set(svc, drafts[0], READY, **only_tt)
    _set(svc, drafts[1], READY, **only_tt)
    _set(svc, drafts[2], READY, youtube=LIVE, instagram=LIVE)
    group = _section(client.get("/").text, "group-missing")
    heads = [_text(h) for h in re.findall(r"<h3\b.*?</h3>", group, re.S)]
    assert [re.sub(r"\s*\d+$", "", h) for h in heads] == [
        "Falta TikTok",
        "Faltan Facebook y TikTok",
    ]


def test_a_paused_network_is_one_line_and_not_a_task(panel):
    svc, drafts, client = panel
    for draft_id in drafts[:2]:
        _set(svc, draft_id, READY, youtube=LIVE, instagram=LIVE, facebook=LIVE)
    _set(svc, drafts[2], READY, youtube=LIVE, instagram=LIVE)
    assert "group-missing" in client.get("/").text
    set_paused(svc, Platform.tiktok, True)
    html = client.get("/").text
    assert f"open-{drafts[0]}" not in html and f"open-{drafts[1]}" not in html
    group = _section(html, "group-missing")
    assert f"open-{drafts[2]}" in group and "Falta Facebook" in _text(group)
    (line,) = re.findall(r'<a [^>]*id="paused-tiktok".*?</a>', html, re.S)
    assert 'href="/publications?falta=tiktok"' in line
    assert "TikTok en pausa" in _text(line) and "3 videos" in _text(line)
    page = client.get("/publications?falta=tiktok").text
    assert sorted(re.findall(r'id="video-([^"]+)"', page)) == sorted(drafts[:3])


def test_today_does_not_drop_old_drafts(panel):
    """The list used to stop at the 60 newest drafts, finished ones included."""
    svc, drafts, client = panel
    with svc.session_factory() as s:
        source = s.get(Draft, drafts[0])
        columns = [c.key for c in Draft.__table__.columns if c.key not in ("id", "created_at")]
        same = {c: getattr(source, c) for c in columns} | {"state": DraftState.approved}
        for i in range(60):
            extra = same | {"idea_id": f"old{i}"}
            s.add(Draft(id=f"done{i}", created_at=datetime(2030, 1, 1, 0, i, tzinfo=UTC), **extra))
            s.flush()
            for p in Platform:
                s.add(Publication(draft_id=f"done{i}", platform=p, status=LIVE))
        s.commit()
    html = client.get("/").text
    assert all(f"open-{d}" in html for d in drafts) and "open-done1" not in html


def test_filter_by_kind_is_kept_while_polling(panel):
    svc, drafts, client = panel
    _set(svc, drafts[0], READY, line="lyrics")
    _set(svc, drafts[1], DraftState.authoring, line="terminal")
    expected = {"shorts": drafts[2:], "lyrics": drafts[:1], "arte": drafts[1:2]}
    for kind, ids in expected.items():
        html = client.get(f"/?tipo={kind}").text
        assert sorted(re.findall(r'id="open-([^"]+)"', html)) == sorted(ids), kind
        assert f'hx-get="/today/list?tipo={kind}"' in html  # something is processing
        part = client.get(f"/today/list?tipo={kind}", headers=HX).text
        assert sorted(re.findall(r'id="open-([^"]+)"', part)) == sorted(ids), kind
        (current,) = re.findall(r'<a [^>]*aria-current="true"[^>]*>', html)
        assert f"tipo={kind}" in current
    everything = client.get("/?tipo=cualquiera").text
    assert len(re.findall(r'id="open-', everything)) == len(drafts)


def test_a_card_says_kind_what_is_left_and_the_networks(panel):
    svc, drafts, client = panel
    _set(svc, drafts[0], READY, line="lyrics", youtube=PubStatus.rejected, instagram=LIVE,
         facebook=PubStatus.scheduled)  # fmt: skip
    _set(svc, drafts[1], DraftState.awaiting_voice)
    html = client.get("/").text
    text = _text(_card(html, drafts[0]))
    assert "Lyrics" in text and "Falta TikTok" in text and "Listo para revisar" not in text
    for state in ("Instagram: publicado", "Facebook: programado", "YouTube: no se publica"):
        assert state in text, state
    assert "Short" in _text(_card(html, drafts[1]))


def test_a_failed_network_is_named(panel):
    svc, drafts, client = panel
    _set(svc, drafts[0], DraftState.approved, instagram=PubStatus.failed, youtube=LIVE)
    card = _card(_section(client.get("/").text, "group-failed"), drafts[0])
    assert "Falló en Instagram" in _text(card)


def test_long_groups_are_folded(panel):
    svc, drafts, client = panel
    group = _section(client.get("/").text, "group-voice")
    shown, more = group.split("<details", 1)
    assert shown.count('id="open-') == 4 and more.count('id="open-') == 2
    assert "Ver 2 más" in _text(more) and 'id="more-voice"' in "<details" + more
    _set(svc, drafts[0], DraftState.rejected)
    _set(svc, drafts[1], DraftState.rejected)
    assert "<details" not in _section(client.get("/").text, "group-voice")


# --- Estado: networks on pause ---------------------------------------------------------------


def test_networks_are_switches_in_status(panel):
    svc, _, client = panel
    html = client.get("/status").text
    section = _section(html, "networks")
    assert html.index('id="networks"') < html.index('id="quota-today"')
    assert re.findall(r'role="switch"[^>]*aria-checked="(\w+)"', section) == ["true"] * 4
    r = client.post("/networks/tiktok", data={"paused": "1"}, headers=HX)
    assert r.status_code == 200 and paused_platforms(svc) == {Platform.tiktok}
    assert re.findall(r'aria-checked="(\w+)"', r.text) == ["true", "true", "true", "false"]
    assert "en pausa" in r.text
    r = client.post("/networks/tiktok", data={"paused": "0"}, headers=HX)
    assert r.status_code == 200 and paused_platforms(svc) == frozenset()


def test_pausing_from_the_panel_finishes_what_only_waited_for_it(panel):
    svc, drafts, client = panel
    _set(svc, drafts[0], READY, youtube=LIVE, instagram=LIVE, facebook=LIVE)
    client.post("/networks/tiktok", data={"paused": "1"}, headers=HX)
    with svc.session_factory() as s:
        assert s.get(Draft, drafts[0]).state == DraftState.approved


def test_bad_network_requests(panel):
    svc, _, client = panel
    assert client.post("/networks/myspace", data={"paused": "1"}).status_code in (404, 422)
    assert client.post("/networks/tiktok", data={}).status_code == 422
    assert client.post("/networks/tiktok", data={"paused": "quizá"}).status_code == 422
    for p in (Platform.youtube, Platform.instagram, Platform.facebook):
        set_paused(svc, p, True)
    r = client.post("/networks/tiktok", data={"paused": "1"}, headers=HX)
    assert r.status_code == 409 and r.headers["hx-retarget"] == "#toast"
    other = client.post("/networks/tiktok", data={"paused": "1"}, headers={"Origin": "http://x"})
    assert other.status_code == 403


# --- Publicaciones ---------------------------------------------------------------------------


def test_publications_shows_one_card_per_video(panel):
    svc, drafts, client = panel
    everywhere = dict.fromkeys(Platform, LIVE)
    _set(svc, drafts[0], DraftState.approved, **everywhere)
    _set(svc, drafts[1], DraftState.approved, **everywhere | {"instagram": PubStatus.manual})
    _set(svc, drafts[2], DraftState.approved, **everywhere | {"facebook": PubStatus.scheduled})
    _set(svc, drafts[3], READY, youtube=PubStatus.rejected)
    html = client.get("/publications").text
    assert re.findall(r'id="pubs-(\w+)"', html) == ["action", "upcoming", "done"]
    for key, draft_id in zip(("done", "action", "upcoming"), drafts, strict=False):
        assert f'id="video-{draft_id}"' in _section(html, f"pubs-{key}"), key
        assert html.count(f'id="video-{draft_id}"') == 1
    assert f"video-{drafts[3]}" not in html  # nothing was ever going out
    card = _section(html, "pubs-done")
    assert card.count("https://example.com/") == 4
    with svc.session_factory() as s:
        pub = s.scalars(select(Publication).where(Publication.status == PubStatus.manual)).one()
    assert f'id="pub-{pub.id}"' in html and f"/publications/{pub.id}/mark-published" in html


def test_missing_filter_offers_to_add_the_network(panel):
    svc, drafts, client = panel
    _set(svc, drafts[0], DraftState.approved, youtube=LIVE)
    _set(svc, drafts[1], DraftState.approved, youtube=LIVE, tiktok=PubStatus.rejected)
    html = client.get("/publications?falta=tiktok").text
    assert re.findall(r'id="video-([^"]+)"', html) == [drafts[0]]
    assert f"/drafts/{drafts[0]}?paso=publicar" in html
    assert 'href="/publications"' in html.split("<main", 1)[1]  # way back to all of them
    assert client.get("/publications?falta=myspace").text.count('id="video-') == 2


def test_nothing_stored_changes_by_looking(panel):
    svc, drafts, client = panel
    _set(svc, drafts[0], READY, youtube=LIVE)

    def snapshot():
        with svc.session_factory() as s:
            return json.dumps(
                sorted([d.id, d.state] for d in s.scalars(select(Draft)))
                + sorted([p.id, p.status] for p in s.scalars(select(Publication)))
            )

    before = snapshot()
    for path in ("/", "/create", "/publications", "/publications?falta=tiktok", "/status"):
        assert client.get(path).status_code == 200, path
    assert snapshot() == before
