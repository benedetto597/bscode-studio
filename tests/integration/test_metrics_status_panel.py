"""Estado → Métricas: the YouTube channel, the last failed reading and when to renew Meta."""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from bscode_studio.db.models import SocialMetric
from bscode_studio.jobs.queue import JobQueue
from bscode_studio.metrics import collect
from bscode_studio.metrics.accounts import YOUTUBE_KEY, AccountToken, save_token
from bscode_studio.metrics.collect import Result
from bscode_studio.metrics.last_results import load_results, save_results
from bscode_studio.metrics.renewal import RENEW_AFTER, WARN_BEFORE, renew_by
from bscode_studio.publish.meta_auth import (
    MetaToken,
    load_meta_token,
    mark_meta_revoked,
    save_meta_token,
)
from bscode_studio.publish.youtube_auth import TOKEN_FILE
from bscode_studio.web import app as web_app

NOW = datetime(2026, 12, 24, 20, 0, tzinfo=UTC)
CONNECTED = datetime(2026, 12, 24, 15, 0, tzinfo=UTC)  # 90 days later: 2027-03-24


@pytest.fixture
def panel(make_svc):
    clock = {"now": NOW}
    svc = make_svc({"a": ["sql"]}, clock=lambda: clock["now"])
    svc.settings.enable_youtube = True
    svc.settings.metrics_accounts = {"marca_uno": "instagram_page:Mi Arte", "marca_fb": "facebook"}
    app = web_app.create_app(
        svc, JobQueue(svc.session_factory), io_queue=JobQueue(svc.session_factory)
    )
    return svc, TestClient(app, base_url="http://127.0.0.1"), clock


def _row(html: str, key: str) -> str:
    match = re.search(rf'<li[^>]*id="metrics-{key}".*?</li>', html, re.DOTALL)
    assert match, f"no row for {key}"
    return match.group(0)


def _youtube_token(svc) -> None:
    svc.settings.secrets_dir.mkdir(parents=True, exist_ok=True)
    (svc.settings.secrets_dir / TOKEN_FILE).write_text('{"token": "yt-SECRET"}', encoding="utf-8")


def _page_token(svc, key: str = "marca_uno", network: str = "instagram", when=CONNECTED) -> None:
    save_token(
        svc.settings.secrets_dir,
        key,
        AccountToken(
            network, key, key, "tok-SECRET", refreshed_at=when, via_page=network == "instagram"
        ),
    )


# --- YouTube row and last failure ----------------------------------------------------------


def test_youtube_has_its_own_row(panel):
    svc, client, _ = panel
    row = _row(client.get("/status").text, YOUTUBE_KEY)
    assert "YouTube" in row and "Sin conexión" in row
    assert "auth youtube" in row  # authorized on the PC, not from the panel
    assert "/auth/metrics/" not in row and "<form" not in row
    _youtube_token(svc)
    with svc.session_factory() as session:
        session.add(
            SocialMetric(
                account_key=YOUTUBE_KEY,
                network="youtube",
                metric_date=date(2026, 12, 23),
                followers=1,
                fetched_at=datetime(2026, 12, 24, 9, 0, tzinfo=UTC),
            )
        )
        session.commit()
    html = client.get("/status").text
    row = _row(html, YOUTUBE_KEY)
    assert "Conectado" in row and "Última lectura: 2026-12-24" in row
    assert "SECRET" not in html


def test_without_youtube_there_is_no_row(panel):
    svc, client, _ = panel
    svc.settings.enable_youtube = False
    assert f'id="metrics-{YOUTUBE_KEY}"' not in client.get("/status").text


def test_a_failed_reading_is_visible_until_the_next_good_one(panel):
    svc, client, _ = panel
    _youtube_token(svc)
    _page_token(svc)
    data = svc.settings.data_dir
    save_results(
        data,
        [
            Result(YOUTUBE_KEY, "youtube", "error", "YouTube respondió HTTP 500"),
            Result("marca_uno", "instagram", "partial", "Faltan <b>datos</b>"),
        ],
        datetime(2026, 12, 24, 9, 0, tzinfo=UTC),
    )
    html = client.get("/status").text
    row = _row(html, YOUTUBE_KEY)
    assert "YouTube respondió HTTP 500" in row and "2026-12-24" in row and "Falló" in row
    other = _row(html, "marca_uno")
    assert "Incompleta" in other and "&lt;b&gt;" in other  # escaped
    save_results(data, [Result(YOUTUBE_KEY, "youtube", "ok")], NOW)
    html = client.get("/status").text
    assert "HTTP 500" not in html and "Incompleta" in _row(html, "marca_uno")


def test_youtube_asks_to_reconnect_when_google_refuses_it(panel):
    svc, client, _ = panel
    _youtube_token(svc)
    save_results(
        svc.settings.data_dir,
        [Result(YOUTUBE_KEY, "youtube", "reconnect", "Vuelve a autorizar YouTube")],
        NOW,
    )
    row = _row(client.get("/status").text, YOUTUBE_KEY)
    assert "Reconectar" in row and "auth youtube" in row and "Conectado" not in row


def test_every_reading_is_remembered(panel, monkeypatch):
    svc, _, _ = panel
    outcomes = {
        "marca_uno": Result("marca_uno", "instagram", "ok"),
        "marca_fb": Result("marca_fb", "facebook", "error", "x" * 900),
        YOUTUBE_KEY: Result(YOUTUBE_KEY, "youtube", "ok"),
    }
    monkeypatch.setattr(collect, "_collect_account", lambda s, sf, a, now, http: outcomes[a.key])
    collect.collect_all(svc.settings, svc.session_factory, NOW)
    stored = load_results(svc.settings.data_dir)
    assert set(stored) == set(outcomes)
    assert stored["marca_fb"].status == "error" and len(stored["marca_fb"].detail) <= 300
    assert stored["marca_uno"].at == NOW
    outcomes["marca_uno"] = Result("marca_uno", "instagram", "error", "boom")
    collect.collect_all(svc.settings, svc.session_factory, NOW, only={"marca_uno"})
    stored = load_results(svc.settings.data_dir)
    assert stored["marca_uno"].status == "error" and stored["marca_fb"].status == "error"


def test_a_full_disk_does_not_break_the_reading(panel, monkeypatch):
    svc, _, _ = panel
    monkeypatch.setattr(
        collect, "_collect_account", lambda s, sf, a, now, http: Result(a.key, a.network, "ok")
    )

    def boom(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(collect, "save_results", boom)
    assert len(collect.collect_all(svc.settings, svc.session_factory, NOW)) == 3


@pytest.mark.parametrize("raw", ["", "{bad", "[]", '{"a": 3}', '{"a": {"at": "x", "status": 1}}'])
def test_a_damaged_file_is_ignored(tmp_path, raw):
    path = tmp_path / "metrics_status.json"
    path.write_text(raw, encoding="utf-8")
    assert load_results(tmp_path) == {}
    save_results(tmp_path, [Result("a", "facebook", "ok")], NOW)
    assert load_results(tmp_path)["a"].status == "ok"


# --- renewing Meta before it stops answering -----------------------------------------------


def test_renewal_dates():
    page = AccountToken("facebook", "1", "x", "t", refreshed_at=CONNECTED)
    assert renew_by(page) == CONNECTED + RENEW_AFTER == datetime(2027, 3, 24, 15, 0, tzinfo=UTC)
    own = AccountToken(
        "instagram", "1", "x", "t", expires_at=NOW + timedelta(days=50), refreshed_at=NOW
    )
    assert renew_by(own) == own.expires_at  # refreshed by itself every week
    assert renew_by(AccountToken("facebook", "1", "x", "t")) is None
    assert WARN_BEFORE == timedelta(days=14)


def test_publishing_token_remembers_when_it_was_connected(tmp_path):
    save_meta_token(tmp_path, MetaToken("1", "BSCode", "t", None, None, None, connected_at=NOW))
    token = load_meta_token(tmp_path)
    assert token.connected_at == NOW and renew_by(token) == NOW + RENEW_AFTER
    # Tokens saved before this field: Meta gives 60 days to the login that created them.
    old = MetaToken("1", "BSCode", "t", None, None, NOW + timedelta(days=60))
    save_meta_token(tmp_path, old)
    assert renew_by(load_meta_token(tmp_path)) == NOW + RENEW_AFTER
    mark_meta_revoked(tmp_path, NOW)
    assert renew_by(load_meta_token(tmp_path)) == NOW + RENEW_AFTER  # the field survives


def test_estado_always_shows_the_date(panel):
    svc, client, _ = panel
    _page_token(svc)
    row = _row(client.get("/status").text, "marca_uno")
    assert "Renovar antes del 2027-03-24" in row and "Conectado" in row


def test_hoy_and_estado_warn_two_weeks_before(panel):
    svc, client, clock = panel
    _page_token(svc)
    _page_token(svc, "marca_fb", "facebook")
    save_meta_token(
        svc.settings.secrets_dir,
        MetaToken("1", "BSCode", "t", None, None, None, connected_at=CONNECTED),
    )
    clock["now"] = datetime(2027, 3, 10, 14, 0, tzinfo=UTC)
    assert 'id="meta-renewal"' not in client.get("/").text
    clock["now"] = datetime(2027, 3, 10, 16, 0, tzinfo=UTC)
    html = client.get("/").text
    notice = re.search(r'<section id="meta-renewal".*?</section>', html, re.DOTALL).group(0)
    assert notice.count("2027-03-24") == 1  # one notice, not one per account
    assert 'href="/status' in notice
    row = _row(client.get("/status").text, "marca_uno")
    assert "chip-warn" in row and "Renovar antes del 2027-03-24" in row
    clock["now"] = datetime(2027, 3, 25, tzinfo=UTC)
    notice = client.get("/").text.split('id="meta-renewal"', 1)[1].split("</section>", 1)[0]
    assert "venció" in notice


def test_a_disconnected_account_does_not_ask_for_renewal(panel):
    svc, client, clock = panel
    _page_token(svc)
    data = json.loads((svc.settings.secrets_dir / "metrics_marca_uno.json").read_text("utf-8"))
    data["revoked_at"] = NOW.isoformat()
    (svc.settings.secrets_dir / "metrics_marca_uno.json").write_text(json.dumps(data), "utf-8")
    clock["now"] = datetime(2027, 3, 20, tzinfo=UTC)
    assert 'id="meta-renewal"' not in client.get("/").text
