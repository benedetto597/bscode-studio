"""youtube_progress table: how far the channel is from the YouTube Partner Program

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-24
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "youtube_progress",
        sa.Column("account_key", sa.String(32), primary_key=True),
        sa.Column("metric_date", sa.Date(), primary_key=True),
        sa.Column("uploads_90d", sa.Integer()),
        sa.Column("shorts_views_90d", sa.Integer()),
        sa.Column("watch_minutes_365d", sa.Integer()),
        sa.Column("fetched_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("youtube_progress")
