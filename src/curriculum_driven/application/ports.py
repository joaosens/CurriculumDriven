"""Application layer ports (interfaces for external integrations and rendering)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from curriculum_driven.domain.models import (
    CanonicalResumeData,
    NormalizedJob,
    RawJobPosting,
    TailoredResume,
    TailoredResumeLLMOutput,
)


@dataclass(frozen=True)
class LLMGenerationResult:
    """Result returned by an LLM provider."""

    output: TailoredResumeLLMOutput
    provider: str
    model: str


class JobSearchClient(Protocol):
    """Port for fetching job postings from an external job search API."""

    def fetch_jobs(self) -> list[RawJobPosting]:
        """Fetch raw job postings for all configured search queries."""
        ...


class LLMClient(Protocol):
    """Port for tailoring resume content using a controlled LLM."""

    def tailor_resume(
        self,
        canonical: CanonicalResumeData,
        job: NormalizedJob,
        limits: dict[str, int],
        retry_feedback: list[str] | None = None,
    ) -> LLMGenerationResult:
        """Generate structured tailored resume fields strictly grounded in canonical facts."""
        ...


class PDFRenderer(Protocol):
    """Port for rendering a validated tailored resume into a PDF file."""

    def render(self, resume: TailoredResume, output_path: Path) -> str:
        """Render the resume PDF to output_path and return its SHA-256 hex digest."""
        ...
