"""short_results table: per-Short retention and feed performance

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-24
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "short_results",
        sa.Column("external_id", sa.String(128), primary_key=True),
        sa.Column("account_key", sa.String(32), nullable=False),
        sa.Column("feed_views", sa.Integer()),
        sa.Column("feed_engaged_views", sa.Integer()),
        sa.Column("feed_watched_pct", sa.Float()),
        sa.Column("views", sa.Integer()),
        sa.Column("engaged_views", sa.Integer()),
        sa.Column("watched_pct", sa.Float()),
        sa.Column("retention", sa.JSON()),
        sa.Column("fetched_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("short_results")
