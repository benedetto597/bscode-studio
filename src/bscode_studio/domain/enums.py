"""Shared enums (no ORM imports, so schemas and services can use them freely)."""

from __future__ import annotations

from enum import StrEnum


class Platform(StrEnum):
    youtube = "youtube"
    instagram = "instagram"
    facebook = "facebook"
    tiktok = "tiktok"


class DraftState(StrEnum):
    authoring = "authoring"
    awaiting_voice = "awaiting_voice"
    processing_voice = "processing_voice"
    ready_for_review = "ready_for_review"
    approved = "approved"
    rejected = "rejected"
    failed = "failed"


class PubStatus(StrEnum):
    pending = "pending"
    scheduled = "scheduled"
    publishing = "publishing"
    published = "published"
    rejected = "rejected"
    failed = "failed"
    manual = "manual"


class JobStatus(StrEnum):
    queued = "queued"
    running = "running"
    done = "done"
    failed = "failed"


class ExampleValidation(StrEnum):
    passed = "passed"
    failed = "failed"
    unverified = "unverified"
    skipped = "skipped"


class ArtState(StrEnum):
    draft = "draft"
    preparing = "preparing"
    ready = "ready"
    approved = "approved"
    failed = "failed"


class PlanState(StrEnum):
    thinking = "thinking"
    ready = "ready"
