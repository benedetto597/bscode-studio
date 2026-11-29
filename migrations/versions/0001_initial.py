"""initial schema

Revision ID: 0001
Revises:
Create Date: 2026-11-24
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "local_ideas",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("platform", sa.String(16), nullable=False),
        sa.Column("content_line", sa.String(64), nullable=False),
        sa.Column("language", sa.String(8)),
        sa.Column("title_hint", sa.Text()),
        sa.Column("keywords", sa.Text()),
        sa.Column("evidence", sa.Text()),
        sa.Column("score", sa.Float()),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
    )
    op.create_table(
        "drafts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("idea_id", sa.String(64), nullable=False),
        sa.Column("idea_source", sa.String(16), nullable=False),
        sa.Column("content_line", sa.String(64), nullable=False),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("storyboard_json", sa.Text(), nullable=False),
        sa.Column("alignment_json", sa.Text()),
        sa.Column("author_used", sa.String(32)),
        sa.Column("audio_rights", sa.String(16)),
        sa.Column("synthetic_voice", sa.Boolean(), nullable=False),
        sa.Column("repo_url", sa.Text()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("error", sa.Text()),
    )
    op.create_table(
        "platform_texts",
        sa.Column("draft_id", sa.String(36), sa.ForeignKey("drafts.id"), primary_key=True),
        sa.Column("platform", sa.String(32), primary_key=True),
        sa.Column("title_es", sa.Text()),
        sa.Column("title_en", sa.Text()),
        sa.Column("body_es", sa.Text()),
        sa.Column("body_en", sa.Text()),
        sa.Column("hashtags", sa.JSON()),
        sa.Column("edited_by_user", sa.Boolean(), nullable=False),
    )
    op.create_table(
        "examples",
        sa.Column("draft_id", sa.String(36), sa.ForeignKey("drafts.id"), primary_key=True),
        sa.Column("slug", sa.String(128), nullable=False),
        sa.Column("language", sa.String(32), nullable=False),
        sa.Column("files_json", sa.Text(), nullable=False),
        sa.Column("validation", sa.String(32), nullable=False),
        sa.Column("validation_log", sa.Text()),
        sa.Column("commit_sha", sa.String(64)),
        sa.Column("url", sa.Text()),
    )
    op.create_table(
        "publications",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("draft_id", sa.String(36), sa.ForeignKey("drafts.id"), nullable=False),
        sa.Column("platform", sa.String(32), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("scheduled_at", sa.DateTime()),
        sa.Column("adapter", sa.String(16)),
        sa.Column("external_id", sa.String(128)),
        sa.Column("url", sa.Text()),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.Text()),
        sa.Column("published_at", sa.DateTime()),
        sa.Column("next_attempt_at", sa.DateTime()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("draft_id", "platform", name="uq_publication_draft_platform"),
    )
    op.create_table(
        "jobs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("draft_id", sa.String(36), sa.ForeignKey("drafts.id")),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("progress", sa.Integer(), nullable=False),
        sa.Column("log_path", sa.Text()),
        sa.Column("error", sa.Text()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("started_at", sa.DateTime()),
        sa.Column("finished_at", sa.DateTime()),
    )
    op.create_table(
        "events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("draft_id", sa.String(36), sa.ForeignKey("drafts.id")),
        sa.Column("type", sa.String(64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_events_draft_id", "events", ["draft_id"])


def downgrade() -> None:
    op.drop_index("ix_events_draft_id", table_name="events")
    for table in (
        "events",
        "jobs",
        "publications",
        "examples",
        "platform_texts",
        "drafts",
        "local_ideas",
    ):
        op.drop_table(table)
