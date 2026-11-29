from __future__ import annotations

import json
import sqlite3
import time

import pytest

from bscode_studio.db.session import make_engine, migrate, session_factory
from bscode_studio.ideas.local import add_local_idea, fetch_local_new, set_local_status
from bscode_studio.ideas.radar import RadarRepo

DDL = """
CREATE TABLE IF NOT EXISTS ideas (
    id TEXT PRIMARY KEY,
    created_at TEXT,
    platform TEXT,
    content_line TEXT,
    language TEXT,
    title_hint TEXT,
    keywords TEXT,
    evidence TEXT,
    score REAL,
    status TEXT
)
"""


def _insert(conn, id, line="educacion", status="new", platform="github", language="en", score=70.0):
    conn.execute(
        "INSERT INTO ideas VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            id,
            "2026-11-24T00:00:00Z",
            platform,
            line,
            language,
            f"title {id}",
            json.dumps(["sql", "joins"]),
            json.dumps([{"type": "url", "platform": "youtube", "url": "https://x"}]),
            score,
            status,
        ),
    )


@pytest.fixture
def radar_db(tmp_path):
    path = tmp_path / "bscode.db"
    conn = sqlite3.connect(path)
    conn.execute(DDL)
    _insert(conn, "a")
    _insert(conn, "b", line="lyrics")
    _insert(conn, "c", status="used")
    _insert(conn, "d", platform="multi", language="es")
    conn.commit()
    conn.close()
    return path


def test_fetch_new_parses_json_and_filters(radar_db):
    got = RadarRepo(radar_db).fetch_new(["educacion"])
    assert sorted(i.id for i in got) == ["a", "d"]
    a = next(i for i in got if i.id == "a")
    assert a.keywords == ["sql", "joins"]
    assert a.evidence == [{"type": "url", "platform": "youtube", "url": "https://x"}]
    assert a.platform == "github"
    assert a.source == "radar"
    assert a.score == 70.0
    assert next(i for i in got if i.id == "d").platform == "multi"


def test_fetch_new_empty_lines_returns_empty(radar_db):
    assert RadarRepo(radar_db).fetch_new([]) == []


def test_set_status_updates_exactly_one_row(radar_db):
    repo = RadarRepo(radar_db)
    repo.set_status("a", "selected")
    conn = sqlite3.connect(radar_db)
    rows = dict(conn.execute("SELECT id, status FROM ideas").fetchall())
    conn.close()
    assert rows == {"a": "selected", "b": "new", "c": "used", "d": "new"}


def test_missing_file_degrades(tmp_path, caplog):
    repo = RadarRepo(tmp_path / "nope.db")
    assert repo.available() is False
    assert repo.fetch_new(["educacion"]) == []
    repo.set_status("a", "selected")  # no-op, no raise
    assert not (tmp_path / "nope.db").exists()  # never creates the file


def test_missing_table_degrades_without_ddl(tmp_path):
    path = tmp_path / "bscode.db"
    sqlite3.connect(path).close()
    repo = RadarRepo(path)
    assert repo.fetch_new(["educacion"]) == []
    repo.set_status("a", "selected")
    conn = sqlite3.connect(path)
    tables = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    conn.close()
    assert tables == []


def test_locked_db_returns_empty_within_timeout(radar_db):
    holder = sqlite3.connect(radar_db, isolation_level=None)
    holder.execute("BEGIN EXCLUSIVE")
    try:
        repo = RadarRepo(radar_db)
        start = time.monotonic()
        assert repo.fetch_new(["educacion"]) == []
        assert time.monotonic() - start < 6.5
    finally:
        holder.execute("ROLLBACK")
        holder.close()


@pytest.fixture
def session(tmp_path):
    eng = make_engine(tmp_path / "studio.db")
    migrate(eng)
    with session_factory(eng)() as s:
        yield s
    eng.dispose()


def test_local_ideas_roundtrip(session):
    created = add_local_idea(session, "Window functions", ["sql", "window"])
    assert created.source == "manual"
    assert created.platform == "youtube"
    assert created.status == "new"
    assert created.keywords == ["sql", "window"]
    add_local_idea(session, "Other line", ["x"], content_line="lyrics")
    got = fetch_local_new(session, ["educacion"])
    assert [i.id for i in got] == [created.id]
    assert got[0].keywords == ["sql", "window"]
    set_local_status(session, created.id, "selected")
    assert fetch_local_new(session, ["educacion"]) == []
