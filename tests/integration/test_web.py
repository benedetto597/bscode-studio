"""Approval panel (FastAPI + HTMX): TestClient, temp services, FakeAuthor, stubbed jobs."""

from __future__ import annotations

import io
import json
import os
import threading
import zipfile
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from conftest import NOW
from fastapi.testclient import TestClient
from markupsafe import escape
from sqlalchemy import select

from bscode_studio.db.models import Draft, Event, Example, Job, PlatformText, Publication
from bscode_studio.db.session import record_event
from bscode_studio.doctor import Check
from bscode_studio.domain.enums import (
    DraftState,
    ExampleValidation,
    JobStatus,
    Platform,
    PubStatus,
)
from bscode_studio.jobs.queue import JobQueue
from bscode_studio.pipeline.batch import run_batch
from bscode_studio.pipeline.services import load_storyboard
from bscode_studio.voice.clean import AudioInfo
from bscode_studio.web import app as web_app
from bscode_studio.web.routes import drafts as drafts_routes

BASE = "http://127.0.0.1"
ORIGIN = {"Origin": BASE}
CONFIDENCES = [0.95, 0.5, 0.9, 0.85, 0.79]
CLOCK = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)


@pytest.fixture
def env(make_svc):
    svc = make_svc({"a": ["sql"]}, clock=lambda: CLOCK)
    (draft_id,) = run_batch(svc, NOW)
    queue = JobQueue(svc.session_factory, media_dir=svc.settings.media_dir)  # never started
    io_queue = JobQueue(svc.session_factory)
    io_queue.start()
    app = web_app.create_app(svc, queue, io_queue=io_queue)
    client = TestClient(app, base_url=BASE, headers=ORIGIN)
    yield svc, draft_id, client, io_queue
    io_queue.stop()


def _storyboard(svc, draft_id):
    with svc.session_factory() as s:
        return load_storyboard(s.get(Draft, draft_id).storyboard_json)


def _make_ready(svc, draft_id):
    sb = _storyboard(svc, draft_id)
    beats, t = [], 0.0
    for _beat, conf in zip(sb.beats, CONFIDENCES, strict=True):
        beats.append({"start": t, "end": t + 6.0, "confidence": conf, "words": []})
        t += 6.0
    alignment = {"words": [], "beats": beats}
    mdir = svc.media_dir(draft_id)
    for name in ("final.mp4", "thumb.png", "captions.es.vtt"):
        (mdir / name).write_bytes(b"x" * 64)
    (mdir / "alignment.json").write_text(json.dumps(alignment), encoding="utf-8")
    with svc.session_factory() as s:
        d = s.get(Draft, draft_id)
        d.state = DraftState.ready_for_review
        d.alignment_json = json.dumps(alignment)
        s.commit()


def _pubs(svc, draft_id):
    with svc.session_factory() as s:
        return list(s.scalars(select(Publication).where(Publication.draft_id == draft_id)))


def _jobs(svc):
    with svc.session_factory() as s:
        return list(s.scalars(select(Job)))


# --- Today -------------------------------------------------------------------------------


def test_today_groups_drafts_by_state_and_warns_on_low_idea_queue(env):
    svc, draft_id, client, _ = env
    r = client.get("/")
    assert r.status_code == 200
    html = r.text
    group = html.split('id="group-awaiting_voice"', 1)[1].split("</section>", 1)[0]
    assert f"/drafts/{draft_id}" in group
    assert "Two pointers: encuentra pares" in group
    assert 'id="idea-low"' in html  # radar has no new idea left: count_usable == 0 < 4
    assert r.headers["cache-control"] == "no-store"


def test_add_idea_from_panel(env):
    svc, _, client, _ = env
    r = client.post("/ideas", data={"title": "Big O", "keywords": "python, big-o"})
    assert r.status_code in (200, 303)
    from bscode_studio.db.models import LocalIdea

    with svc.session_factory() as s:
        (idea,) = s.scalars(select(LocalIdea))
        assert idea.title_hint == "Big O" and json.loads(idea.keywords) == ["python", "big-o"]


# --- Draft page --------------------------------------------------------------------------


def test_draft_page_teleprompter_confidence_tabs_and_counters(env):
    svc, draft_id, client, _ = env
    _make_ready(svc, draft_id)
    html = client.get(f"/drafts/{draft_id}").text
    sb = _storyboard(svc, draft_id)
    joined = " ".join(b.narration_es for b in sb.beats)
    assert html.count('id="teleprompter"') == 1
    tele = html.split('id="teleprompter"', 1)[1].split("</div>", 1)[0]
    assert str(escape(joined)) in tele
    assert html.count('class="beat-conf low"') == 2  # 0.5 and 0.79
    assert html.count('class="beat-conf"') == 3
    assert html.count('role="tab"') == 4
    for platform in Platform:
        assert f'id="tab-{platform.value}"' in html
    assert 'data-limit="100"' in html  # YouTube title
    assert 'data-limit="5000"' in html  # YouTube description
    assert 'data-limit="2200"' in html  # captions


# --- Voice upload ------------------------------------------------------------------------


def test_voice_upload_returns_202_and_enqueues_one_job(env, monkeypatch):
    svc, draft_id, client, _ = env
    monkeypatch.setattr(drafts_routes, "probe", lambda p: AudioInfo(10.0, "opus", 48000, 1))
    r = client.post(
        f"/drafts/{draft_id}/voice",
        files={"file": ("take.webm", b"\x1aE\xdf\xa3" + b"0" * 2000, "audio/webm")},
    )
    assert r.status_code == 202, r.text
    jobs = _jobs(svc)
    assert len(jobs) == 1 and jobs[0].kind == "voice"
    assert f'id="job-{jobs[0].id}"' in r.text
    (saved,) = svc.media_dir(draft_id).glob("voice_upload-*.webm")
    assert saved.stat().st_size == 2004
    assert not (svc.media_dir(draft_id) / "voice_raw.webm").exists()
    with svc.session_factory() as s:
        assert s.get(Draft, draft_id).state == DraftState.processing_voice


def test_empty_voice_upload_is_422_and_draft_keeps_awaiting_voice(env):
    svc, draft_id, client, _ = env
    r = client.post(f"/drafts/{draft_id}/voice", files={"file": ("take.webm", b"", "audio/webm")})
    assert r.status_code == 422
    assert "Archivo vacío" in r.text
    assert _jobs(svc) == []
    with svc.session_factory() as s:
        assert s.get(Draft, draft_id).state == DraftState.awaiting_voice


def test_too_short_voice_upload_is_422_with_probe_message(env, monkeypatch):
    svc, draft_id, client, _ = env
    monkeypatch.setattr(drafts_routes, "probe", lambda p: AudioInfo(2.0, "opus", 48000, 1))
    r = client.post(
        f"/drafts/{draft_id}/voice", files={"file": ("take.webm", b"0" * 100, "audio/webm")}
    )
    assert r.status_code == 422
    assert "Audio demasiado corto" in r.text
    assert not (svc.media_dir(draft_id) / "voice_raw.webm").exists()


# --- Media -------------------------------------------------------------------------------


def test_media_whitelist_and_traversal(env):
    svc, draft_id, client, _ = env
    _make_ready(svc, draft_id)
    (svc.settings.data_dir / "secret.txt").write_text("nope")
    assert client.get(f"/drafts/{draft_id}/media/..%2F..%2Fstudio.db").status_code == 404
    assert client.get(f"/drafts/{draft_id}/media/../../studio.db").status_code == 404
    assert client.get(f"/drafts/{draft_id}/media/alignment.json").status_code == 404
    assert client.get(f"/drafts/{draft_id}/media/storyboard.json").status_code == 404
    assert client.get("/drafts/nope/media/final.mp4").status_code == 404
    ok = client.get(f"/drafts/{draft_id}/media/final.mp4", headers={"Range": "bytes=0-9"})
    assert ok.status_code == 206 and len(ok.content) == 10


# --- Texts -------------------------------------------------------------------------------


def _yt_form(**over):
    data = {
        "title_es": "Dos punteros",
        "title_en": "Two pointers",
        "body_es": "Cuerpo",
        "body_en": "Body",
        "hashtags": "#python #algoritmos coding",
    }
    data.update(over)
    return data


def test_emoji_title_over_limit_is_422_with_count(env):
    svc, draft_id, client, _ = env
    r = client.post(f"/drafts/{draft_id}/texts/youtube", data=_yt_form(title_es="😀" * 101))
    assert r.status_code == 422
    assert "101/100" in r.text
    with svc.session_factory() as s:
        row = s.get(PlatformText, (draft_id, Platform.youtube))
        assert row.edited_by_user is False


def test_valid_text_edit_sets_edited_by_user(env):
    svc, draft_id, client, _ = env
    r = client.post(f"/drafts/{draft_id}/texts/youtube", data=_yt_form())
    assert r.status_code == 200, r.text
    with svc.session_factory() as s:
        row = s.get(PlatformText, (draft_id, Platform.youtube))
        assert row.edited_by_user is True
        assert row.title_es == "Dos punteros"
        assert row.hashtags == ["#python", "#algoritmos", "#coding"]


def test_caption_over_limit_is_422(env):
    _, draft_id, client, _ = env
    r = client.post(
        f"/drafts/{draft_id}/texts/instagram",
        data={"body_es": "a" * 2200, "body_en": "b", "hashtags": "#a #b #c"},
    )
    assert r.status_code == 422 and "/2200" in r.text


# --- Approve / schedule ------------------------------------------------------------------


def test_concurrent_approve_posts_create_one_publication(env):
    svc, draft_id, client, io_queue = env
    _make_ready(svc, draft_id)
    codes: list[int] = []

    def post():
        r = client.post(
            f"/drafts/{draft_id}/platforms/youtube/approve",
            data={"scheduled_at": "2026-11-25T18:00"},
        )
        codes.append(r.status_code)

    threads = [threading.Thread(target=post) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    io_queue.join()
    assert all(c in (200, 202) for c in codes), codes
    assert len(_pubs(svc, draft_id)) == 1
    assert len(svc.publishers[Platform.youtube].submits) == 1


def test_scheduled_at_local_is_stored_as_utc(env):
    svc, draft_id, client, io_queue = env
    _make_ready(svc, draft_id)
    r = client.post(
        f"/drafts/{draft_id}/platforms/tiktok/approve", data={"scheduled_at": "2026-11-25T18:00"}
    )
    assert r.status_code == 202
    io_queue.join()
    (pub,) = _pubs(svc, draft_id)
    assert pub.scheduled_at == datetime(2026, 11, 26, 0, 0, tzinfo=UTC)
    assert pub.scheduled_at.isoformat().replace("+00:00", "Z") == "2026-11-26T00:00:00Z"
    assert pub.status == PubStatus.manual


def test_approve_in_the_past_is_422(env):
    svc, draft_id, client, _ = env
    _make_ready(svc, draft_id)
    r = client.post(
        f"/drafts/{draft_id}/platforms/tiktok/approve", data={"scheduled_at": "2026-11-20T18:00"}
    )
    assert r.status_code == 422
    assert _pubs(svc, draft_id) == []


def test_youtube_approve_with_short_lead_is_422(env):
    svc, draft_id, client, _ = env
    _make_ready(svc, draft_id)
    r = client.post(
        f"/drafts/{draft_id}/platforms/youtube/approve", data={"scheduled_at": "2026-11-24T06:05"}
    )
    assert r.status_code == 422 and "15 minutos" in r.text
    assert _pubs(svc, draft_id) == []


def test_reject_platform_and_reschedule(env):
    svc, draft_id, client, io_queue = env
    _make_ready(svc, draft_id)
    assert client.post(f"/drafts/{draft_id}/platforms/facebook/reject").status_code == 200
    client.post(
        f"/drafts/{draft_id}/platforms/tiktok/approve", data={"scheduled_at": "2026-11-25T18:00"}
    )
    io_queue.join()
    pubs = {p.platform: p for p in _pubs(svc, draft_id)}
    assert pubs[Platform.facebook].status == PubStatus.rejected
    r = client.post(
        f"/publications/{pubs[Platform.tiktok].id}/reschedule",
        data={"scheduled_at": "2026-11-26T20:30"},
    )
    assert r.status_code == 200
    with svc.session_factory() as s:
        when = s.get(Publication, pubs[Platform.tiktok].id).scheduled_at
    assert when == datetime(2026, 11, 27, 2, 30, tzinfo=UTC)


def test_regenerate_after_scheduling_is_409_and_offers_duplicate(env):
    svc, draft_id, client, io_queue = env
    _make_ready(svc, draft_id)
    client.post(
        f"/drafts/{draft_id}/platforms/youtube/approve", data={"scheduled_at": "2026-11-25T18:00"}
    )
    io_queue.join()
    assert _pubs(svc, draft_id)[0].status == PubStatus.scheduled
    r = client.post(f"/drafts/{draft_id}/regenerate", data={"note": "más corto"})
    assert r.status_code == 409
    assert f'hx-post="/drafts/{draft_id}/duplicate"' in r.text
    assert _jobs(svc) and all(j.kind == "approve" for j in _jobs(svc))


def test_regenerate_enqueues_job(env):
    svc, draft_id, client, _ = env
    r = client.post(f"/drafts/{draft_id}/regenerate", data={"note": "más corto"})
    assert r.status_code == 202
    assert [j.kind for j in _jobs(svc)] == ["regenerate"]


def test_duplicate_creates_new_draft_and_job(env):
    svc, draft_id, client, _ = env
    r = client.post(f"/drafts/{draft_id}/duplicate", data={"note": ""})
    assert r.status_code == 202
    with svc.session_factory() as s:
        drafts = list(s.scalars(select(Draft)))
    assert len(drafts) == 2
    new = next(d for d in drafts if d.id != draft_id)
    assert new.state == DraftState.authoring and new.idea_id == "a"
    assert [j.draft_id for j in _jobs(svc)] == [new.id]


def test_reject_draft(env):
    svc, draft_id, client, _ = env
    r = client.post(f"/drafts/{draft_id}/reject")
    assert r.status_code in (200, 303)
    with svc.session_factory() as s:
        assert s.get(Draft, draft_id).state == DraftState.rejected


def test_skip_example(env):
    svc, draft_id, client, _ = env
    with svc.session_factory() as s:
        s.get(Example, draft_id).validation = ExampleValidation.failed
        s.commit()
    assert client.post(f"/drafts/{draft_id}/example/skip").status_code == 200
    with svc.session_factory() as s:
        assert s.get(Example, draft_id).validation == ExampleValidation.skipped


# --- Beats -------------------------------------------------------------------------------


def test_nudge_moves_boundary_and_offers_rerender(env):
    svc, draft_id, client, _ = env
    _make_ready(svc, draft_id)
    r = client.post(f"/drafts/{draft_id}/beats/0/nudge", data={"delta": "0.25"})
    assert r.status_code == 200
    assert f'hx-post="/drafts/{draft_id}/rerender"' in r.text
    with svc.session_factory() as s:
        beats = json.loads(s.get(Draft, draft_id).alignment_json)["beats"]
    assert beats[0]["end"] == 6.25 and beats[1]["start"] == 6.25
    assert client.post(f"/drafts/{draft_id}/beats/0/nudge", data={"delta": "3"}).status_code == 422


# --- Publications ------------------------------------------------------------------------


def test_manual_package_and_mark_published(env):
    svc, draft_id, client, io_queue = env
    _make_ready(svc, draft_id)
    client.post(
        f"/drafts/{draft_id}/platforms/instagram/approve",
        data={"scheduled_at": "2026-11-25T19:00"},
    )
    io_queue.join()
    (pub,) = _pubs(svc, draft_id)
    assert pub.status == PubStatus.manual
    page = client.get("/publications")
    assert page.status_code == 200 and f"/publications/{pub.id}/package" in page.text
    z = client.get(f"/publications/{pub.id}/package")
    assert z.status_code == 200
    names = zipfile.ZipFile(io.BytesIO(z.content)).namelist()
    assert sorted(names) == ["caption.txt", "final.mp4", "thumb.png"]
    caption = zipfile.ZipFile(io.BytesIO(z.content)).read("caption.txt").decode("utf-8")
    assert "@bscodedev" in caption
    r = client.post(
        f"/publications/{pub.id}/mark-published", data={"url": "https://instagram.com/p/x"}
    )
    assert r.status_code == 200
    with svc.session_factory() as s:
        done = s.get(Publication, pub.id)
        assert done.status == PubStatus.published and done.url == "https://instagram.com/p/x"


def test_retry_failed_publication(env):
    svc, draft_id, client, io_queue = env
    _make_ready(svc, draft_id)
    with svc.session_factory() as s:
        pub = Publication(
            draft_id=draft_id,
            platform=Platform.youtube,
            status=PubStatus.failed,
            scheduled_at=CLOCK + timedelta(days=1),
            adapter="api",
            last_error="boom",
        )
        s.add(pub)
        s.commit()
        pub_id = pub.id
    assert client.post(f"/publications/{pub_id}/retry").status_code == 202
    io_queue.join()
    with svc.session_factory() as s:
        assert s.get(Publication, pub_id).status == PubStatus.scheduled


def _failed_yt(svc, draft_id, **extra):
    with svc.session_factory() as s:
        pub = Publication(
            draft_id=draft_id,
            platform=Platform.youtube,
            status=PubStatus.failed,
            scheduled_at=CLOCK - timedelta(hours=1),
            adapter="api",
            last_error="boom",
            **extra,
        )
        s.add(pub)
        s.commit()
        return pub.id


def test_failed_youtube_without_upload_shows_reschedule_and_post_works(env):
    svc, draft_id, client, _ = env
    _make_ready(svc, draft_id)
    pub_id = _failed_yt(svc, draft_id)
    page = client.get("/publications")
    assert f"/publications/{pub_id}/reschedule" in page.text
    r = client.post(f"/publications/{pub_id}/reschedule", data={"scheduled_at": "2026-11-25T18:00"})
    assert r.status_code == 200
    with svc.session_factory() as s:
        assert s.get(Publication, pub_id).status == PubStatus.pending


def test_failed_youtube_with_upload_hides_reschedule(env):
    svc, draft_id, client, _ = env
    _make_ready(svc, draft_id)
    pub_id = _failed_yt(svc, draft_id, external_id="vid123")
    assert f"/publications/{pub_id}/reschedule" not in client.get("/publications").text
    r = client.post(f"/publications/{pub_id}/reschedule", data={"scheduled_at": "2026-11-25T18:00"})
    assert r.status_code == 409


def test_late_double_tap_approve_youtube_shows_existing_row(env):
    svc, draft_id, client, io_queue = env
    _make_ready(svc, draft_id)
    url = f"/drafts/{draft_id}/platforms/youtube/approve"
    client.post(url, data={"scheduled_at": "2026-11-24T06:30"})  # 30 min ahead of 06:00 local
    io_queue.join()
    svc.clock = lambda: CLOCK + timedelta(minutes=20)  # now inside the 15 min lead
    r = client.post(url, data={"scheduled_at": "2026-11-24T06:30"})
    assert r.status_code == 200


# --- Status / security -------------------------------------------------------------------


def test_status_shows_doctor_checks_and_quota_today(env, monkeypatch):
    svc, draft_id, client, _ = env
    monkeypatch.setattr(
        web_app,
        "run_checks",
        lambda settings: [Check("ffmpeg", True, "C:/ffmpeg.exe"), Check("gh auth", False, "nope")],
    )
    with svc.session_factory() as s:
        for units, at in ((1700, CLOCK), (50, CLOCK), (999, CLOCK - timedelta(days=2))):
            record_event(s, draft_id, "publish_result", {"quota_units": units})
            s.flush()
            s.scalars(select(Event).order_by(Event.id.desc())).first().at = at
        s.commit()
    html = client.get("/status").text
    assert "ffmpeg" in html and "gh auth" in html
    assert 'id="quota-today">1750<' in html


def test_post_without_same_origin_is_403(env):
    _, draft_id, client, _ = env
    bad = client.post(f"/drafts/{draft_id}/reject", headers={"Origin": "https://evil.example"})
    assert bad.status_code == 403
    bare = TestClient(client.app, base_url=BASE)
    assert bare.post(f"/drafts/{draft_id}/reject").status_code == 403
    ref = bare.post(f"/drafts/{draft_id}/example/skip", headers={"Referer": "http://evil/x"})
    assert ref.status_code == 403


# --- fix round 1 -------------------------------------------------------------------------


def _upload(client, draft_id, body=b"\x1aE\xdf\xa3" + b"1" * 3000):
    return client.post(
        f"/drafts/{draft_id}/voice", files={"file": ("take.webm", body, "audio/webm")}
    )


def test_concurrent_uploads_one_202_one_409_and_voice_raw_untouched(env, monkeypatch):
    svc, draft_id, client, _ = env
    monkeypatch.setattr(drafts_routes, "probe", lambda p: AudioInfo(10.0, "opus", 48000, 1))
    raw = svc.media_dir(draft_id) / "voice_raw.webm"
    raw.write_bytes(b"OLD TAKE")
    codes: list[int] = []
    threads = [
        threading.Thread(target=lambda: codes.append(_upload(client, draft_id).status_code))
        for _ in range(2)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(codes) == [202, 409]
    assert [j.kind for j in _jobs(svc)] == ["voice"]
    assert raw.read_bytes() == b"OLD TAKE"  # the queued job copies its own upload later
    uploads = list(svc.media_dir(draft_id).glob("voice_upload*"))
    assert len(uploads) == 1 and uploads[0].stat().st_size == 3004


def test_upload_while_processing_is_409_before_touching_files(env, monkeypatch):
    svc, draft_id, client, _ = env
    monkeypatch.setattr(drafts_routes, "probe", lambda p: AudioInfo(10.0, "opus", 48000, 1))
    with svc.session_factory() as s:
        s.get(Draft, draft_id).state = DraftState.processing_voice
        s.commit()
    assert _upload(client, draft_id).status_code == 409
    assert list(svc.media_dir(draft_id).glob("voice_*")) == []


def test_voice_job_consumes_its_unique_upload(make_svc, tmp_path, monkeypatch):
    from bscode_studio.pipeline import voice_job

    svc = make_svc({"a": ["sql"]})
    (draft_id,) = run_batch(svc, NOW)
    upload = svc.media_dir(draft_id) / "voice_upload-abc.webm"
    upload.write_bytes(b"take")
    seen = {}

    def fake_clean(src, dst):
        seen["src"] = src.read_bytes()
        raise voice_job.VoiceInputError("Audio demasiado corto")

    monkeypatch.setattr(voice_job, "clean_voice", fake_clean)
    voice_job.process_voice(svc, draft_id, upload, consume=True)
    assert seen["src"] == b"take"
    assert not upload.exists()
    assert (svc.media_dir(draft_id) / "voice_raw.webm").read_bytes() == b"take"


def _failed_job(svc, draft_id, kind, error):
    with svc.session_factory() as s:
        job = Job(kind=kind, draft_id=draft_id, status="failed", error=error)
        s.add(job)
        s.commit()
        return job.id


def test_failed_job_shows_spanish_message_reload_and_details(env):
    svc, draft_id, client, _ = env
    job_id = _failed_job(svc, draft_id, "rerender", "InvalidTransition: draft is approved")
    r = client.get(f"/jobs/{job_id}", headers={"HX-Request": "true"})
    assert r.status_code == 200
    assert "hx-refresh" not in r.headers
    assert "El borrador cambió de estado" in r.text
    assert "data-reload" in r.text
    assert "<details" in r.text and "InvalidTransition: draft is approved" in r.text


def test_failed_approve_job_offers_retry(env, monkeypatch):
    svc, draft_id, client, io_queue = env
    _make_ready(svc, draft_id)

    def boom(*a, **k):
        raise RuntimeError("network down")

    monkeypatch.setattr(drafts_routes.approval, "approve", boom)
    r = client.post(
        f"/drafts/{draft_id}/platforms/tiktok/approve", data={"scheduled_at": "2026-11-25T18:00"}
    )
    io_queue.join()
    (job,) = _jobs(svc)
    html = client.get(f"/jobs/{job.id}").text
    assert f'hx-post="/drafts/{draft_id}/platforms/tiktok/approve"' in html
    assert "2026-11-25T18:00" in html
    assert "Algo falló" in html and "network down" in html
    assert r.status_code == 202


def test_draft_page_shows_latest_failed_job_until_newer_job(env):
    svc, draft_id, client, _ = env
    job_id = _failed_job(svc, draft_id, "voice", "AuthMissing: no token")
    assert f'hx-get="/jobs/{job_id}"' in client.get(f"/drafts/{draft_id}").text
    with svc.session_factory() as s:
        s.add(
            Job(
                kind="voice",
                draft_id=draft_id,
                status="done",
                created_at=datetime.now(UTC) + timedelta(seconds=5),
            )
        )
        s.commit()
    assert f'hx-get="/jobs/{job_id}"' not in client.get(f"/drafts/{draft_id}").text


def test_blank_idea_title_is_422(env):
    _, _, client, _ = env
    r = client.post("/ideas", data={"title": "  ", "keywords": ""})
    assert r.status_code == 422 and "tema" in r.text.lower()


def test_reschedule_allows_grace_but_rejects_older(env):
    svc, draft_id, client, io_queue = env
    _make_ready(svc, draft_id)
    client.post(
        f"/drafts/{draft_id}/platforms/tiktok/approve", data={"scheduled_at": "2026-11-25T18:00"}
    )
    io_queue.join()
    (pub,) = _pubs(svc, draft_id)
    # CLOCK is 06:00 local; 05:58 is inside the 300 s grace, 05:50 is not.
    ok = client.post(
        f"/publications/{pub.id}/reschedule", data={"scheduled_at": "2026-11-24T05:58"}
    )
    assert ok.status_code == 200
    late = client.post(
        f"/publications/{pub.id}/reschedule", data={"scheduled_at": "2026-11-24T05:50"}
    )
    assert late.status_code == 422


def test_package_temp_zip_removed_on_error(env, monkeypatch):
    svc, draft_id, client, io_queue = env
    _make_ready(svc, draft_id)
    client.post(
        f"/drafts/{draft_id}/platforms/instagram/approve",
        data={"scheduled_at": "2026-11-25T19:00"},
    )
    io_queue.join()
    (pub,) = _pubs(svc, draft_id)
    from bscode_studio.web.routes import publications as pub_routes

    made = []
    real_mkstemp = pub_routes.tempfile.mkstemp

    def spy(*a, **k):
        fd, path = real_mkstemp(*a, **k)
        made.append(path)
        return fd, path

    def broken(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(pub_routes.tempfile, "mkstemp", spy)
    monkeypatch.setattr(pub_routes.zipfile, "ZipFile", broken)
    r = client.get(f"/publications/{pub.id}/package")
    assert r.status_code == 500
    assert made and not os.path.exists(made[0])


def test_untrusted_host_header_is_400(env):
    _, _, client, _ = env
    assert client.get("/", headers={"Host": "evil.example"}).status_code == 400
    assert client.get("/", headers={"Host": "box.tail1234.ts.net"}).status_code != 400
    assert client.get("/", headers={"Host": "localhost:8765"}).status_code != 400


def test_extra_allowed_hosts_setting(make_svc):
    svc = make_svc({"a": ["sql"]}, clock=lambda: CLOCK)
    svc.settings.allowed_hosts = ["panel.example.test"]
    queue = JobQueue(svc.session_factory, media_dir=svc.settings.media_dir)
    client = TestClient(web_app.create_app(svc, queue, io_queue=queue))
    assert client.get("/", headers={"Host": "panel.example.test"}).status_code != 400


def test_past_due_manual_publication_is_flagged_pendiente(env):
    svc, draft_id, client, _ = env
    _make_ready(svc, draft_id)
    with svc.session_factory() as s:
        for plat, delta in (
            (Platform.instagram, -timedelta(hours=2)),
            (Platform.tiktok, timedelta(days=1)),
        ):
            s.add(
                Publication(
                    draft_id=draft_id,
                    platform=plat,
                    status=PubStatus.manual,
                    scheduled_at=CLOCK + delta,
                    adapter="manual",
                )
            )
        s.commit()
    page = client.get("/publications").text
    assert page.count("pendiente") == 1


# --- discard / delete (panel) ------------------------------------------------------------


def _set_state(svc, draft_id, state, error=None):
    with svc.session_factory() as s:
        d = s.get(Draft, draft_id)
        d.state, d.error = state, error
        s.commit()


def _add_pub(svc, draft_id, platform, status, **kw):
    with svc.session_factory() as s:
        s.add(Publication(draft_id=draft_id, platform=platform, status=status, **kw))
        s.commit()


def test_discard_ready_draft_with_undecided_and_rejected_platforms(env):
    svc, draft_id, client, _ = env
    _make_ready(svc, draft_id)
    _add_pub(svc, draft_id, Platform.youtube, PubStatus.rejected)
    _add_pub(svc, draft_id, Platform.tiktok, PubStatus.manual)
    assert "Descartar borrador" in client.get(f"/drafts/{draft_id}").text
    r = client.post(f"/drafts/{draft_id}/reject")
    assert r.status_code == 200 and r.headers["HX-Redirect"] == "/"
    with svc.session_factory() as s:
        assert s.get(Draft, draft_id).state == DraftState.rejected
    assert {p.status for p in _pubs(svc, draft_id)} == {PubStatus.rejected}
    assert f'/drafts/{draft_id}"' not in client.get("/").text


def test_discard_failed_draft_and_today_quick_actions(env):
    svc, draft_id, client, _ = env
    _set_state(svc, draft_id, DraftState.failed, "LRCLIB: no synced lyrics")
    today = client.get("/").text
    assert f'hx-post="/drafts/{draft_id}/reject"' in today
    assert f'hx-post="/drafts/{draft_id}/delete"' in today
    assert client.post(f"/drafts/{draft_id}/reject").status_code == 200
    with svc.session_factory() as s:
        assert s.get(Draft, draft_id).state == DraftState.rejected


def test_discard_refused_once_something_went_live(env):
    svc, draft_id, client, _ = env
    _make_ready(svc, draft_id)
    _add_pub(svc, draft_id, Platform.youtube, PubStatus.scheduled, external_id="yt1")
    assert "Descartar borrador" not in client.get(f"/drafts/{draft_id}").text
    assert client.post(f"/drafts/{draft_id}/reject").status_code == 409
    with svc.session_factory() as s:
        assert s.get(Draft, draft_id).state == DraftState.ready_for_review


def test_delete_draft_removes_rows_and_media(env):
    svc, draft_id, client, _ = env
    _set_state(svc, draft_id, DraftState.failed, "boom")
    _add_pub(svc, draft_id, Platform.youtube, PubStatus.rejected)
    with svc.session_factory() as s:
        record_event(s, draft_id, "draft_failed", {})
        s.add(Job(draft_id=draft_id, kind="lyrics", status=JobStatus.failed))
        s.commit()
    mdir = svc.media_dir(draft_id)
    (mdir / "preview.mp4").write_bytes(b"x")
    assert client.post(f"/drafts/{draft_id}/delete").status_code == 400  # no confirmation
    r = client.post(f"/drafts/{draft_id}/delete", data={"confirm": "eliminar"})
    assert r.status_code == 200 and r.headers["HX-Redirect"] == "/"
    with svc.session_factory() as s:
        assert s.get(Draft, draft_id) is None
        for model in (Publication, Event, Job, PlatformText, Example):
            assert not list(s.scalars(select(model).where(model.draft_id == draft_id)))
    assert not mdir.exists()
    assert client.get(f"/drafts/{draft_id}").status_code == 404


def test_delete_refused_after_any_publication(env):
    svc, draft_id, client, _ = env
    _make_ready(svc, draft_id)
    _add_pub(svc, draft_id, Platform.youtube, PubStatus.rejected)
    with svc.session_factory() as s:
        record_event(s, draft_id, "published", {"platform": "tiktok"})
        s.commit()
    r = client.post(f"/drafts/{draft_id}/delete", data={"confirm": "eliminar"})
    assert r.status_code == 409
    with svc.session_factory() as s:
        assert s.get(Draft, draft_id) is not None


def test_delete_refused_while_a_job_runs(env):
    svc, draft_id, client, _ = env
    _set_state(svc, draft_id, DraftState.failed)
    with svc.session_factory() as s:
        s.add(Job(draft_id=draft_id, kind="rerender", status=JobStatus.running))
        s.commit()
    r = client.post(f"/drafts/{draft_id}/delete", data={"confirm": "eliminar"})
    assert r.status_code == 409


def test_tiktok_inbox_item_shows_clear_label_not_overdue(env):
    svc, draft_id, client, _ = env
    _make_ready(svc, draft_id)
    _add_pub(
        svc,
        draft_id,
        Platform.tiktok,
        PubStatus.manual,
        adapter="api",
        external_id="ttp:p1",
        scheduled_at=CLOCK - timedelta(hours=2),
    )
    page = client.get("/publications").text + client.get(f"/drafts/{draft_id}").text
    assert "En tu bandeja de TikTok: ábrelo y publícalo" in page
    assert "Publicar a mano" not in page
    assert 'class="chip overdue"' not in page


# --- TikTok Direct Post form ------------------------------------------------------------


class FakeDirectTikTok:
    platform = Platform.tiktok
    mode = "api"
    native_schedule = False
    direct = True

    def __init__(self, options=("PUBLIC_TO_EVERYONE", "SELF_ONLY"), comment_disabled=True):
        from bscode_studio.publish.tiktok import CreatorInfo

        self.info = CreatorInfo(
            username="bscodedev",
            nickname="BSCode",
            avatar_url="https://p16.example/a.jpg",
            privacy_options=list(options),
            comment_disabled=comment_disabled,
            max_duration_sec=600,
        )

    def creator_info(self):
        return self.info

    def can_resume(self, external_id):
        return False

    def submit(self, ctx):  # pragma: no cover - loop-scheduled, not called on approve
        raise AssertionError

    def check(self, external_id):  # pragma: no cover
        raise AssertionError


@pytest.fixture
def direct_env(env):
    from bscode_studio.web import tiktok_view

    svc, draft_id, client, io_queue = env
    tiktok_view.clear_cache()
    svc.publishers[Platform.tiktok] = FakeDirectTikTok()
    _make_ready(svc, draft_id)
    yield svc, draft_id, client, io_queue
    tiktok_view.clear_cache()


def test_tiktok_direct_form_shows_creator_privacy_without_default_and_consent(direct_env):
    svc, draft_id, client, _ = direct_env
    page = client.get(f"/drafts/{draft_id}").text
    assert "Se publicará en <strong>BSCode</strong>" in page and "@bscodedev" in page
    assert '<option value="" selected disabled>Elige una opción</option>' in page
    assert '<option value="PUBLIC_TO_EVERYONE">Todos</option>' in page
    assert '<option value="SELF_ONLY">Solo yo</option>' in page
    assert 'name="tt_comment" disabled' in page  # account disables comments
    assert 'name="tt_duet" >' in page or 'name="tt_duet">' in page
    assert "Confirmación de uso de música" in page
    assert "Revelar contenido comercial" in page


def test_tiktok_direct_approve_requires_privacy(direct_env):
    svc, draft_id, client, _ = direct_env
    when = (CLOCK + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
    r = client.post(f"/drafts/{draft_id}/platforms/tiktok/approve", data={"scheduled_at": when})
    assert r.status_code == 422
    assert "Elige quién puede ver el video." in r.text
    r = client.post(
        f"/drafts/{draft_id}/platforms/tiktok/approve",
        data={"scheduled_at": when, "tt_privacy": "PUBLIC_TO_EVERYONE", "tt_disclose": "on"},
    )
    assert r.status_code == 422 and "tu marca" in r.text
    r = client.post(
        f"/drafts/{draft_id}/platforms/tiktok/approve",
        data={
            "scheduled_at": when,
            "tt_privacy": "SELF_ONLY",
            "tt_disclose": "on",
            "tt_brand_content": "on",
        },
    )
    assert r.status_code == 422 and "no puede ser privado" in r.text


def test_tiktok_direct_approve_stores_choices_for_the_publisher(direct_env):
    svc, draft_id, client, io_queue = direct_env
    when = (CLOCK + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
    r = client.post(
        f"/drafts/{draft_id}/platforms/tiktok/approve",
        data={
            "scheduled_at": when,
            "tt_privacy": "SELF_ONLY",
            "tt_comment": "on",  # forced off: the account disables comments
            "tt_stitch": "on",
        },
    )
    assert r.status_code == 202
    deadline = datetime.now() + timedelta(seconds=10)
    path = svc.media_dir(draft_id) / "tiktok_post.json"
    while not path.exists() and datetime.now() < deadline:
        threading.Event().wait(0.05)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["privacy_level"] == "SELF_ONLY"
    assert saved["allow_comment"] is False and saved["allow_stitch"] is True
    assert saved["brand_content"] is False


def _add_radar_lyrics(svc, idea_id, title, kws, score=95.0):
    import sqlite3

    conn = sqlite3.connect(svc.radar.path)
    conn.execute(
        "INSERT INTO ideas VALUES (?,?,?,?,?,?,?,?,?,?)",
        (idea_id, "2026-12-10T00:00:00Z", "youtube", "lyrics", "es", title, json.dumps(kws),
         "[]", score, "new"),
    )  # fmt: skip
    conn.commit()
    conn.close()


def test_lyrics_suggestions_list_only_synced_songs_and_one_tap_creates(env):
    from conftest import radar_status

    svc, _, client, _ = env
    _add_radar_lyrics(svc, "ly1", "47 x kevin", ["bulin 47 dame hombro"])
    _add_radar_lyrics(svc, "ly2", "sin letra", ["cancion rara nada"])
    table = {
        "bulin 47 dame hombro": [
            {"artistName": "Bulin 47", "trackName": "Dame Hombro", "syncedLyrics": "[00:01.00] a"}
        ],
        "cancion rara nada": [{"artistName": "Z", "trackName": "Q", "syncedLyrics": None}],
    }
    client.app.state.lyrics_search = lambda q: table.get(q, [])

    html = client.get("/lyrics/suggestions").text
    assert "Dame Hombro · Bulin 47" in html
    assert 'value="ly1"' in html and 'value="ly2"' not in html

    resp = client.post(
        "/lyrics",
        data={"artist": "Bulin 47", "title": "Dame Hombro", "language": "es", "radar_id": "ly1"},
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert radar_status(svc.radar, "ly1") == "selected"
    assert "Dame Hombro" not in client.get("/lyrics/suggestions").text


def test_lyrics_suggestions_empty_without_radar_lyrics(env):
    _, _, client, _ = env
    client.app.state.lyrics_search = lambda q: (_ for _ in ()).throw(AssertionError("no lookup"))
    assert client.get("/lyrics/suggestions").text.strip() == ""


# --- Panel modernization (Tasks 12-14) --------------------------------------------------


def test_tokens_css_route_and_stylesheet_order(env):
    _, _, client, _ = env
    r = client.get("/tokens.css")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/css")
    css = r.text
    for token in ("--bg:", "--surface:", "--fg:", "--muted:", "--line:", "--accent:", "--warn:"):
        assert token in css
    assert "@font-face" in css and "/static/fonts/" in css

    html = client.get("/").text
    tok_pos = html.index('href="/tokens.css"')
    app_pos = html.index('href="/static/app.css"')
    assert tok_pos < app_pos


def test_today_polls_only_while_processing(env):
    svc, draft_id, client, _ = env
    # Idle (awaiting_voice, no active jobs) -> no polling attribute
    assert 'hx-trigger="every 5s"' not in client.get("/").text
    assert 'hx-trigger="every 5s"' not in client.get("/today/list").text

    # Draft processing -> polling active
    _set_state(svc, draft_id, DraftState.processing_voice)
    today_html = client.get("/").text
    assert 'hx-get="/today/list"' in today_html
    assert 'hx-trigger="every 5s"' in today_html

    # Back to ready_for_review, but a queued job exists -> polling still active
    _make_ready(svc, draft_id)
    with svc.session_factory() as s:
        job = Job(draft_id=draft_id, kind="rerender", status=JobStatus.queued)
        s.add(job)
        s.commit()
        job_id = job.id
    assert 'hx-trigger="every 5s"' in client.get("/").text

    # Job finishes -> polling stops
    with svc.session_factory() as s:
        s.get(Job, job_id).status = JobStatus.done
        s.commit()
    assert 'hx-trigger="every 5s"' not in client.get("/").text


def test_status_polls_only_while_processing_and_uses_text_chips(env, monkeypatch):
    svc, draft_id, client, _ = env
    monkeypatch.setattr(
        web_app,
        "run_checks",
        lambda settings: [Check("ffmpeg", True, "ok"), Check("gh auth", False, "nope", False)],
    )
    idle_html = client.get("/status").text
    assert 'hx-trigger="every 5s"' not in idle_html
    assert 'hx-trigger="every 5s"' not in client.get("/status/checks").text
    assert "OK" in idle_html and "Aviso" in idle_html

    with svc.session_factory() as s:
        s.add(Job(draft_id=draft_id, kind="voice", status=JobStatus.running))
        s.commit()
    busy_html = client.get("/status").text
    assert 'hx-get="/status/checks"' in busy_html
    assert 'hx-trigger="every 5s"' in busy_html


def test_stepper_marks_current_state_for_each_stage(env):
    import re

    svc, draft_id, client, _ = env

    def current_step() -> str:
        html = client.get(f"/drafts/{draft_id}").text
        m = re.search(
            r'<li[^>]*aria-current="step"[^>]*>.*?<span class="step-label">([^<]+)</span>',
            html,
            re.DOTALL,
        )
        assert m, "missing aria-current=step"
        return m.group(1).strip()

    assert current_step() == "Grabar"
    assert 'hx-trigger="every 5s"' not in client.get(f"/drafts/{draft_id}").text

    _set_state(svc, draft_id, DraftState.processing_voice)
    assert current_step() == "Procesando"
    assert 'hx-trigger="every 5s"' in client.get(f"/drafts/{draft_id}").text

    _make_ready(svc, draft_id)
    assert current_step() == "Revisar"
    assert 'hx-trigger="every 5s"' not in client.get(f"/drafts/{draft_id}").text

    _set_state(svc, draft_id, DraftState.approved)
    _add_pub(svc, draft_id, Platform.youtube, PubStatus.scheduled)
    assert current_step() == "Aprobar"

    with svc.session_factory() as s:
        for p in s.scalars(select(Publication).where(Publication.draft_id == draft_id)):
            p.status = PubStatus.published
        s.commit()
    assert current_step() == "Publicado"


def test_beat_timeline_segments_sum_to_100_and_mark_low_confidence(env):
    import re

    svc, draft_id, client, _ = env
    _make_ready(svc, draft_id)
    # Uneven durations to verify proportionality and exact 100% sum.
    durs = [3.0, 7.5, 4.2, 8.1, 2.2]
    t = 0.0
    beats = []
    for dur, conf in zip(durs, CONFIDENCES, strict=True):
        beats.append({"start": t, "end": t + dur, "confidence": conf, "words": []})
        t += dur
    with svc.session_factory() as s:
        s.get(Draft, draft_id).alignment_json = json.dumps({"words": [], "beats": beats})
        s.commit()

    html = client.get(f"/drafts/{draft_id}").text
    pcts = [float(x) for x in re.findall(r'data-pct="([0-9.]+)"', html)]
    assert len(pcts) == 5
    assert sum(pcts) == pytest.approx(100.0, abs=0.05)
    # Longest beat (index 3, 8.1s) must be wider than shortest beat (index 4, 2.2s)
    assert pcts[3] > pcts[1] > pcts[2] > pcts[0] > pcts[4]
    # Low-confidence beats get text "baja" (not color alone)
    timeline_html = html.split('class="beat-timeline"', 1)[1].split('<ol class="beat-list"', 1)[0]
    assert timeline_html.count("baja") == 2


def test_video_vtt_track_present_only_when_file_exists(env):
    svc, draft_id, client, _ = env
    _make_ready(svc, draft_id)
    html = client.get(f"/drafts/{draft_id}").text
    expected = (
        f'<track kind="captions" srclang="es" label="Español" '
        f'src="/drafts/{draft_id}/media/captions.es.vtt" default>'
    )
    assert expected in html

    (svc.media_dir(draft_id) / "captions.es.vtt").unlink()
    html_no_vtt = client.get(f"/drafts/{draft_id}").text
    assert "<track " not in html_no_vtt


def test_form_errors_include_aria_invalid_and_describedby(env):
    svc, draft_id, client, _ = env
    _make_ready(svc, draft_id)
    r = client.post(f"/drafts/{draft_id}/texts/youtube", data=_yt_form(title_es="x" * 101))
    assert r.status_code == 422
    assert 'id="errors-youtube"' in r.text
    assert 'aria-invalid="true" aria-describedby="errors-youtube"' in r.text

    _add_pub(svc, draft_id, Platform.instagram, PubStatus.manual, adapter="manual")
    (pub,) = _pubs(svc, draft_id)
    bad_url = client.post(f"/publications/{pub.id}/mark-published", data={"url": "not-a-url"})
    assert bad_url.status_code == 422
    assert f'id="pub-err-{pub.id}"' in bad_url.text
    assert f'aria-invalid="true" aria-describedby="pub-err-{pub.id}"' in bad_url.text


def test_destructive_confirmations_use_data_confirm_not_hx_confirm(env):
    svc, draft_id, client, _ = env
    _set_state(svc, draft_id, DraftState.failed, "boom")
    for path in ("/", f"/drafts/{draft_id}"):
        html = client.get(path).text
        assert "hx-confirm=" not in html
        assert "data-confirm=" in html
        assert """hx-vals='{"confirm": "eliminar"}'""" in html


def test_brand_logo_route_serves_png_and_404_when_missing(env, tmp_path, monkeypatch):
    svc, _, client, _ = env
    r = client.get("/logo.png")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    assert r.headers["cache-control"] == "public, max-age=86400"
    assert r.content.startswith(b"\x89PNG\r\n\x1a\n")

    html = client.get("/").text
    assert 'src="/logo.png"' in html
    assert "brand-badge" not in html

    monkeypatch.setattr(svc, "brand_dir", tmp_path)
    missing = client.get("/logo.png")
    assert missing.status_code == 404

    (tmp_path / "marca.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>", "utf-8")
    monkeypatch.setattr(svc, "brand", replace(svc.brand, logo="marca.svg"))
    assert client.get("/logo.png").headers["content-type"] == "image/svg+xml"


def test_draft_page_flags_custom_scene_fallback(env):
    from bscode_studio.db.session import record_event

    svc, draft_id, client, _ = env
    assert "escena animada" not in client.get(f"/drafts/{draft_id}").text
    from bscode_studio.storyboard.fallback import keyword_fallback

    sb = _storyboard(svc, draft_id)
    replaced = keyword_fallback(sb.beats[1])
    sb = sb.model_copy(update={"beats": [sb.beats[0], replaced, *sb.beats[2:]]})
    with svc.session_factory() as s:
        s.get(Draft, draft_id).storyboard_json = sb.model_dump_json()
        record_event(s, draft_id, "custom_fallback", {"beats": [replaced.id, "gone"]})
        s.commit()
    html = client.get(f"/drafts/{draft_id}").text
    assert "1 escena animada no pasó la revisión" in html


@pytest.mark.parametrize(
    ("cached", "published", "notice"),
    [
        ({"wave": "from manim import *\n"}, False, True),  # written for the old engine
        ({}, False, True),
        ({"wave": '<div class="card">Una onda</div>'}, False, False),
        ({"wave": "from manim import *\n"}, True, False),  # its video kept the old scene
        (None, False, False),  # scenes not written yet
        ("{broken", False, False),
    ],
)
def test_draft_page_flags_cached_scene_code_the_renderer_refuses(env, cached, published, notice):
    svc, draft_id, client, _ = env
    sb = _storyboard(svc, draft_id)
    wave = {
        **sb.beats[1].model_dump(),
        "id": "wave",
        "kind": "custom",
        "params": {"description": "una onda"},
    }
    data = sb.model_dump(mode="json")
    data["beats"][1] = wave
    with svc.session_factory() as s:
        s.get(Draft, draft_id).storyboard_json = json.dumps(data)
        if published:
            s.add(
                Publication(
                    draft_id=draft_id, platform=Platform.youtube, status=PubStatus.published
                )
            )
        s.commit()
    cache = svc.media_dir(draft_id) / "custom_code.json"
    cache.unlink(missing_ok=True)
    if cached is not None:
        cache.write_text(cached if isinstance(cached, str) else json.dumps(cached), "utf-8")
    r = client.get(f"/drafts/{draft_id}")
    assert r.status_code == 200
    assert ("1 escena animada no pasó la revisión" in r.text) is notice


def test_today_poll_swap_skips_entry_animation_and_keeps_ids(env):
    svc, draft_id, client, _ = env
    _set_state(svc, draft_id, DraftState.processing_voice)
    r = client.get("/today/list", headers={"HX-Request": "true"})
    assert r.status_code == 200
    assert "stagger" not in r.text
    assert "transition:false" in r.text
    assert f'id="open-{draft_id}"' in r.text
    assert "stagger" in client.get("/").text

    _set_state(svc, draft_id, DraftState.failed, "boom")
    failed_html = client.get("/today/list", headers={"HX-Request": "true"}).text
    assert f'id="open-{draft_id}"' in failed_html
    assert f'id="discard-{draft_id}"' in failed_html
    assert f'id="delete-{draft_id}"' in failed_html


def test_status_poll_swap_skips_entry_animation(env, monkeypatch):
    svc, draft_id, client, _ = env
    monkeypatch.setattr(
        web_app,
        "run_checks",
        lambda settings: [Check("ffmpeg", True, "ok"), Check("gh auth", False, "nope", False)],
    )
    with svc.session_factory() as s:
        s.add(Job(draft_id=draft_id, kind="voice", status=JobStatus.running))
        s.commit()
    poll_html = client.get("/status/checks", headers={"HX-Request": "true"}).text
    assert "stagger" not in poll_html
    assert "transition:false" in poll_html
    assert "stagger" in client.get("/status").text


@pytest.mark.parametrize(
    ("failing", "lede"),
    [
        (0, "Todo lo necesario funciona"),
        (1, "1 comprobación con fallo"),
        (2, "2 comprobaciones con fallo"),
    ],
)
def test_status_lede_spells_the_failing_count(env, monkeypatch, failing, lede):
    _, _, client, _ = env
    checks = [Check(f"check-{i}", i >= failing, "detalle") for i in range(3)]
    monkeypatch.setattr(web_app, "run_checks", lambda settings: checks)
    assert f'<p class="lede">{lede}</p>' in client.get("/status").text


def test_polling_partials_never_use_plain_outerhtml_swap():
    import re
    from pathlib import Path

    templates_dir = Path(web_app.__file__).parent / "templates"
    tag_re = re.compile(r"<(?:{%.*?%}|{{.*?}}|[^<>])*>", re.DOTALL)
    polling_tags = 0
    for path in sorted(templates_dir.rglob("*.html")):
        html = path.read_text(encoding="utf-8")
        for tag in tag_re.findall(html):
            if 'hx-trigger="every' in tag:
                polling_tags += 1
                assert 'hx-swap="outerHTML"' not in tag, f"{path.name} uses plain outerHTML: {tag}"
                assert "transition:false" in tag, f"{path.name} missing transition:false: {tag}"
    assert polling_tags >= 4


def test_app_js_pauses_polling_while_dialog_open():
    from pathlib import Path

    js = (Path(web_app.__file__).parent / "static" / "app.js").read_text(encoding="utf-8")
    assert "htmx:beforeRequest" in js
    assert "dialog[open]" in js
    assert "preventDefault" in js


# --- Union style (Task 4) ---------------------------------------------------------------


def test_today_groups_have_icon_heading(make_svc):
    import re

    svc = make_svc({"a": ["sql"], "b": ["python"], "c": ["git"]}, clock=lambda: CLOCK)
    svc.settings.drafts_per_batch = 3
    d_ready, d_voice, d_failed = run_batch(svc, NOW)
    _make_ready(svc, d_ready)
    _set_state(svc, d_failed, DraftState.failed, "boom")
    queue = JobQueue(svc.session_factory, media_dir=svc.settings.media_dir)
    client = TestClient(web_app.create_app(svc, queue, io_queue=queue), base_url=BASE)

    html = client.get("/").text
    for key, tone in (
        ("ready_for_review", "tone-blue"),
        ("awaiting_voice", "tone-orange"),
        ("failed", "tone-red"),
    ):
        section = html.split(f'id="group-{key}"', 1)[1].split("</section>", 1)[0]
        m = re.search(r"<h2\b[^>]*>(.*?)</h2>", section, re.DOTALL)
        assert m, f"missing h2 in group-{key}"
        h2 = m.group(1)
        assert "sec-ico" in h2 and tone in h2, f"missing icon tile/tone in group-{key}: {h2}"
        assert 'aria-hidden="true"' in h2
        assert "<svg" in h2
        sub = re.search(r'<small class="sec-sub">([^<]+)</small>', h2)
        assert sub and sub.group(1).strip(), f"missing subtitle in group-{key}: {h2}"


def test_publications_and_status_headings_have_icons(env, monkeypatch):
    import re

    svc, draft_id, client, _ = env
    _make_ready(svc, draft_id)
    _add_pub(
        svc, draft_id, Platform.instagram, PubStatus.manual, scheduled_at=CLOCK, adapter="manual"
    )
    _add_pub(
        svc,
        draft_id,
        Platform.youtube,
        PubStatus.scheduled,
        scheduled_at=CLOCK + timedelta(days=1),
        adapter="api",
    )
    _add_pub(
        svc,
        draft_id,
        Platform.tiktok,
        PubStatus.published,
        scheduled_at=CLOCK - timedelta(days=1),
        adapter="api",
    )
    monkeypatch.setattr(
        web_app,
        "run_checks",
        lambda settings: [Check("ffmpeg", True, "ok")],
    )

    for path, min_headings in (("/publications", 3), ("/status", 6), (f"/drafts/{draft_id}", 4)):
        html = client.get(path).text
        main = html.split("<main", 1)[1].split("</main>", 1)[0]
        headings = re.findall(r"<h2\b[^>]*>.*?</h2>", main, re.DOTALL)
        assert len(headings) >= min_headings, (
            f"{path}: expected >= {min_headings} h2, got {len(headings)}"
        )
        for h2 in headings:
            assert "sec-ico" in h2, f"{path}: h2 missing .sec-ico: {h2}"
            assert 'aria-hidden="true"' in h2, f"{path}: h2 icon missing aria-hidden: {h2}"
            sub = re.search(r'<small class="sec-sub">([^<]+)</small>', h2)
            assert sub and sub.group(1).strip(), f"{path}: h2 missing .sec-sub: {h2}"


def test_lede_is_serif_accent():
    import re
    from pathlib import Path

    css = (Path(web_app.__file__).parent / "static" / "app.css").read_text(encoding="utf-8")
    m = re.search(r"\.page-head\s+\.lede\s*\{([^}]*)\}", css, re.DOTALL)
    assert m, "missing .page-head .lede rule in app.css"
    body = m.group(1)
    assert "var(--serif)" in body
    assert "italic" in body
    assert "var(--warn)" in body


def test_card_accent_by_state():
    import re
    from pathlib import Path

    css = (Path(web_app.__file__).parent / "static" / "app.css").read_text(encoding="utf-8")
    for state in ("ready_for_review", "awaiting_voice", "failed"):
        assert re.search(
            rf"\.draft-card:has\(\.chip\.state-{state}\)[^{{]*\{{[^}}]*border-color:",
            css,
            re.DOTALL,
        ), f"missing .draft-card state accent rule for {state}"
