"""art tables: batches, assets, posts, post items and publications

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-31
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "art_batches",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("account_key", sa.String(32), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "art_assets",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("batch_id", sa.String(36), sa.ForeignKey("art_batches.id"), nullable=False),
        sa.Column("kind", sa.String(8), nullable=False),
        sa.Column("original", sa.String(255), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("duration", sa.Float()),
        sa.Column("has_audio", sa.Boolean(), nullable=False),
        sa.Column("fingerprint", sa.String(16), nullable=False),
        sa.Column("similar_to", sa.String(36)),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_art_assets_batch_id", "art_assets", ["batch_id"])
    op.create_table(
        "art_posts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("batch_id", sa.String(36), sa.ForeignKey("art_batches.id"), nullable=False),
        sa.Column("account_key", sa.String(32), nullable=False),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("caption", sa.Text(), nullable=False),
        sa.Column("hashtags", sa.JSON(), nullable=False),
        sa.Column("sound", sa.JSON(), nullable=False),
        sa.Column("trim_start", sa.Float()),
        sa.Column("trim_end", sa.Float()),
        sa.Column("cover_second", sa.Float()),
        sa.Column("networks", sa.JSON(), nullable=False),
        sa.Column("scheduled_at", sa.DateTime()),
        sa.Column("moved_from", sa.DateTime()),
        sa.Column("error", sa.Text()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_art_posts_batch_id", "art_posts", ["batch_id"])
    op.create_table(
        "art_post_items",
        sa.Column("post_id", sa.String(36), sa.ForeignKey("art_posts.id"), primary_key=True),
        sa.Column("asset_id", sa.String(36), sa.ForeignKey("art_assets.id"), primary_key=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("alt_text", sa.Text(), nullable=False),
        sa.Column("crop", sa.Boolean(), nullable=False),
        sa.Column("facebook_reel", sa.Boolean(), nullable=False),
    )
    op.create_table(
        "art_publications",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("post_id", sa.String(36), sa.ForeignKey("art_posts.id"), nullable=False),
        sa.Column("network", sa.String(32), nullable=False),
        sa.Column("part", sa.String(36), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("scheduled_at", sa.DateTime(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime()),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("claim_token", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("checkpoint", sa.JSON(), nullable=False),
        sa.Column("external_id", sa.String(128)),
        sa.Column("url", sa.Text()),
        sa.Column("published_at", sa.DateTime()),
        sa.Column("last_error", sa.Text()),
        sa.Column("notice", sa.Text()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("post_id", "network", "part", name="uq_art_publication_part"),
    )
    op.create_index("ix_art_publications_post_id", "art_publications", ["post_id"])


def downgrade() -> None:
    op.drop_index("ix_art_publications_post_id", table_name="art_publications")
    op.drop_table("art_publications")
    op.drop_table("art_post_items")
    op.drop_index("ix_art_posts_batch_id", table_name="art_posts")
    op.drop_table("art_posts")
    op.drop_index("ix_art_assets_batch_id", table_name="art_assets")
    op.drop_table("art_assets")
    op.drop_table("art_batches")
