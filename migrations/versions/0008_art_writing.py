"""writing_at column on art_posts

Revision ID: 0008
Revises: 0007
Create Date: 2027-01-01
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("art_posts", sa.Column("writing_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("art_posts", "writing_at")
