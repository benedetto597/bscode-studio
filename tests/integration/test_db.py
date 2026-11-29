from __future__ import annotations

from datetime import UTC, datetime

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError

from bscode_studio.db.models import Base, Draft, Event, LocalIdea, Publication
from bscode_studio.db.session import make_engine, migrate, record_event, session_factory
from bscode_studio.domain.enums import DraftState, Platform, PubStatus

TABLES = {
    "local_ideas",
    "drafts",
    "platform_texts",
    "examples",
    "publications",
    "jobs",
    "events",
}


@pytest.fixture
def engine(tmp_path):
    eng = make_engine(tmp_path / "studio.db")
    migrate(eng)
    yield eng
    eng.dispose()


def test_migrate_creates_all_tables(engine):
    assert TABLES <= set(inspect(engine).get_table_names())


def test_migrate_is_idempotent(engine):
    migrate(engine)


def test_migration_matches_models(engine):
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"compare_type": True})
        assert compare_metadata(ctx, Base.metadata) == []


def test_journal_mode_is_wal_and_pragmas(engine):
    with engine.connect() as conn:
        assert conn.execute(text("PRAGMA journal_mode")).scalar() == "wal"
        assert conn.execute(text("PRAGMA busy_timeout")).scalar() == 5000
        assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1


def _draft(session) -> Draft:
    d = Draft(
        idea_id="i1",
        idea_source="manual",
        content_line="educacion",
        storyboard_json="{}",
    )
    session.add(d)
    session.flush()
    return d


def test_duplicate_publication_per_draft_platform_raises(engine):
    with session_factory(engine)() as s:
        d = _draft(s)
        s.add(Publication(draft_id=d.id, platform=Platform.youtube))
        s.commit()
        s.add(Publication(draft_id=d.id, platform=Platform.youtube))
        with pytest.raises(IntegrityError):
            s.commit()


def test_foreign_keys_enforced(engine):
    with session_factory(engine)() as s:
        s.add(Publication(draft_id="missing", platform=Platform.youtube))
        with pytest.raises(IntegrityError):
            s.commit()


def test_defaults_and_utc_roundtrip(engine):
    with session_factory(engine)() as s:
        d = _draft(s)
        s.add(LocalIdea(content_line="educacion", platform=Platform.youtube))
        s.commit()
        did = d.id
    with session_factory(engine)() as s:
        d = s.get(Draft, did)
        assert d.state == DraftState.authoring
        assert len(d.id) == 36
        assert d.created_at.tzinfo is not None
        assert d.created_at.utcoffset().total_seconds() == 0
        assert abs((datetime.now(UTC) - d.created_at).total_seconds()) < 60
        assert d.alignment_json is None
        idea = s.scalars(select(LocalIdea)).one()
        assert idea.source == "manual"
        assert idea.status == "new"


def test_publication_defaults(engine):
    with session_factory(engine)() as s:
        d = _draft(s)
        p = Publication(draft_id=d.id, platform=Platform.tiktok)
        s.add(p)
        s.commit()
        assert p.status == PubStatus.pending
        assert p.attempts == 0
        assert p.next_attempt_at is None


def test_record_event_stores_payload(engine):
    with session_factory(engine)() as s:
        d = _draft(s)
        record_event(s, d.id, "draft.created", {"k": [1, 2]})
        record_event(s, None, "batch.started", {})
        s.commit()
        events = s.scalars(select(Event).order_by(Event.id)).all()
        assert [e.type for e in events] == ["draft.created", "batch.started"]
        assert events[0].payload == {"k": [1, 2]}
        assert events[1].draft_id is None
        assert events[0].at.tzinfo is not None
