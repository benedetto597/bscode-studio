"""Daily backup of the data folder: consistent databases, encrypted secrets, tested restore."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from bscode_studio import backup
from bscode_studio.backup import retention, snapshot, vault
from bscode_studio.backup.__main__ import main

NOW = datetime(2026, 12, 24, 9, 30, tzinfo=UTC)
PHRASE = "correcto caballo batería grapa"
FAST = {"n": 2**4}  # scrypt cost: the real one takes a second per call


def _db(path: Path, rows: int, *, keep_open: bool = False):
    con = sqlite3.connect(path)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA wal_autocheckpoint=0")
    con.execute("CREATE TABLE IF NOT EXISTS t (x INTEGER)")
    con.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(rows)])
    con.commit()
    if keep_open:
        return con
    con.close()
    return None


def _count(path: Path) -> int:
    con = sqlite3.connect(path)
    try:
        return con.execute("SELECT count(*) FROM t").fetchone()[0]
    finally:
        con.close()


@pytest.fixture
def data(tmp_path):
    root = tmp_path / "data"
    for rel, text in {
        "media/d1/final.mp4": "video",
        "media/d1/voice.wav": "voice",
        "radar/bronze/day.json": "{}",
        "paused_platforms.json": "[]",
        "ms-playwright/chrome.exe": "big",
        "backups/old.db": "old",
        "tmp/x": "x",
        "logs/studio.log": "log",
        "secrets/meta_token.json": "TOP-SECRET-TOKEN",
        "secrets/sub/client.json": "CLIENT-SECRET",
    }.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    (tmp_path / "disk").mkdir()
    return root


@pytest.fixture
def env_file(tmp_path):
    p = tmp_path / "repo.env"
    p.write_text("META_APP_SECRET=ENV-SECRET\n", encoding="utf-8")
    return p


def _run(data, dest, now=NOW, env_file=None):
    return backup.run(data, data / "secrets", dest, now, env_file=env_file)


def _dest(data) -> Path:
    return data.parent / "disk" / "BSCode"


def _status(data) -> dict:
    return json.loads((data / backup.STATUS_FILE).read_text(encoding="utf-8"))


# --- databases and files ------------------------------------------------------------------


def test_a_row_still_in_the_wal_is_in_the_copy(data):
    con = _db(data / "studio.db", 7, keep_open=True)
    assert (data / "studio.db-wal").stat().st_size > 0
    result = _run(data, _dest(data))
    con.close()
    copy = result.snapshot / "data" / "studio.db"
    assert _count(copy) == 7
    names = {p.name for p in copy.parent.iterdir()}
    assert not {n for n in names if n.endswith(("-wal", "-shm"))}


def test_the_original_database_is_not_touched(data):
    con = _db(data / "studio.db", 3, keep_open=True)
    before = {p.name: p.stat().st_size for p in data.glob("studio.db*")}
    _run(data, _dest(data))
    assert {p.name: p.stat().st_size for p in data.glob("studio.db*")} == before
    con.close()


def test_a_database_nobody_has_open_is_copied(data):
    _db(data / "bscode.db", 4)
    assert not (data / "bscode.db-wal").exists()
    assert _count(_run(data, _dest(data)).snapshot / "data" / "bscode.db") == 4


def test_a_damaged_database_is_an_error_and_keeps_the_previous_copies(data):
    _db(data / "studio.db", 300)
    first = _run(data, _dest(data)).snapshot
    raw = bytearray((data / "studio.db").read_bytes())
    raw[4096:8192] = b"\xff" * 4096
    (data / "studio.db").write_bytes(raw)
    with pytest.raises(backup.BackupError):
        _run(data, _dest(data), NOW + timedelta(days=1))
    assert first.is_dir() and len(snapshot.snapshots(_dest(data))) == 1
    assert _status(data)["status"] == "error"
    assert _status(data)["last_ok_at"] == NOW.isoformat()


def test_everything_is_copied_except_what_can_be_rebuilt(data):
    snap = _run(data, _dest(data)).snapshot
    copied = {
        p.relative_to(snap / "data").as_posix() for p in (snap / "data").rglob("*") if p.is_file()
    }
    assert "media/d1/final.mp4" in copied and "radar/bronze/day.json" in copied
    assert "paused_platforms.json" in copied
    tops = {c.split("/")[0] for c in copied}
    assert not tops & {"ms-playwright", "backups", "tmp", "logs", "secrets"}


def test_unchanged_files_take_no_extra_space(data):
    first = _run(data, _dest(data)).snapshot
    (data / "media/d1/voice.wav").write_text("new take", encoding="utf-8")
    second = _run(data, _dest(data), NOW + timedelta(days=1)).snapshot
    same = "data/media/d1/final.mp4"
    assert os.path.samefile(first / same, second / same)
    assert (first / "data/media/d1/voice.wav").read_text("utf-8") == "voice"
    assert (second / "data/media/d1/voice.wav").read_text("utf-8") == "new take"


def test_a_copy_damaged_on_the_disk_is_not_reused(data):
    first = _run(data, _dest(data)).snapshot
    (first / "data/media/d1/final.mp4").write_text("rotten", encoding="utf-8")
    second = _run(data, _dest(data), NOW + timedelta(days=1)).snapshot
    assert (second / "data/media/d1/final.mp4").read_text("utf-8") == "video"


def test_a_file_that_cannot_be_read_makes_the_copy_partial(data, monkeypatch):
    real = snapshot.copy_file

    def locked(src, dst):
        if src.name == "voice.wav":
            raise PermissionError("in use")
        return real(src, dst)

    monkeypatch.setattr(snapshot, "copy_file", locked)
    result = _run(data, _dest(data))
    assert result.status == "partial" and result.skipped == ["media/d1/voice.wav"]
    assert _status(data)["status"] == "partial"


def test_a_file_deleted_meanwhile_is_not_a_problem(data, monkeypatch):
    real = snapshot.copy_file

    def gone(src, dst):
        if src.name == "voice.wav":
            raise FileNotFoundError(src)
        return real(src, dst)

    monkeypatch.setattr(snapshot, "copy_file", gone)
    assert _run(data, _dest(data)).status == "ok"


# --- destination --------------------------------------------------------------------------


def test_an_unplugged_disk_is_a_clear_error(data):
    dest = data.parent / "not-plugged" / "Respaldo" / "BSCode"
    with pytest.raises(backup.BackupError, match="disco"):
        _run(data, dest)
    assert not dest.exists()
    assert _status(data)["status"] == "error" and _status(data)["last_ok_at"] is None


def test_the_backup_cannot_live_inside_the_data(data):
    with pytest.raises(backup.BackupError):
        _run(data, data / "backups" / "auto")


def test_an_interrupted_copy_is_never_taken_as_good(data, monkeypatch):
    def cut(*_a, **_k):
        raise KeyboardInterrupt

    with monkeypatch.context() as m:
        m.setattr(snapshot, "write_manifest", cut)
        with pytest.raises(KeyboardInterrupt):
            _run(data, _dest(data))
    assert snapshot.snapshots(_dest(data)) == []
    assert _run(data, _dest(data), NOW + timedelta(days=2)).status == "ok"
    assert len(list((_dest(data) / "snapshots").iterdir())) == 1  # the leftover was removed


# --- rotation -----------------------------------------------------------------------------


def test_rotation_keeps_days_weeks_and_months():
    stamps = [NOW - timedelta(days=i) for i in range(400)]
    kept = retention.keep(stamps)
    assert set(stamps[:7]) <= kept
    assert 7 < len(kept) <= 7 + 4 + 6
    assert min(kept) > NOW - timedelta(days=190)
    months = {(d.year, d.month) for d in kept}
    assert len(months) >= 6


def test_rotation_never_removes_the_newest_or_empties_the_disk():
    old = [NOW - timedelta(days=900), NOW - timedelta(days=901)]
    assert old[0] in retention.keep(old)
    assert retention.keep([]) == set()


def test_only_our_own_old_snapshots_are_deleted(data):
    dest = _dest(data)
    for i in range(30, 0, -1):
        _run(data, dest, NOW - timedelta(days=i))
    keep_me = dest / "snapshots" / "mis-notas"
    keep_me.mkdir()
    no_manifest = dest / "snapshots" / "20200101-000000"
    no_manifest.mkdir()
    _run(data, dest)
    assert keep_me.is_dir() and no_manifest.is_dir()
    assert 7 <= len(snapshot.snapshots(dest)) <= 17


# --- secrets ------------------------------------------------------------------------------


def _all_bytes(root: Path) -> bytes:
    return b"".join(p.read_bytes() for p in root.rglob("*") if p.is_file())


def test_without_a_key_secrets_are_left_out_and_it_says_so(data, env_file):
    result = _run(data, _dest(data), env_file=env_file)
    assert result.status == "ok" and result.secrets is False
    assert _status(data)["secrets"] is False
    assert b"TOP-SECRET-TOKEN" not in _all_bytes(_dest(data))
    assert b"ENV-SECRET" not in _all_bytes(_dest(data))


def test_secrets_travel_encrypted_and_only_the_phrase_opens_them(data, env_file, tmp_path):
    vault.create_key(data / vault.KEY_FILE, PHRASE, **FAST)
    result = _run(data, _dest(data), env_file=env_file)
    assert result.secrets is True and _status(data)["secrets"] is True
    blob = _all_bytes(_dest(data))
    for secret in (b"TOP-SECRET-TOKEN", b"CLIENT-SECRET", b"ENV-SECRET", PHRASE.encode()):
        assert secret not in blob
    out = tmp_path / "restored"
    backup.restore(result.snapshot, out, phrase=PHRASE)
    assert (out / "secrets/meta_token.json").read_text("utf-8") == "TOP-SECRET-TOKEN"
    assert (out / "secrets/sub/client.json").read_text("utf-8") == "CLIENT-SECRET"
    assert (out / "secrets/studio.env").read_text("utf-8") == "META_APP_SECRET=ENV-SECRET\n"


def test_a_wrong_phrase_or_a_changed_file_restores_no_secret(data, tmp_path):
    vault.create_key(data / vault.KEY_FILE, PHRASE, **FAST)
    snap = _run(data, _dest(data)).snapshot
    with pytest.raises(backup.BackupError, match="frase"):
        backup.restore(snap, tmp_path / "a", phrase="otra frase cualquiera")
    assert not (tmp_path / "a" / "secrets").exists()
    enc = snap / snapshot.SECRETS_FILE
    raw = bytearray(enc.read_bytes())
    raw[-1] ^= 1
    with pytest.raises(vault.VaultError):
        vault.decrypt(bytes(raw), data / vault.KEY_FILE, PHRASE)


def test_two_copies_of_the_same_secret_look_different(data):
    vault.create_key(data / vault.KEY_FILE, PHRASE, **FAST)
    assert vault.encrypt(b"x", data / vault.KEY_FILE) != vault.encrypt(b"x", data / vault.KEY_FILE)


def test_the_key_is_never_replaced_by_accident(data):
    vault.create_key(data / vault.KEY_FILE, PHRASE, **FAST)
    before = (data / vault.KEY_FILE).read_bytes()
    with pytest.raises(vault.VaultError):
        vault.create_key(data / vault.KEY_FILE, "otra frase distinta", **FAST)
    assert (data / vault.KEY_FILE).read_bytes() == before
    with pytest.raises(vault.VaultError):
        vault.create_key(data / "other.json", "corta", **FAST)


# --- restore ------------------------------------------------------------------------------


def test_restore_gives_back_the_same_files(data, tmp_path):
    _db(data / "studio.db", 11)
    _run(data, _dest(data))
    out = tmp_path / "restored"
    backup.restore(snapshot.latest(_dest(data)), out)
    assert _count(out / "studio.db") == 11
    assert (out / "media/d1/voice.wav").read_text("utf-8") == "voice"
    assert not (out / "secrets").exists()


def test_restore_refuses_a_folder_with_files_and_a_damaged_copy(data, tmp_path):
    snap = _run(data, _dest(data)).snapshot
    with pytest.raises(backup.BackupError):
        backup.restore(snap, data)
    (snap / "data/media/d1/final.mp4").write_text("rotten", encoding="utf-8")
    with pytest.raises(backup.BackupError, match="final.mp4"):
        backup.restore(snap, tmp_path / "out")


# --- command ------------------------------------------------------------------------------


def test_command_exit_codes_and_log(data, monkeypatch, capsys):
    monkeypatch.setenv("BSCODE_DATA_DIR", str(data))
    monkeypatch.delenv("BSCODE_SECRETS_DIR", raising=False)
    monkeypatch.chdir(data.parent)
    assert main(["run", "--to", str(_dest(data))]) == 0
    assert main(["run", "--to", str(data.parent / "nope" / "x" / "y")]) == 1
    log = (data / "logs" / "backup.log").read_text(encoding="utf-8")
    assert "ok" in log and "error" in log.lower() and "SECRET" not in log
    out = data.parent / "restored"
    assert main(["restore", "--from", str(_dest(data)), "--to", str(out), "--no-secrets"]) == 0
    assert (out / "media/d1/final.mp4").is_file()
    assert "SECRET" not in capsys.readouterr().out


def test_the_command_does_not_load_the_whole_studio():
    import subprocess
    import sys

    code = (
        "import sys, bscode_studio.backup.__main__;"
        "heavy = ('faster_whisper', 'fastapi', 'playwright', 'sqlalchemy');"
        "print([m for m in heavy if m in sys.modules])"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"
