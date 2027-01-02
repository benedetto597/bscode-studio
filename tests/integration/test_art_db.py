"""Migrations 0006 to 0008: only what art needs appears, and it matches the models."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError

from bscode_studio.db.models import (
    ArtAsset,
    ArtBatch,
    ArtPlan,
    ArtPost,
    ArtPostItem,
    ArtPublication,
    Base,
)
from bscode_studio.db.session import MIGRATIONS_DIR, make_engine, migrate, session_factory
from bscode_studio.domain.enums import ArtState, PlanState, Platform, PubStatus

ART = {"art_batches", "art_assets", "art_posts", "art_post_items", "art_publications"}
WHEN = datetime(2027, 1, 4, 1, 0, tzinfo=UTC)


def _alembic(engine, action, revision: str) -> None:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        action(cfg, revision)


def _schema(engine) -> dict:
    found = inspect(engine)
    return {
        table: (
            [(c["name"], str(c["type"]), c["nullable"]) for c in found.get_columns(table)],
            sorted((i["name"], *i["column_names"], i["unique"]) for i in found.get_indexes(table)),
        )
        for table in found.get_table_names()
    }


@pytest.fixture
def engine(tmp_path):
    engine = make_engine(tmp_path / "studio.db")
    yield engine
    engine.dispose()


def test_migration_0006_adds_only_art_tables(engine):
    _alembic(engine, command.upgrade, "0005")
    before = _schema(engine)
    _alembic(engine, command.upgrade, "0006")
    after = _schema(engine)
    assert set(after) - set(before) == ART
    assert {t: after[t] for t in before} == before
    _alembic(engine, command.downgrade, "0005")
    assert _schema(engine) == before


def test_migration_0007_keeps_the_posts_that_exist(engine):
    _alembic(engine, command.upgrade, "0006")
    before = _schema(engine)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO art_batches VALUES ('b', 'marca_uno', '', '2027-01-01')"))
        conn.execute(
            text(
                "INSERT INTO art_posts (id, batch_id, account_key, state, caption, hashtags, sound,"
                " networks, created_at, updated_at) VALUES ('p', 'b', 'marca_uno', 'ready', 'Hola',"
                " '[]', '{}', '[]', '2027-01-01', '2027-01-01')"
            )
        )
    _alembic(engine, command.upgrade, "0007")
    after = _schema(engine)
    assert set(after) - set(before) == {"art_plans"}
    assert {t for t in before if after[t] != before[t]} == {"art_posts"}
    with engine.connect() as conn:
        row = conn.execute(text("SELECT caption, format, edit, plan_id FROM art_posts")).one()
    assert tuple(row) == ("Hola", None, "{}", None)
    _alembic(engine, command.downgrade, "0006")
    assert _schema(engine) == before


def test_migration_0008_only_says_when_a_text_started(engine):
    _alembic(engine, command.upgrade, "0007")
    before = _schema(engine)
    _alembic(engine, command.upgrade, "0008")
    after = _schema(engine)
    assert {t for t in after if after[t] != before.get(t)} == {"art_posts"}
    columns = {c["name"]: c["nullable"] for c in inspect(engine).get_columns("art_posts")}
    assert columns["writing_at"] is True
    _alembic(engine, command.downgrade, "0007")
    assert _schema(engine) == before


@pytest.mark.parametrize("table", sorted(ART | {"art_plans"}))
def test_tables_match_the_models(engine, table):
    migrate(engine)
    found = inspect(engine)
    model = Base.metadata.tables[table]
    assert {c["name"]: c["nullable"] for c in found.get_columns(table)} == {
        c.name: c.nullable for c in model.columns
    }
    assert found.get_pk_constraint(table)["constrained_columns"] == [
        c.name for c in model.primary_key.columns
    ]
    assert {i["name"] for i in found.get_indexes(table)} == {i.name for i in model.indexes}
    links = {
        (f["constrained_columns"][0], f["referred_table"]) for f in found.get_foreign_keys(table)
    }
    assert links == {(f.parent.name, f.column.table.name) for f in model.foreign_keys}


def _post(session) -> ArtPost:
    batch = ArtBatch(account_key="marca_uno")
    session.add(batch)
    session.flush()
    post = ArtPost(batch_id=batch.id, account_key="marca_uno")
    session.add(post)
    session.flush()
    return post


def test_defaults(engine):
    migrate(engine)
    sf = session_factory(engine)
    with sf() as session:
        post = _post(session)
        asset = ArtAsset(
            batch_id=post.batch_id,
            kind="photo",
            original="a.jpg",
            width=4,
            height=5,
            fingerprint="0",
        )
        session.add(asset)
        session.flush()
        session.add(ArtPostItem(post_id=post.id, asset_id=asset.id, position=0))
        session.add(ArtPublication(post_id=post.id, network=Platform.instagram, scheduled_at=WHEN))
        session.commit()
    with sf() as session:
        post = session.scalars(select(ArtPost)).one()
        assert (post.state, post.caption, post.hashtags) == (ArtState.draft, "", [])
        assert (post.sound, post.networks, post.scheduled_at) == ({}, [], None)
        item = session.scalars(select(ArtPostItem)).one()
        assert (item.alt_text, item.crop, item.facebook_reel) == ("", False, False)
        pub = session.scalars(select(ArtPublication)).one()
        assert (pub.part, pub.status, pub.checkpoint) == ("main", PubStatus.pending, {})
        assert (pub.attempts, pub.claim_token, pub.scheduled_at) == (0, 0, WHEN)
        assert session.scalars(select(ArtBatch)).one().note == ""


def test_same_network_and_part_cannot_repeat(engine):
    migrate(engine)
    with session_factory(engine)() as session:
        post = _post(session)
        for network, part in (("instagram", "main"), ("facebook", "main"), ("facebook", "asset-1")):
            session.add(
                ArtPublication(
                    post_id=post.id, network=Platform(network), part=part, scheduled_at=WHEN
                )
            )
        session.flush()
        session.add(ArtPublication(post_id=post.id, network=Platform.facebook, scheduled_at=WHEN))
        with pytest.raises(IntegrityError):
            session.flush()


def test_only_one_plan_thinks_per_batch(engine):
    migrate(engine)
    with session_factory(engine)() as session:
        batch = ArtBatch(account_key="marca_uno")
        session.add(batch)
        session.flush()
        first = ArtPlan(batch_id=batch.id)
        session.add(first)
        session.commit()
        assert (first.state, first.source, first.hint) == (PlanState.thinking, "", "")
        assert (first.options, first.chosen) == ([], None)
        session.add(ArtPlan(batch_id=batch.id))
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()
        first.state = PlanState.ready
        session.add_all(
            [ArtPlan(batch_id=batch.id, state=PlanState.ready), ArtPlan(batch_id=batch.id)]
        )
        session.commit()
