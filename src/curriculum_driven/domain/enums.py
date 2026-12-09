"""Domain enumerations."""

from __future__ import annotations

from enum import StrEnum


class ResumeFamily(StrEnum):
    """The four approved resume families."""

    FULLSTACK = "FULLSTACK"
    PYTHON_BACKEND = "PYTHON_BACKEND"
    AI_ENGINEERING = "AI_ENGINEERING"
    AUTOMATION = "AUTOMATION"


class JobModality(StrEnum):
    """Work modality extracted from job listings."""

    REMOTE = "remote"
    HYBRID = "hybrid"
    ONSITE = "onsite"
    UNKNOWN = "unknown"


class JobLanguage(StrEnum):
    """Primary language of the job listing."""

    PT = "pt"
    EN = "en"
    ES = "es"
    UNKNOWN = "unknown"


class JobStatus(StrEnum):
    """Lifecycle status of a persisted job."""

    DISCOVERED = "DISCOVERED"
    SCORED = "SCORED"
    REJECTED_LOW_SCORE = "REJECTED_LOW_SCORE"
    GENERATED = "GENERATED"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    FAILED = "FAILED"


class ValidationStatus(StrEnum):
    """Outcome of strict Python post-LLM validation."""

    VALID = "VALID"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    FAILED = "FAILED"


class ReviewStatus(StrEnum):
    """Manual review queue status."""

    PENDING_REVIEW = "PENDING_REVIEW"
    APPROVED = "APPROVED"
    DISCARDED = "DISCARDED"
