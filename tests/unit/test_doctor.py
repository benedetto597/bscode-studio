from __future__ import annotations

import logging
import shutil
import sys

import pytest
from typer.testing import CliRunner

from bscode_studio import cli, doctor
from bscode_studio.config import Settings

runner = CliRunner()


@pytest.fixture(autouse=True)
def _restore_root_handlers():
    root = logging.getLogger()
    before = list(root.handlers)
    yield
    for h in list(root.handlers):
        if h not in before:
            root.removeHandler(h)
            h.close()


def _ok_run(argv):
    class P:
        returncode = 0
        stdout = "ok"
        stderr = ""

    return P()


def _no_ffmpeg(monkeypatch):
    real = shutil.which
    monkeypatch.setattr(shutil, "which", lambda n, *a, **k: None if n == "ffmpeg" else real(n))


def test_missing_ffmpeg_fails(monkeypatch):
    monkeypatch.setattr(doctor, "_run", _ok_run)
    _no_ffmpeg(monkeypatch)
    checks = {c.name: c for c in doctor.run_checks(Settings(_env_file=None))}
    assert not checks["ffmpeg"].ok and checks["ffmpeg"].required


def test_radar_and_token_are_warnings(monkeypatch):
    monkeypatch.setattr(doctor, "_run", _ok_run)
    checks = {c.name: c for c in doctor.run_checks(Settings(_env_file=None))}
    assert not checks["radar DB"].ok and not checks["radar DB"].required
    assert not checks["YouTube token"].ok and not checks["YouTube token"].required


def test_doctor_command_exit_and_output(monkeypatch):
    monkeypatch.setenv("AUTHOR_ORDER", '["fake"]')
    monkeypatch.setattr(doctor, "_run", _ok_run)
    _no_ffmpeg(monkeypatch)
    res = runner.invoke(cli.app, ["doctor"])
    assert res.exit_code == 1
    assert "✖ ffmpeg" in res.output
    assert "radar DB" in res.output and "(warning)" in res.output


def test_ffmpeg_found_via_winget_links_fallback(monkeypatch, tmp_path):
    link = tmp_path / "Microsoft" / "WinGet" / "Links"
    link.mkdir(parents=True)
    for name in ("ffmpeg", "ffprobe"):
        exe = link / (f"{name}.exe" if sys.platform == "win32" else name)
        exe.write_text("x")
        exe.chmod(0o755)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(doctor, "_run", _ok_run)
    real = shutil.which

    def which(n, *a, **k):
        if n in ("ffmpeg", "ffprobe") and "path" not in k:
            return None
        return real(n, *a, **k)

    monkeypatch.setattr(shutil, "which", which)
    checks = {c.name: c for c in doctor.run_checks(Settings(_env_file=None))}
    assert checks["ffmpeg"].ok and checks["ffprobe"].ok


def test_gitleaks_and_secrets_dir_checks(monkeypatch, tmp_path):
    monkeypatch.setattr(doctor, "_run", _ok_run)
    s = Settings(
        _env_file=None,
        gitleaks_path=tmp_path / "missing-gitleaks.exe",
        secrets_dir=tmp_path / "secrets",
        data_dir=tmp_path / "data",
    )
    checks = {c.name: c for c in doctor.run_checks(s)}
    assert not checks["gitleaks"].ok and not checks["gitleaks"].required
    assert checks["secrets dir"].ok
    s2 = Settings(_env_file=None, data_dir=tmp_path / "data")
    s2.gitleaks_path = None
    assert "gitleaks" not in {c.name for c in doctor.run_checks(s2)}


def test_playwright_chromium_check(tmp_path, monkeypatch):
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    s = Settings(_env_file=None, BSCODE_DATA_DIR=str(tmp_path))
    missing = next(c for c in doctor.run_checks(s) if c.name == "playwright chromium")
    assert not missing.ok and missing.required  # no renders without Chromium
    (tmp_path / "ms-playwright" / "chromium-1234").mkdir(parents=True)
    found = next(c for c in doctor.run_checks(s) if c.name == "playwright chromium")
    assert found.ok


def _meta_check(settings):
    return {c.name: c for c in doctor.run_checks(settings)}["Meta"]


def test_meta_check_not_connected(monkeypatch, tmp_path):
    monkeypatch.setattr(doctor, "_run", _ok_run)
    c = _meta_check(Settings(_env_file=None, secrets_dir=tmp_path / "s"))
    assert not c.ok and not c.required and "no conectado" in c.detail


def test_meta_check_required_when_flag_on(monkeypatch, tmp_path):
    monkeypatch.setattr(doctor, "_run", _ok_run)
    s = Settings(_env_file=None, secrets_dir=tmp_path / "s", enable_facebook=True)
    c = _meta_check(s)
    assert not c.ok and c.required


def test_meta_check_connected_shows_page_and_ig_without_token(monkeypatch, tmp_path):
    from bscode_studio.publish.meta_auth import TOKEN_FILE
    from bscode_studio.publish.token_store import save_json_atomic

    monkeypatch.setattr(doctor, "_run", _ok_run)
    sec = tmp_path / "s"
    sec.mkdir()
    save_json_atomic(
        sec / TOKEN_FILE,
        {
            "page_id": "1",
            "page_name": "BSCode",
            "page_token": "SECRET-TOKEN",
            "ig_user_id": "2",
            "ig_username": "bscode.dev",
        },
    )
    c = _meta_check(Settings(_env_file=None, secrets_dir=sec, enable_instagram=True))
    assert c.ok and c.required
    assert c.detail == "BSCode · @bscode.dev" and "SECRET" not in c.detail


def _meta_file(sec, **extra):
    from bscode_studio.publish.meta_auth import TOKEN_FILE
    from bscode_studio.publish.token_store import save_json_atomic

    sec.mkdir(exist_ok=True)
    save_json_atomic(
        sec / TOKEN_FILE,
        {"page_id": "1", "page_name": "BSCode", "page_token": "T", "ig_user_id": "2", **extra},
    )


def test_meta_check_revoked_shows_reconnect(monkeypatch, tmp_path):
    monkeypatch.setattr(doctor, "_run", _ok_run)
    sec = tmp_path / "s"
    _meta_file(sec, revoked_at="2026-11-30T12:00:00+00:00")
    c = _meta_check(Settings(_env_file=None, secrets_dir=sec, enable_instagram=True))
    assert not c.ok and c.required and "desconectado — reconecta" in c.detail


def test_meta_check_instagram_not_linked_fails(monkeypatch, tmp_path):
    monkeypatch.setattr(doctor, "_run", _ok_run)
    sec = tmp_path / "s"
    _meta_file(sec, ig_user_id=None)
    c = _meta_check(Settings(_env_file=None, secrets_dir=sec, enable_instagram=True))
    assert not c.ok and c.required
    assert "Instagram Business no vinculado a la Página" in c.detail
    ok = _meta_check(Settings(_env_file=None, secrets_dir=sec, enable_facebook=True))
    assert ok.ok


def _tiktok_check(settings):
    return {c.name: c for c in doctor.run_checks(settings)}["TikTok"]


def _tiktok_file(sec, **extra):
    from bscode_studio.publish.tiktok_auth import TOKEN_FILE
    from bscode_studio.publish.token_store import save_json_atomic

    sec.mkdir(exist_ok=True)
    save_json_atomic(
        sec / TOKEN_FILE,
        {
            "access_token": "SECRET-TT-ACCESS",
            "refresh_token": "SECRET-TT-REFRESH",
            "open_id": "open-id-1234567890",
            "scope": "user.info.basic,video.upload",
            "expires_at": "2027-01-01T00:00:00+00:00",
            "refresh_expires_at": "2028-01-01T00:00:00+00:00",
            **extra,
        },
    )


def test_tiktok_check_not_connected_and_required_when_flag_on(monkeypatch, tmp_path):
    monkeypatch.setattr(doctor, "_run", _ok_run)
    off = _tiktok_check(Settings(_env_file=None, secrets_dir=tmp_path / "s"))
    assert not off.ok and not off.required and "no conectado" in off.detail
    on = _tiktok_check(Settings(_env_file=None, secrets_dir=tmp_path / "s", enable_tiktok=True))
    assert not on.ok and on.required


def test_tiktok_check_connected_hides_tokens_and_revoked_prompts_reconnect(monkeypatch, tmp_path):
    monkeypatch.setattr(doctor, "_run", _ok_run)
    sec = tmp_path / "s"
    _tiktok_file(sec)
    ok = _tiktok_check(Settings(_env_file=None, secrets_dir=sec, enable_tiktok=True))
    assert ok.ok and ok.required
    assert "SECRET" not in ok.detail

    _tiktok_file(sec, revoked_at="2026-12-01T12:00:00+00:00")
    rev = _tiktok_check(Settings(_env_file=None, secrets_dir=sec, enable_tiktok=True))
    assert not rev.ok and rev.required and "desconectado — reconecta" in rev.detail


# --- backup -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "ok", "text"),
    [
        (None, False, "ninguna copia"),
        ({"status": "ok", "secrets": True, "age": 1}, True, "2026-12-23"),
        ({"status": "ok", "secrets": False, "age": 1}, False, "frase"),
        ({"status": "ok", "secrets": True, "age": 4}, False, "2026-12-20"),
        (
            {"status": "error", "secrets": False, "age": 1, "detail": "sin disco"},
            False,
            "sin disco",
        ),
        ({"status": "error", "secrets": False, "age": None, "detail": "x"}, False, "ninguna"),
        ({"status": "ok"}, False, "no se puede leer"),
    ],
)
def test_backup_check_warns_and_never_blocks(tmp_path, status, ok, text):
    import json
    from datetime import UTC, datetime, timedelta

    now = datetime(2026, 12, 24, 18, 0, tzinfo=UTC)
    settings = Settings(_env_file=None, data_dir=tmp_path)
    if status is not None:
        status = dict(status)
        if "age" in status:
            age = status.pop("age")
            status["last_ok_at"] = (now - timedelta(days=age)).isoformat() if age else None
        (tmp_path / "backup_status.json").write_text(json.dumps(status), encoding="utf-8")
    check = doctor._backup_check(settings, now)
    assert check.ok is ok and check.required is False and text in check.detail
