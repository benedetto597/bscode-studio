"""PIN of the panel: without it a device can look, but not approve, publish or change anything."""

from __future__ import annotations

import json
import re

import pytest
from conftest import NOW
from fastapi.testclient import TestClient
from sqlalchemy import select
from typer.testing import CliRunner

from bscode_studio import cli
from bscode_studio.db.models import Publication
from bscode_studio.jobs.queue import JobQueue
from bscode_studio.pipeline.batch import run_batch
from bscode_studio.web import app as web_app
from bscode_studio.web import pin as pin_mod

BASE = "http://127.0.0.1"
ORIGIN = {"Origin": BASE}
PIN = "493817"


class Clock:
    def __init__(self) -> None:
        self.now = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def env(make_svc):
    svc = make_svc({"a": ["sql"]})
    (draft_id,) = run_batch(svc, NOW)
    app = web_app.create_app(
        svc, JobQueue(svc.session_factory), io_queue=JobQueue(svc.session_factory)
    )
    clock = Clock()
    app.state.pin_gate.clock = clock

    def device(base: str = BASE, **headers) -> TestClient:
        return TestClient(
            app, base_url=base, headers={"Origin": base, **headers}, follow_redirects=False
        )

    return svc, draft_id, device, clock


def _pubs(svc):
    with svc.session_factory() as s:
        return list(s.scalars(select(Publication)))


def _unlock(client, pin: str = PIN, **data):
    return client.post("/unlock", data={"pin": pin, **data})


def test_without_a_pin_the_panel_works_as_before_and_estado_says_so(env):
    _, _, device, _ = env
    client = device()
    assert client.post("/ideas", data={"title": "Big O", "keywords": "big-o"}).status_code < 400
    html = client.get("/status").text
    assert 'id="panel-access"' in html
    assert "bscode-studio pin set" in html


def test_a_locked_device_can_look_but_changes_nothing(env):
    svc, draft_id, device, _ = env
    pin_mod.set_pin(svc.settings.secrets_dir, PIN)  # no restart needed
    client = device()
    for path in ("/", "/create", "/publications", "/status", f"/drafts/{draft_id}"):
        r = client.get(path)
        assert r.status_code == 200, path
        assert 'id="panel-locked"' in r.text, path
        assert 'href="/unlock?next=' in r.text, path
    before = len(_pubs(svc))
    for path, data in (
        (f"/drafts/{draft_id}/publish", {"red_youtube": "1", "hora_youtube": "2026-12-30T18:00"}),
        (f"/drafts/{draft_id}/reject", {}),
        (f"/drafts/{draft_id}/delete", {"confirm": "eliminar"}),
        ("/networks/tiktok", {"paused": "1"}),
        ("/ideas", {"title": "x", "keywords": "x"}),
    ):
        r = client.post(path, data=data, headers={"HX-Request": "true"})
        assert r.status_code == 401, path
        assert r.headers["hx-retarget"] == "#toast"
        assert "PIN" in r.text and 'href="/unlock"' in r.text
    assert len(_pubs(svc)) == before
    assert client.get(f"/drafts/{draft_id}").status_code == 200  # still there


def test_connecting_an_account_also_needs_the_pin(env):
    svc, _, device, _ = env
    pin_mod.set_pin(svc.settings.secrets_dir, PIN)
    client = device()
    for path in ("/auth/meta/start", "/auth/tiktok/start", "/auth/metrics/bscode/start"):
        r = client.get(path)
        assert r.status_code == 303, path
        assert r.headers["location"].startswith("/unlock"), path


def test_a_plain_form_goes_to_the_pin_page(env):
    svc, _, device, _ = env
    pin_mod.set_pin(svc.settings.secrets_dir, PIN)
    r = device().post("/ideas", data={"title": "x"}, headers={"Referer": f"{BASE}/create/idea"})
    assert r.status_code == 303
    assert r.headers["location"] == "/unlock?next=/create/idea"


def test_the_right_pin_unlocks_only_that_device(env):
    svc, _, device, _ = env
    pin_mod.set_pin(svc.settings.secrets_dir, PIN)
    phone, other = device(), device()
    page = phone.get("/unlock?next=/publications")
    assert page.status_code == 200 and 'type="password"' in page.text
    r = _unlock(phone, next="/publications")
    assert r.status_code == 303 and r.headers["location"] == "/publications"
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "secure" not in cookie
    assert PIN not in r.headers["set-cookie"]
    assert 'id="panel-locked"' not in phone.get("/").text
    assert phone.post("/ideas", data={"title": "Big O", "keywords": "o"}).status_code < 400
    assert other.post("/ideas", data={"title": "x"}).status_code in (303, 401)


def test_the_cookie_is_secure_behind_tailscale(env):
    svc, _, device, _ = env
    pin_mod.set_pin(svc.settings.secrets_dir, PIN)
    r = _unlock(device(**{"X-Forwarded-Proto": "https"}))
    assert "secure" in r.headers["set-cookie"].lower()


@pytest.mark.parametrize(
    "target", ["https://evil.example", "//evil.example", "/\\evil.example", "javascript:x", ""]
)
def test_next_never_leaves_the_panel(env, target):
    svc, _, device, _ = env
    pin_mod.set_pin(svc.settings.secrets_dir, PIN)
    assert _unlock(device(), next=target).headers["location"] == "/"
    assert "evil.example" not in device().get("/unlock", params={"next": target}).text


def test_wrong_pins_lock_the_door_for_longer_each_time(env):
    svc, _, device, clock = env
    pin_mod.set_pin(svc.settings.secrets_dir, PIN)
    client = device()
    for _ in range(5):
        r = _unlock(client, "000000")
        assert r.status_code == 401 and "set-cookie" not in r.headers
    r = _unlock(client)  # right PIN, but too many attempts
    assert r.status_code == 429 and "set-cookie" not in r.headers
    assert _unlock(device()).status_code == 429  # the count is not per device
    clock.now += 61
    assert _unlock(client, "000000").status_code == 401
    clock.now += 61
    assert _unlock(client).status_code == 429  # the sixth failure waits twice as long
    clock.now += 60
    assert _unlock(client).status_code == 303
    assert _unlock(device(), "000000").status_code == 401  # a success resets the count


def test_an_open_device_stays_open_while_the_door_is_blocked(env):
    svc, _, device, _ = env
    pin_mod.set_pin(svc.settings.secrets_dir, PIN)
    mine = device()
    assert _unlock(mine).status_code == 303
    for _ in range(6):
        _unlock(device(), "000000")
    assert mine.post("/ideas", data={"title": "Big O", "keywords": "o"}).status_code < 400


def test_the_cookie_expires_and_cannot_be_forged(env):
    svc, _, device, clock = env
    pin_mod.set_pin(svc.settings.secrets_dir, PIN)
    client = device()
    _unlock(client)
    value = client.cookies[pin_mod.COOKIE]
    exp, _, sig = value.partition(".")
    forged = device()
    forged.cookies.set(pin_mod.COOKIE, f"{int(exp) + 10**6}.{sig}")
    assert forged.post("/ideas", data={"title": "x"}).status_code in (303, 401)
    for junk in ("", ".", "x.y", f"{exp}.", f"{exp}.ñ".encode().decode("latin-1")):
        assert app_gate(client).valid(junk) is False
    clock.now += 91 * 24 * 3600
    assert app_gate(client).valid(value) is False


def app_gate(client):
    return client.app.state.pin_gate


def test_changing_the_pin_closes_every_device(env):
    svc, _, device, _ = env
    pin_mod.set_pin(svc.settings.secrets_dir, PIN)
    client = device()
    _unlock(client)
    pin_mod.set_pin(svc.settings.secrets_dir, "271828")
    assert client.post("/ideas", data={"title": "x"}).status_code in (303, 401)
    assert _unlock(client, PIN).status_code == 401
    assert _unlock(client, "271828").status_code == 303


def test_lock_button_closes_this_device(env):
    svc, _, device, _ = env
    pin_mod.set_pin(svc.settings.secrets_dir, PIN)
    client = device()
    _unlock(client)
    assert 'action="/lock"' in client.get("/status").text
    assert client.post("/lock").status_code == 303
    assert 'id="panel-locked"' in client.get("/").text


def test_a_broken_pin_file_keeps_the_panel_locked(env):
    svc, _, device, _ = env
    path = svc.settings.secrets_dir / pin_mod.PIN_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json", encoding="utf-8")
    client = device()
    assert client.post("/ideas", data={"title": "x"}).status_code in (303, 401)
    assert _unlock(client).status_code == 401
    assert client.get("/").status_code == 200


def test_the_pin_is_never_stored_or_logged(env, caplog):
    svc, _, device, _ = env
    pin_mod.set_pin(svc.settings.secrets_dir, PIN)
    raw = (svc.settings.secrets_dir / pin_mod.PIN_FILE).read_text(encoding="utf-8")
    assert PIN not in raw and set(json.loads(raw)) >= {"salt", "hash", "key"}
    _unlock(device(), "918273")
    _unlock(device())
    assert PIN not in caplog.text and "918273" not in caplog.text


def test_cross_site_requests_are_still_refused_first(env):
    svc, _, device, _ = env
    pin_mod.set_pin(svc.settings.secrets_dir, PIN)
    r = device().post("/unlock", data={"pin": PIN}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_pin_command_asks_twice_and_never_prints_it(monkeypatch, tmp_path):
    secrets = tmp_path / "secrets"
    runner = CliRunner()
    r = runner.invoke(cli.app, ["pin", "set"], input=f"{PIN}\n{PIN}\n")
    assert r.exit_code == 0 and PIN not in r.output
    assert (secrets / pin_mod.PIN_FILE).is_file()
    r = runner.invoke(cli.app, ["pin", "set"], input="123\n123\n")
    assert r.exit_code != 0  # at least 6 characters
    r = runner.invoke(cli.app, ["pin", "clear"], input="n\n")
    assert (secrets / pin_mod.PIN_FILE).is_file()
    r = runner.invoke(cli.app, ["pin", "clear"], input="y\n")
    assert r.exit_code == 0 and not (secrets / pin_mod.PIN_FILE).exists()


def test_every_answer_carries_the_content_policy(env):
    svc, draft_id, device, _ = env
    client = device()
    for path in ("/", f"/drafts/{draft_id}", "/status", "/unlock", "/static/app.js", "/nope"):
        csp = client.get(path).headers["content-security-policy"]
        rules = {p.split()[0]: p.split()[1:] for p in csp.split(";") if p.strip()}
        assert rules["default-src"] == ["'none'"], path
        assert rules["script-src"] == ["'self'"], path
        assert rules["style-src"] == ["'self'"], path
        assert rules["style-src-attr"] == ["'unsafe-inline'"], path
        assert rules["connect-src"] == ["'self'"] and rules["form-action"] == ["'self'"]
        assert rules["frame-ancestors"] == ["'none'"] and rules["base-uri"] == ["'none'"]
        assert "blob:" in rules["media-src"]
        assert "unsafe-eval" not in csp and "http" not in csp
    config = re.search(r"name=\"htmx-config\" content='([^']+)'", client.get("/").text)
    parsed = json.loads(config.group(1))
    assert parsed["allowEval"] is False and parsed["includeIndicatorStyles"] is False
