"""art_plans table and edit/plan columns on art_posts

Revision ID: 0007
Revises: 0006
Create Date: 2027-01-01
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "art_plans",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("batch_id", sa.String(36), sa.ForeignKey("art_batches.id"), nullable=False),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("source", sa.String(8), nullable=False),
        sa.Column("hint", sa.Text(), nullable=False),
        sa.Column("options", sa.JSON(), nullable=False),
        sa.Column("chosen", sa.Integer()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_art_plans_batch_id", "art_plans", ["batch_id"])
    op.create_index(
        "uq_art_plan_thinking",
        "art_plans",
        ["batch_id"],
        unique=True,
        sqlite_where=sa.text("state = 'thinking'"),
    )
    op.add_column("art_posts", sa.Column("format", sa.String(8)))
    op.add_column("art_posts", sa.Column("edit", sa.JSON(), nullable=False, server_default="{}"))
    op.add_column("art_posts", sa.Column("plan_id", sa.String(36)))


def downgrade() -> None:
    op.drop_column("art_posts", "plan_id")
    op.drop_column("art_posts", "edit")
    op.drop_column("art_posts", "format")
    op.drop_index("uq_art_plan_thinking", table_name="art_plans")
    op.drop_index("ix_art_plans_batch_id", table_name="art_plans")
    op.drop_table("art_plans")
