"""social_metrics and social_posts tables for daily read-only metrics

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-22
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "social_metrics",
        sa.Column("account_key", sa.String(32), primary_key=True),
        sa.Column("network", sa.String(16), primary_key=True),
        sa.Column("metric_date", sa.Date(), primary_key=True),
        sa.Column("followers", sa.Integer()),
        sa.Column("media_count", sa.Integer()),
        sa.Column("reach", sa.Integer()),
        sa.Column("views", sa.Integer()),
        sa.Column("interactions", sa.Integer()),
        sa.Column("fetched_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "social_posts",
        sa.Column("account_key", sa.String(32), nullable=False),
        sa.Column("network", sa.String(16), primary_key=True),
        sa.Column("external_id", sa.String(128), primary_key=True),
        sa.Column("permalink", sa.Text()),
        sa.Column("caption_short", sa.String(140)),
        sa.Column("media_type", sa.String(32)),
        sa.Column("published_at", sa.DateTime()),
        sa.Column("reach", sa.Integer()),
        sa.Column("views", sa.Integer()),
        sa.Column("likes", sa.Integer()),
        sa.Column("comments", sa.Integer()),
        sa.Column("saves", sa.Integer()),
        sa.Column("shares", sa.Integer()),
        sa.Column("fetched_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("social_posts")
    op.drop_table("social_metrics")
