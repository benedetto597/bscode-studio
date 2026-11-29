"""Alembic environment: uses the connection passed by `migrate()` or the settings DB."""

from __future__ import annotations

from alembic import context

from bscode_studio.db.models import Base

target_metadata = Base.metadata


def _run(connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        render_as_batch=True,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations() -> None:
    connection = context.config.attributes.get("connection")
    if connection is not None:
        _run(connection)
        return
    from bscode_studio.config import get_settings
    from bscode_studio.db.session import make_engine

    engine = make_engine(get_settings().studio_db_path)
    with engine.begin() as conn:
        _run(conn)


run_migrations()
