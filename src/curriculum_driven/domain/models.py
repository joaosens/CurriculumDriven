"""Strict Pydantic models for domain entities, scoring, and LLM output."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from curriculum_driven.domain.enums import (
    JobLanguage,
    JobModality,
    JobStatus,
    ResumeFamily,
    ReviewStatus,
    ValidationStatus,
)


class RawJobPosting(BaseModel):
    """Raw job item returned by SerpAPI Google Jobs."""

    model_config = ConfigDict(extra="allow")

    source_job_id: str | None = None
    source_query: str = ""
    title: str
    company_name: str = ""
    location: str = ""
    description: str = ""
    apply_links: list[str] = Field(default_factory=list)
    share_link: str | None = None
    posted_at: str | None = None
    extensions: list[str] = Field(default_factory=list)
    detected_extensions: dict[str, Any] = Field(default_factory=dict)
    raw_payload: dict[str, Any] = Field(default_factory=dict)


class NormalizedJob(BaseModel):
    """Deterministic normalized representation of a job posting."""

    model_config = ConfigDict(extra="forbid")

    dedup_key: str = Field(min_length=64, max_length=64)
    canonical_url: str | None = None
    source_job_id: str | None = None
    source_query: str
    title: str
    company: str
    location: str
    modality: JobModality
    language: JobLanguage
    description_raw: str
    description_normalized: str
    posted_at_text: str | None = None
    raw_payload: dict[str, Any] = Field(default_factory=dict)


class FamilyScoreDetail(BaseModel):
    """Detailed compatibility score breakdown for one resume family."""

    model_config = ConfigDict(extra="forbid")

    family: ResumeFamily
    total_score: float = Field(ge=0.0, le=100.0)
    tech_score: float = Field(ge=0.0, le=100.0)
    responsibility_score: float = Field(ge=0.0, le=100.0)
    seniority_score: float = Field(ge=0.0, le=100.0)
    modality_location_score: float = Field(ge=0.0, le=100.0)
    language_score: float = Field(ge=0.0, le=100.0)
    matched_tech_terms: list[str] = Field(default_factory=list)
    matched_responsibility_terms: list[str] = Field(default_factory=list)
    seniority_signal: str = "mid_or_unspecified"
    notes: list[str] = Field(default_factory=list)


class JobAssessment(BaseModel):
    """Final compatibility assessment across all four families."""

    model_config = ConfigDict(extra="forbid")

    selected_family: ResumeFamily
    total_score: float = Field(ge=0.0, le=100.0)
    tech_score: float = Field(ge=0.0, le=100.0)
    responsibility_score: float = Field(ge=0.0, le=100.0)
    seniority_score: float = Field(ge=0.0, le=100.0)
    modality_location_score: float = Field(ge=0.0, le=100.0)
    language_score: float = Field(ge=0.0, le=100.0)
    all_family_scores: dict[str, FamilyScoreDetail]
    weights_snapshot: dict[str, float]
    is_eligible: bool = True
    disqualification_reason: str | None = None


class SkillGroup(BaseModel):
    """Grouped technical skills section."""

    model_config = ConfigDict(extra="forbid")

    category: str = Field(min_length=2, max_length=60)
    items: list[str] = Field(min_length=1, max_length=20)


class ExperienceEntry(BaseModel):
    """Single work experience entry."""

    model_config = ConfigDict(extra="forbid")

    role: str = Field(min_length=2, max_length=100)
    context: str = Field(min_length=2, max_length=100)
    bullets: list[str] = Field(min_length=1, max_length=8)


class TailoredResumeLLMOutput(BaseModel):
    """Strict Pydantic schema enforced on LLM output (no extra fields allowed)."""

    model_config = ConfigDict(extra="forbid")

    headline: str = Field(min_length=5, max_length=120)
    summary: str = Field(min_length=30, max_length=900)
    skills: list[SkillGroup] = Field(min_length=2, max_length=6)
    experiences: list[ExperienceEntry] = Field(min_length=2, max_length=2)


class CanonicalResumeData(BaseModel):
    """Structured representation parsed from assets/category/*.md."""

    model_config = ConfigDict(extra="forbid")

    family: ResumeFamily
    source_path: str
    name: str
    kicker: str
    location: str
    email: str
    phone: str
    github_url: str
    linkedin_url: str
    summary: str
    skills: list[SkillGroup]
    experiences: list[ExperienceEntry]
    education: str
    languages: list[str]

    @property
    def contacts_text(self) -> str:
        """Formatted contacts string used for character-limit validation."""
        return (
            f"{self.location} | {self.email} | {self.phone} | "
            f"github.com/joaosens | linkedin.com/in/joao-eduardo-sens"
        )


class TailoredResume(BaseModel):
    """Complete, canonical-anchored resume ready for validation and PDF rendering."""

    model_config = ConfigDict(extra="forbid")

    family: ResumeFamily
    name: str
    kicker: str
    headline: str
    location: str
    email: str
    phone: str
    github_url: str
    linkedin_url: str
    contacts_text: str
    summary: str
    skills: list[SkillGroup]
    experiences: list[ExperienceEntry]
    education: str
    languages: list[str]


class ValidationIssue(BaseModel):
    """Structured description of a validation failure or warning."""

    model_config = ConfigDict(extra="forbid")

    code: str
    field: str
    message: str
    severity: str = "error"  # "error" | "warning"
    actual_length: int | None = None
    limit: int | None = None


class ValidationReport(BaseModel):
    """Result of Python-side factual and length validation."""

    model_config = ConfigDict(extra="forbid")

    status: ValidationStatus
    issues: list[ValidationIssue] = Field(default_factory=list)
    overflow_fields: list[str] = Field(default_factory=list)
    factual_errors: list[str] = Field(default_factory=list)


class PipelineRunSummary(BaseModel):
    """Summary returned after a pipeline run completes."""

    model_config = ConfigDict(extra="forbid")

    run_id: UUID
    trigger_type: str
    status: str
    jobs_fetched: int
    jobs_new: int
    jobs_deduplicated: int
    jobs_rejected_low_score: int
    resumes_generated: int
    resumes_needs_review: int
    errors: list[str] = Field(default_factory=list)


class ReviewItemSummary(BaseModel):
    """API response schema for manual review listing."""

    model_config = ConfigDict(extra="forbid")

    resume_id: UUID
    job_id: UUID
    job_title: str
    company: str
    location: str
    modality: str
    canonical_url: str | None
    selected_family: ResumeFamily
    total_score: float
    validation_status: ValidationStatus
    validation_issues: list[dict[str, Any]]
    review_status: ReviewStatus
    job_status: JobStatus
    pdf_path: str | None
    llm_provider: str
    llm_model: str
