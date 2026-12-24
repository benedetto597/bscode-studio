"""The metrics tables are a contract with the dashboard, which reads studio.db with SQL."""

from __future__ import annotations

import sqlite3

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext

from bscode_studio.db.models import Base
from bscode_studio.db.session import MIGRATIONS_DIR, make_engine, migrate

METRICS = [
    "account_key",
    "network",
    "metric_date",
    "followers",
    "media_count",
    "reach",
    "views",
    "interactions",
    "fetched_at",
]
POSTS = [
    "account_key",
    "network",
    "external_id",
    "permalink",
    "caption_short",
    "media_type",
    "published_at",
    "reach",
    "views",
    "likes",
    "comments",
    "saves",
    "shares",
    "fetched_at",
]

PROGRESS = [
    "account_key",
    "metric_date",
    "uploads_90d",
    "shorts_views_90d",
    "watch_minutes_365d",
    "fetched_at",
]


def _columns(path, table: str) -> dict[str, tuple[int, int]]:
    """name -> (notnull, position in the primary key)"""
    with sqlite3.connect(path) as conn:
        return {r[1]: (r[3], r[5]) for r in conn.execute(f"PRAGMA table_info({table})")}


def _upgrade(engine, revision: str, down: bool = False) -> None:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        (command.downgrade if down else command.upgrade)(cfg, revision)


@pytest.fixture
def db(tmp_path):
    engine = make_engine(tmp_path / "studio.db")
    yield engine, tmp_path / "studio.db"
    engine.dispose()


def test_columns_are_exactly_the_contract(db):
    engine, path = db
    migrate(engine)
    metrics, posts = _columns(path, "social_metrics"), _columns(path, "social_posts")
    assert list(metrics) == METRICS
    assert list(posts) == POSTS
    progress = _columns(path, "youtube_progress")
    assert list(progress) == PROGRESS
    assert {c for c, (_, pk) in progress.items() if pk} == {"account_key", "metric_date"}
    assert {c for c, (_, pk) in metrics.items() if pk} == {"account_key", "network", "metric_date"}
    assert {c for c, (_, pk) in posts.items() if pk} == {"network", "external_id"}
    required = {c for c, (notnull, _) in metrics.items() if notnull}
    assert required == {"account_key", "network", "metric_date", "fetched_at"}
    required = {c for c, (notnull, _) in posts.items() if notnull}
    assert required == {"account_key", "network", "external_id", "fetched_at"}


def test_upgrade_from_the_previous_revision_keeps_data(db):
    engine, path = db
    _upgrade(engine, "0002")
    with sqlite3.connect(path) as conn:
        conn.execute(
            "INSERT INTO local_ideas (id, created_at, platform, content_line, status, source) "
            "VALUES ('i1', '2026-12-01 00:00:00', 'multi', 'educacion', 'new', 'manual')"
        )
    migrate(engine)
    migrate(engine)  # idempotent
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT id FROM local_ideas").fetchall() == [("i1",)]
        assert conn.execute("SELECT count(*) FROM social_metrics").fetchone() == (0,)


def test_the_database_itself_refuses_duplicates(db):
    engine, path = db
    migrate(engine)
    metric = (
        "INSERT INTO social_metrics (account_key, network, metric_date, fetched_at) "
        "VALUES ('bscode', 'instagram', '2026-12-22', '2026-12-23 08:00:00')"
    )
    post = (
        "INSERT INTO social_posts (account_key, network, external_id, fetched_at) "
        "VALUES (?, 'instagram', 'm1', '2026-12-23 08:00:00')"
    )
    with sqlite3.connect(path) as conn:
        conn.execute(metric)
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(metric)
        conn.execute(post, ("bscode",))
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(post, ("otra",))


def test_models_match_the_migrations(db):
    engine, _path = db
    migrate(engine)
    with engine.connect() as conn:
        diffs = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert [d for d in diffs if "social_" in repr(d) or "youtube_" in repr(d)] == []


def test_downgrade_removes_only_the_new_tables(db):
    engine, path = db
    migrate(engine)
    _upgrade(engine, "0002", down=True)
    with sqlite3.connect(path) as conn:
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert not {"social_metrics", "social_posts", "youtube_progress"} & names
    assert {"drafts", "publications", "local_ideas"} <= names
