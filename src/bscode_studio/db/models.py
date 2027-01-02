"""SQLAlchemy models for `studio.db` (spec section 6).

Timestamps are timezone-aware UTC (`UtcDateTime`); ids are uuid4 strings.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from bscode_studio.domain.enums import (
    ArtState,
    DraftState,
    ExampleValidation,
    JobStatus,
    PlanState,
    Platform,
    PubStatus,
)


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_id() -> str:
    return str(uuid.uuid4())


class UtcDateTime(TypeDecorator[datetime]):
    """Stores naive UTC, returns timezone-aware UTC (SQLite drops tzinfo)."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime; use timezone-aware UTC")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        return None if value is None else value.replace(tzinfo=UTC)


def enum_col(enum_cls: type[StrEnum]) -> Enum:
    """Enum stored as its string value in a VARCHAR (no native enum, no CHECK)."""
    return Enum(
        enum_cls,
        native_enum=False,
        create_constraint=False,
        validate_strings=True,
        values_callable=lambda e: [m.value for m in e],
        length=32,
    )


class Base(DeclarativeBase):
    pass


class LocalIdea(Base):
    """Manual ideas; same columns as the radar `ideas` contract plus `source`."""

    __tablename__ = "local_ideas"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    # Radar contract value (youtube/tiktok/instagram/facebook/github/multi), not the Platform enum.
    platform: Mapped[str] = mapped_column(String(16))
    content_line: Mapped[str] = mapped_column(String(64))
    language: Mapped[str | None] = mapped_column(String(8))
    title_hint: Mapped[str | None] = mapped_column(Text)
    keywords: Mapped[str | None] = mapped_column(Text)  # JSON text
    evidence: Mapped[str | None] = mapped_column(Text)  # JSON text
    score: Mapped[float | None] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(16), default="new")
    source: Mapped[str] = mapped_column(String(16), default="manual")


class Draft(Base):
    __tablename__ = "drafts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    idea_id: Mapped[str] = mapped_column(String(64))
    idea_source: Mapped[str] = mapped_column(String(16))  # radar | manual
    content_line: Mapped[str] = mapped_column(String(64))
    state: Mapped[DraftState] = mapped_column(enum_col(DraftState), default=DraftState.authoring)
    storyboard_json: Mapped[str] = mapped_column(Text, default="{}")
    alignment_json: Mapped[str | None] = mapped_column(Text)
    author_used: Mapped[str | None] = mapped_column(String(32))
    audio_rights: Mapped[str | None] = mapped_column(String(16))  # original|library_only|none
    synthetic_voice: Mapped[bool] = mapped_column(Boolean, default=False)
    repo_url: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, onupdate=utcnow)
    error: Mapped[str | None] = mapped_column(Text)


class PlatformText(Base):
    __tablename__ = "platform_texts"

    draft_id: Mapped[str] = mapped_column(ForeignKey("drafts.id"), primary_key=True)
    platform: Mapped[Platform] = mapped_column(enum_col(Platform), primary_key=True)
    title_es: Mapped[str | None] = mapped_column(Text)
    title_en: Mapped[str | None] = mapped_column(Text)
    body_es: Mapped[str | None] = mapped_column(Text)
    body_en: Mapped[str | None] = mapped_column(Text)
    hashtags: Mapped[list[str] | None] = mapped_column(JSON)
    edited_by_user: Mapped[bool] = mapped_column(Boolean, default=False)


class Example(Base):
    __tablename__ = "examples"

    draft_id: Mapped[str] = mapped_column(ForeignKey("drafts.id"), primary_key=True)
    slug: Mapped[str] = mapped_column(String(128))
    language: Mapped[str] = mapped_column(String(32))
    files_json: Mapped[str] = mapped_column(Text, default="[]")
    validation: Mapped[ExampleValidation] = mapped_column(
        enum_col(ExampleValidation), default=ExampleValidation.unverified
    )
    validation_log: Mapped[str | None] = mapped_column(Text)
    commit_sha: Mapped[str | None] = mapped_column(String(64))
    url: Mapped[str | None] = mapped_column(Text)


class Publication(Base):
    __tablename__ = "publications"
    __table_args__ = (
        UniqueConstraint("draft_id", "platform", name="uq_publication_draft_platform"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    draft_id: Mapped[str] = mapped_column(ForeignKey("drafts.id"))
    platform: Mapped[Platform] = mapped_column(enum_col(Platform))
    status: Mapped[PubStatus] = mapped_column(enum_col(PubStatus), default=PubStatus.pending)
    scheduled_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    adapter: Mapped[str | None] = mapped_column(String(16))  # api | manual
    external_id: Mapped[str | None] = mapped_column(String(128))
    url: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0)  # retry/backoff budget
    # Monotonic ownership token, bumped on every claim; fences superseded attempts.
    claim_token: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_error: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    next_attempt_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, onupdate=utcnow)


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    draft_id: Mapped[str | None] = mapped_column(ForeignKey("drafts.id"))
    kind: Mapped[str] = mapped_column(String(32))
    status: Mapped[JobStatus] = mapped_column(enum_col(JobStatus), default=JobStatus.queued)
    progress: Mapped[int] = mapped_column(Integer, default=0)  # 0-100
    log_path: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UtcDateTime)


class Event(Base):
    """Append-only audit log. Never store secrets in `payload`."""

    __tablename__ = "events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    draft_id: Mapped[str | None] = mapped_column(ForeignKey("drafts.id"), index=True)
    type: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class SocialMetric(Base):
    """Daily account metrics (read-only contract for the dashboard)."""

    __tablename__ = "social_metrics"

    account_key: Mapped[str] = mapped_column(String(32), primary_key=True)
    network: Mapped[str] = mapped_column(String(16), primary_key=True)
    metric_date: Mapped[date] = mapped_column(Date, primary_key=True)
    followers: Mapped[int | None] = mapped_column(Integer)
    media_count: Mapped[int | None] = mapped_column(Integer)
    reach: Mapped[int | None] = mapped_column(Integer)
    views: Mapped[int | None] = mapped_column(Integer)
    interactions: Mapped[int | None] = mapped_column(Integer)
    fetched_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class YouTubeProgress(Base):
    """What the YouTube Partner Program asks for, day by day (read-only contract)."""

    __tablename__ = "youtube_progress"

    account_key: Mapped[str] = mapped_column(String(32), primary_key=True)
    metric_date: Mapped[date] = mapped_column(Date, primary_key=True)
    uploads_90d: Mapped[int | None] = mapped_column(Integer)
    shorts_views_90d: Mapped[int | None] = mapped_column(Integer)
    watch_minutes_365d: Mapped[int | None] = mapped_column(Integer)
    fetched_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class ShortResult(Base):
    """Cumulative per-Short retention and feed performance (read-only contract)."""

    __tablename__ = "short_results"

    external_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    account_key: Mapped[str] = mapped_column(String(32), nullable=False)
    feed_views: Mapped[int | None] = mapped_column(Integer)
    feed_engaged_views: Mapped[int | None] = mapped_column(Integer)
    feed_watched_pct: Mapped[float | None] = mapped_column(Float)
    views: Mapped[int | None] = mapped_column(Integer)
    engaged_views: Mapped[int | None] = mapped_column(Integer)
    watched_pct: Mapped[float | None] = mapped_column(Float)
    retention: Mapped[list[float] | None] = mapped_column(JSON(none_as_null=True))
    fetched_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class SocialPost(Base):
    """Recent posts/reels metrics (read-only contract for the dashboard)."""

    __tablename__ = "social_posts"

    account_key: Mapped[str] = mapped_column(String(32), nullable=False)
    network: Mapped[str] = mapped_column(String(16), primary_key=True)
    external_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    permalink: Mapped[str | None] = mapped_column(Text)
    caption_short: Mapped[str | None] = mapped_column(String(140))
    media_type: Mapped[str | None] = mapped_column(String(32))
    published_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    reach: Mapped[int | None] = mapped_column(Integer)
    views: Mapped[int | None] = mapped_column(Integer)
    likes: Mapped[int | None] = mapped_column(Integer)
    comments: Mapped[int | None] = mapped_column(Integer)
    saves: Mapped[int | None] = mapped_column(Integer)
    shares: Mapped[int | None] = mapped_column(Integer)
    fetched_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)


class ArtBatch(Base):
    """Upload batch of artwork files for a single account."""

    __tablename__ = "art_batches"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    account_key: Mapped[str] = mapped_column(String(32))
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class ArtAsset(Base):
    """Single media file belonging to an `ArtBatch`."""

    __tablename__ = "art_assets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    batch_id: Mapped[str] = mapped_column(ForeignKey("art_batches.id"), index=True)
    kind: Mapped[str] = mapped_column(String(8))  # photo | video
    original: Mapped[str] = mapped_column(String(255))
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    duration: Mapped[float | None] = mapped_column(Float)
    has_audio: Mapped[bool] = mapped_column(Boolean, default=False)
    fingerprint: Mapped[str] = mapped_column(String(16))
    similar_to: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


class ArtPlan(Base):
    """Proposed grouping of a batch's assets into art posts."""

    __tablename__ = "art_plans"
    __table_args__ = (
        Index(
            "uq_art_plan_thinking",
            "batch_id",
            unique=True,
            sqlite_where=text("state = 'thinking'"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    batch_id: Mapped[str] = mapped_column(ForeignKey("art_batches.id"), index=True)
    state: Mapped[PlanState] = mapped_column(enum_col(PlanState), default=PlanState.thinking)
    source: Mapped[str] = mapped_column(String(8), default="")
    hint: Mapped[str] = mapped_column(Text, default="")
    options: Mapped[list[Any]] = mapped_column(JSON, default=list)
    chosen: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, onupdate=utcnow)


class ArtPost(Base):
    """Prepared artwork post built from one or more assets in a batch."""

    __tablename__ = "art_posts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    batch_id: Mapped[str] = mapped_column(ForeignKey("art_batches.id"), index=True)
    account_key: Mapped[str] = mapped_column(String(32))
    state: Mapped[ArtState] = mapped_column(enum_col(ArtState), default=ArtState.draft)
    caption: Mapped[str] = mapped_column(Text, default="")
    hashtags: Mapped[list[str]] = mapped_column(JSON, default=list)
    sound: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    trim_start: Mapped[float | None] = mapped_column(Float)
    trim_end: Mapped[float | None] = mapped_column(Float)
    cover_second: Mapped[float | None] = mapped_column(Float)
    networks: Mapped[list[str]] = mapped_column(JSON, default=list)
    scheduled_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    moved_from: Mapped[datetime | None] = mapped_column(UtcDateTime)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, onupdate=utcnow)
    format: Mapped[str | None] = mapped_column(String(8))
    edit: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, server_default="{}")
    plan_id: Mapped[str | None] = mapped_column(String(36))
    writing_at: Mapped[datetime | None] = mapped_column(UtcDateTime)


class ArtPostItem(Base):
    """Ordered asset inside an `ArtPost`."""

    __tablename__ = "art_post_items"

    post_id: Mapped[str] = mapped_column(ForeignKey("art_posts.id"), primary_key=True)
    asset_id: Mapped[str] = mapped_column(ForeignKey("art_assets.id"), primary_key=True)
    position: Mapped[int] = mapped_column(Integer)
    alt_text: Mapped[str] = mapped_column(Text, default="")
    crop: Mapped[bool] = mapped_column(Boolean, default=False)
    facebook_reel: Mapped[bool] = mapped_column(Boolean, default=False)


class ArtPublication(Base):
    """Scheduled or completed publication of an `ArtPost` part to a network."""

    __tablename__ = "art_publications"
    __table_args__ = (
        UniqueConstraint("post_id", "network", "part", name="uq_art_publication_part"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    post_id: Mapped[str] = mapped_column(ForeignKey("art_posts.id"), index=True)
    network: Mapped[Platform] = mapped_column(enum_col(Platform))
    part: Mapped[str] = mapped_column(String(36), default="main")
    status: Mapped[PubStatus] = mapped_column(enum_col(PubStatus), default=PubStatus.pending)
    scheduled_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    next_attempt_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    claim_token: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    checkpoint: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    external_id: Mapped[str | None] = mapped_column(String(128))
    url: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    last_error: Mapped[str | None] = mapped_column(Text)
    notice: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, onupdate=utcnow)
