"""PostgreSQL / SQLAlchemy repositories with atomic deduplication and audit logging."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from curriculum_driven.domain.enums import JobStatus, ResumeFamily, ReviewStatus, ValidationStatus
from curriculum_driven.domain.models import (
    JobAssessment,
    NormalizedJob,
    ReviewItemSummary,
    TailoredResume,
    ValidationReport,
)
from curriculum_driven.infrastructure.db.orm import (
    GeneratedResumeORM,
    JobAssessmentORM,
    JobORM,
    PipelineRunORM,
    ProcessingEventORM,
)


def _utcnow() -> datetime:
    return datetime.now(UTC)


class PipelineRepository:
    """Persistence operations for pipeline runs, jobs, assessments, and reviews."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create_run(self, trigger_type: str) -> PipelineRunORM:
        """Create a new RUNNING pipeline run unless an active recent run exists."""
        stale_cutoff = _utcnow() - timedelta(hours=2)
        active = self._session.execute(
            select(PipelineRunORM).where(
                PipelineRunORM.status == "RUNNING",
                PipelineRunORM.started_at >= stale_cutoff,
            )
        ).scalar_one_or_none()
        if active is not None:
            raise RuntimeError(f"A pipeline run ({active.id}) is already in progress")

        run = PipelineRunORM(trigger_type=trigger_type, status="RUNNING")
        self._session.add(run)
        self._session.flush()
        return run

    def finalize_run(
        self,
        run: PipelineRunORM,
        *,
        status: str,
        jobs_fetched: int,
        jobs_new: int,
        jobs_deduplicated: int,
        resumes_generated: int,
        resumes_needs_review: int,
        error_summary: str | None = None,
    ) -> None:
        """Finalize run metrics and timestamp."""
        run.status = status
        run.finished_at = _utcnow()
        run.jobs_fetched = jobs_fetched
        run.jobs_new = jobs_new
        run.jobs_deduplicated = jobs_deduplicated
        run.resumes_generated = resumes_generated
        run.resumes_needs_review = resumes_needs_review
        run.error_summary = error_summary
        self._session.flush()

    def acquire_or_skip_job(
        self, normalized: NormalizedJob, run_id: UUID
    ) -> tuple[JobORM, bool]:
        """Atomically insert a new job or return the existing job if dedup_key collides.

        Uses a nested savepoint + UNIQUE(dedup_key) constraint so concurrent workers
        cannot create duplicate jobs or resumes.
        """
        now = _utcnow()
        job = JobORM(
            dedup_key=normalized.dedup_key,
            canonical_url=normalized.canonical_url,
            source_job_id=normalized.source_job_id,
            source_query=normalized.source_query,
            title=normalized.title,
            company=normalized.company,
            location=normalized.location,
            modality=normalized.modality.value,
            language=normalized.language.value,
            description_raw=normalized.description_raw,
            description_normalized=normalized.description_normalized,
            posted_at_text=normalized.posted_at_text,
            raw_payload=normalized.raw_payload,
            status=JobStatus.DISCOVERED.value,
            attempt_count=1,
            first_seen_at=now,
            last_seen_at=now,
            pipeline_run_id=run_id,
        )
        try:
            with self._session.begin_nested():
                self._session.add(job)
                self._session.flush()
            return job, True
        except IntegrityError:
            existing = self._session.execute(
                select(JobORM)
                .options(joinedload(JobORM.generated_resume))
                .where(JobORM.dedup_key == normalized.dedup_key)
            ).scalar_one()
            existing.last_seen_at = now
            self._session.flush()
            return existing, False

    def record_event(
        self,
        job_id: UUID,
        run_id: UUID | None,
        stage: str,
        status: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Append an immutable processing event."""
        self._session.add(
            ProcessingEventORM(
                job_id=job_id,
                pipeline_run_id=run_id,
                stage=stage,
                status=status,
                details=details or {},
            )
        )
        self._session.flush()

    def save_assessment(self, job: JobORM, assessment: JobAssessment) -> JobAssessmentORM:
        """Persist the compatibility assessment for a job (idempotent on job_id)."""
        existing = self._session.execute(
            select(JobAssessmentORM).where(JobAssessmentORM.job_id == job.id)
        ).scalar_one_or_none()
        if existing is not None:
            return existing

        orm_obj = JobAssessmentORM(
            job_id=job.id,
            selected_family=assessment.selected_family.value,
            total_score=assessment.total_score,
            tech_score=assessment.tech_score,
            responsibility_score=assessment.responsibility_score,
            seniority_score=assessment.seniority_score,
            modality_location_score=assessment.modality_location_score,
            language_score=assessment.language_score,
            scoring_breakdown={
                k: v.model_dump(mode="json") for k, v in assessment.all_family_scores.items()
            },
            weights_snapshot=assessment.weights_snapshot,
        )
        self._session.add(orm_obj)
        job.status = JobStatus.SCORED.value
        self._session.flush()
        return orm_obj

    def save_generated_resume(
        self,
        *,
        job: JobORM,
        assessment: JobAssessmentORM,
        family: ResumeFamily,
        llm_provider: str,
        llm_model: str,
        tailored_resume: TailoredResume | None,
        validation_report: ValidationReport,
        synthesis_attempts: int,
        pdf_path: str | None,
        pdf_sha256: str | None,
    ) -> GeneratedResumeORM:
        """Persist at most one GeneratedResumeORM per job (enforced by UNIQUE(job_id))."""
        existing = self._session.execute(
            select(GeneratedResumeORM).where(GeneratedResumeORM.job_id == job.id)
        ).scalar_one_or_none()
        if existing is not None:
            return existing

        record = GeneratedResumeORM(
            job_id=job.id,
            assessment_id=assessment.id,
            family=family.value,
            llm_provider=llm_provider,
            llm_model=llm_model,
            structured_content=tailored_resume.model_dump(mode="json") if tailored_resume else {},
            validation_status=validation_report.status.value,
            validation_issues=[i.model_dump(mode="json") for i in validation_report.issues],
            synthesis_attempts=synthesis_attempts,
            pdf_path=pdf_path,
            pdf_sha256=pdf_sha256,
            review_status=ReviewStatus.PENDING_REVIEW.value,
        )
        self._session.add(record)
        job.status = (
            JobStatus.GENERATED.value
            if validation_report.status == ValidationStatus.VALID
            else JobStatus.NEEDS_REVIEW.value
        )
        self._session.flush()
        return record

    def list_reviews(
        self,
        *,
        review_status: ReviewStatus | None = None,
        validation_status: ValidationStatus | None = None,
        limit: int = 50,
    ) -> list[ReviewItemSummary]:
        """Return generated resumes joined with job and assessment metadata for manual review."""
        stmt = (
            select(GeneratedResumeORM)
            .options(
                joinedload(GeneratedResumeORM.job),
                joinedload(GeneratedResumeORM.assessment),
            )
            .order_by(GeneratedResumeORM.created_at.desc())
            .limit(limit)
        )
        if review_status is not None:
            stmt = stmt.where(GeneratedResumeORM.review_status == review_status.value)
        if validation_status is not None:
            stmt = stmt.where(GeneratedResumeORM.validation_status == validation_status.value)

        rows = self._session.execute(stmt).scalars().all()
        items: list[ReviewItemSummary] = []
        for row in rows:
            items.append(
                ReviewItemSummary(
                    resume_id=row.id,
                    job_id=row.job_id,
                    job_title=row.job.title,
                    company=row.job.company,
                    location=row.job.location,
                    modality=row.job.modality,
                    canonical_url=row.job.canonical_url,
                    selected_family=ResumeFamily(row.family),
                    total_score=row.assessment.total_score,
                    validation_status=ValidationStatus(row.validation_status),
                    validation_issues=row.validation_issues,
                    review_status=ReviewStatus(row.review_status),
                    job_status=JobStatus(row.job.status),
                    pdf_path=row.pdf_path,
                    llm_provider=row.llm_provider,
                    llm_model=row.llm_model,
                )
            )
        return items

    def get_resume(self, resume_id: UUID) -> GeneratedResumeORM | None:
        """Fetch a single generated resume by ID."""
        return self._session.execute(
            select(GeneratedResumeORM)
            .options(joinedload(GeneratedResumeORM.job))
            .where(GeneratedResumeORM.id == resume_id)
        ).scalar_one_or_none()

    def update_review_status(
        self, resume_id: UUID, review_status: ReviewStatus, review_notes: str | None = None
    ) -> GeneratedResumeORM | None:
        """Update manual review decision for a generated resume."""
        record = self.get_resume(resume_id)
        if record is None:
            return None
        record.review_status = review_status.value
        if review_notes is not None:
            record.review_notes = review_notes
        self._session.flush()
        return record
