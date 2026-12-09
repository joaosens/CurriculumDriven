"""Idempotent end-to-end daily CurriculumDriven pipeline orchestrator."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.orm import Session, sessionmaker

from curriculum_driven.application.ports import JobSearchClient, LLMClient, PDFRenderer
from curriculum_driven.config import Settings
from curriculum_driven.domain.canonical_resume import (
    CanonicalFactRegistry,
    load_all_canonical_resumes,
)
from curriculum_driven.domain.classifier_scorer import assess_job
from curriculum_driven.domain.deduplication import normalize_job
from curriculum_driven.domain.enums import JobStatus, ValidationStatus
from curriculum_driven.domain.models import (
    PipelineRunSummary,
    TailoredResume,
    ValidationIssue,
    ValidationReport,
)
from curriculum_driven.domain.validator import assemble_tailored_resume, validate_tailored_resume
from curriculum_driven.infrastructure.db.repositories import PipelineRepository
from curriculum_driven.infrastructure.db.session import session_scope
from curriculum_driven.infrastructure.logging import get_logger

logger = get_logger(__name__)


class CurriculumPipeline:
    """Coordinates search, normalization, deduplication, scoring, LLM tailoring, validation, and PDF rendering."""

    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: sessionmaker[Session],
        job_search_client: JobSearchClient,
        llm_client: LLMClient,
        pdf_renderer: PDFRenderer,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._job_search_client = job_search_client
        self._llm_client = llm_client
        self._pdf_renderer = pdf_renderer

    def run(self, trigger_type: str = "manual") -> PipelineRunSummary:
        """Execute one full idempotent pipeline run."""
        canonical_resumes = load_all_canonical_resumes(self._settings.assets_category_dir)
        fact_registry = CanonicalFactRegistry(canonical_resumes)

        with session_scope(self._session_factory) as session:
            repo = PipelineRepository(session)
            run = repo.create_run(trigger_type=trigger_type)
            run_id = run.id

        logger.info("pipeline_run_started", run_id=str(run_id), trigger_type=trigger_type)

        jobs_fetched = 0
        jobs_new = 0
        jobs_deduplicated = 0
        jobs_rejected_low_score = 0
        resumes_generated = 0
        resumes_needs_review = 0
        errors: list[str] = []

        try:
            raw_jobs = self._job_search_client.fetch_jobs()
            jobs_fetched = len(raw_jobs)
        except Exception as exc:
            err = f"Job search failed: {exc}"
            logger.error("pipeline_fetch_failed", run_id=str(run_id), error=str(exc))
            with session_scope(self._session_factory) as session:
                repo = PipelineRepository(session)
                run_obj = session.get(type(run), run_id)
                if run_obj is not None:
                    repo.finalize_run(
                        run_obj,
                        status="FAILED",
                        jobs_fetched=0,
                        jobs_new=0,
                        jobs_deduplicated=0,
                        resumes_generated=0,
                        resumes_needs_review=0,
                        error_summary=err,
                    )
            return PipelineRunSummary(
                run_id=run_id,
                trigger_type=trigger_type,
                status="FAILED",
                jobs_fetched=0,
                jobs_new=0,
                jobs_deduplicated=0,
                jobs_rejected_low_score=0,
                resumes_generated=0,
                resumes_needs_review=0,
                errors=[err],
            )

        for raw_job in raw_jobs:
            normalized = normalize_job(raw_job)
            with session_scope(self._session_factory) as session:
                repo = PipelineRepository(session)
                job_orm, is_new = repo.acquire_or_skip_job(normalized, run_id=run_id)

                if not is_new:
                    jobs_deduplicated += 1
                    repo.record_event(
                        job_orm.id,
                        run_id,
                        stage="DEDUPLICATION",
                        status="SKIPPED_DUPLICATE",
                        details={"dedup_key": normalized.dedup_key},
                    )
                    logger.info(
                        "job_deduplicated_skipped",
                        job_id=str(job_orm.id),
                        dedup_key=normalized.dedup_key,
                        title=normalized.title,
                    )
                    continue

                jobs_new += 1
                repo.record_event(
                    job_orm.id,
                    run_id,
                    stage="INGESTION",
                    status="DISCOVERED",
                    details={"dedup_key": normalized.dedup_key},
                )

                # Deterministic classification and scoring
                assessment = assess_job(normalized, canonical_resumes, self._settings)
                assessment_orm = repo.save_assessment(job_orm, assessment)
                repo.record_event(
                    job_orm.id,
                    run_id,
                    stage="SCORING",
                    status="SCORED",
                    details={
                        "selected_family": assessment.selected_family.value,
                        "total_score": assessment.total_score,
                    },
                )

                if not assessment.is_eligible or assessment.total_score < self._settings.min_compatibility_score:
                    jobs_rejected_low_score += 1
                    job_orm.status = JobStatus.REJECTED_LOW_SCORE.value
                    repo.record_event(
                        job_orm.id,
                        run_id,
                        stage="FILTER",
                        status="REJECTED_LOW_SCORE",
                        details={
                            "score": assessment.total_score,
                            "threshold": self._settings.min_compatibility_score,
                            "is_eligible": assessment.is_eligible,
                            "disqualification_reason": assessment.disqualification_reason,
                        },
                    )
                    continue

                # Controlled LLM tailoring + strict Python validation with overflow/factual retries
                canonical = canonical_resumes[assessment.selected_family]
                max_attempts = 1 + self._settings.llm_max_synthesis_retries
                retry_feedback: list[str] | None = None
                final_tailored: TailoredResume | None = None
                final_report: ValidationReport | None = None
                used_provider = "none"
                used_model = "none"
                attempts_made = 0

                try:
                    for attempt in range(1, max_attempts + 1):
                        attempts_made = attempt
                        llm_res = self._llm_client.tailor_resume(
                            canonical=canonical,
                            job=normalized,
                            limits=self._settings.content_limits,
                            retry_feedback=retry_feedback,
                        )
                        used_provider = llm_res.provider
                        used_model = llm_res.model

                        assembled = assemble_tailored_resume(canonical, llm_res.output)
                        report = validate_tailored_resume(
                            assembled, canonical, fact_registry, self._settings
                        )
                        final_tailored = assembled
                        final_report = report

                        if report.status == ValidationStatus.VALID:
                            break

                        retry_feedback = [issue.message for issue in report.issues]
                        logger.warning(
                            "validation_failed_retrying_synthesis",
                            job_id=str(job_orm.id),
                            attempt=attempt,
                            issues=retry_feedback,
                        )
                except Exception as exc:
                    err_msg = f"LLM synthesis failed for job {job_orm.id}: {exc}"
                    logger.error("job_llm_failed", job_id=str(job_orm.id), error=str(exc))
                    errors.append(err_msg)
                    job_orm.status = JobStatus.FAILED.value
                    job_orm.last_error = str(exc)
                    repo.record_event(
                        job_orm.id,
                        run_id,
                        stage="LLM_TAILORING",
                        status="FAILED",
                        details={"error": str(exc)},
                    )
                    continue

                assert final_report is not None
                pdf_path_str: str | None = None
                pdf_sha256: str | None = None

                if final_report.status == ValidationStatus.VALID and final_tailored is not None:
                    date_tag = datetime.now(UTC).strftime("%Y%m%d")
                    filename = f"{date_tag}_{assessment.selected_family.value}_{job_orm.id}.pdf"
                    output_path = Path(self._settings.output_pdf_dir) / filename
                    try:
                        pdf_sha256 = self._pdf_renderer.render(final_tailored, output_path)
                        pdf_path_str = str(output_path)
                        resumes_generated += 1
                    except Exception as exc:
                        err_msg = f"PDF rendering failed for job {job_orm.id}: {exc}"
                        logger.error("pdf_render_failed", job_id=str(job_orm.id), error=str(exc))
                        errors.append(err_msg)
                        final_report = ValidationReport(
                            status=ValidationStatus.NEEDS_REVIEW,
                            issues=[
                                *final_report.issues,
                                ValidationIssue(
                                    code="PDF_RENDER_FAILED",
                                    field="pdf",
                                    message=str(exc),
                                ),
                            ],
                            overflow_fields=final_report.overflow_fields,
                            factual_errors=[*final_report.factual_errors, str(exc)],
                        )
                        resumes_needs_review += 1
                else:
                    resumes_needs_review += 1

                repo.save_generated_resume(
                    job=job_orm,
                    assessment=assessment_orm,
                    family=assessment.selected_family,
                    llm_provider=used_provider,
                    llm_model=used_model,
                    tailored_resume=final_tailored,
                    validation_report=final_report,
                    synthesis_attempts=attempts_made,
                    pdf_path=pdf_path_str,
                    pdf_sha256=pdf_sha256,
                )
                repo.record_event(
                    job_orm.id,
                    run_id,
                    stage="RESUME_GENERATION",
                    status=final_report.status.value,
                    details={
                        "provider": used_provider,
                        "model": used_model,
                        "attempts": attempts_made,
                        "pdf_path": pdf_path_str,
                        "issues": [i.message for i in final_report.issues],
                    },
                )

        final_status = "COMPLETED_WITH_ERRORS" if errors else "COMPLETED"
        with session_scope(self._session_factory) as session:
            repo = PipelineRepository(session)
            run_obj = session.get(type(run), run_id)
            if run_obj is not None:
                repo.finalize_run(
                    run_obj,
                    status=final_status,
                    jobs_fetched=jobs_fetched,
                    jobs_new=jobs_new,
                    jobs_deduplicated=jobs_deduplicated,
                    resumes_generated=resumes_generated,
                    resumes_needs_review=resumes_needs_review,
                    error_summary="\n".join(errors) if errors else None,
                )

        summary = PipelineRunSummary(
            run_id=run_id,
            trigger_type=trigger_type,
            status=final_status,
            jobs_fetched=jobs_fetched,
            jobs_new=jobs_new,
            jobs_deduplicated=jobs_deduplicated,
            jobs_rejected_low_score=jobs_rejected_low_score,
            resumes_generated=resumes_generated,
            resumes_needs_review=resumes_needs_review,
            errors=errors,
        )
        logger.info("pipeline_run_finished", **summary.model_dump(mode="json"))
        return summary
