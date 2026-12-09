"""FastAPI routes for health, manual pipeline trigger, and resume review queue."""

from __future__ import annotations

import secrets
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict

from curriculum_driven.domain.enums import ReviewStatus, ValidationStatus
from curriculum_driven.domain.models import PipelineRunSummary, ReviewItemSummary, TailoredResume
from curriculum_driven.infrastructure.db.repositories import PipelineRepository
from curriculum_driven.infrastructure.db.session import check_db_connection, session_scope

router = APIRouter()


class ReviewUpdateRequest(BaseModel):
    """Payload to update a resume's manual review status."""

    model_config = ConfigDict(extra="forbid")

    review_status: ReviewStatus
    review_notes: str | None = None


def _get_state(request: Request):
    return request.app.state.container


ContainerDep = Annotated[object, Depends(_get_state)]


def _verify_trigger_token(
    container: ContainerDep,
    authorization: Annotated[str | None, Header()] = None,
) -> None:
    expected = container.settings.pipeline_trigger_token  # type: ignore[attr-defined]
    if not expected:
        return
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing bearer token")
    provided = authorization.removeprefix("Bearer ").strip()
    if not secrets.compare_digest(provided, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid bearer token")


@router.get("/health")
def health(container: ContainerDep) -> dict[str, object]:
    """Check service and database readiness."""
    db_ok = check_db_connection(container.engine)  # type: ignore[attr-defined]
    return {
        "status": "ok" if db_ok else "degraded",
        "database": "connected" if db_ok else "unreachable",
        "scheduler_next_run": container.scheduler.next_run_time,  # type: ignore[attr-defined]
    }


@router.post(
    "/pipeline/run",
    response_model=PipelineRunSummary,
    dependencies=[Depends(_verify_trigger_token)],
)
def trigger_pipeline(container: ContainerDep) -> PipelineRunSummary:
    """Trigger one manual or scheduled external execution of the daily pipeline."""
    try:
        return container.pipeline.run(trigger_type="manual")  # type: ignore[attr-defined]
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.get("/reviews", response_model=list[ReviewItemSummary])
def list_reviews(
    container: ContainerDep,
    review_status: Annotated[ReviewStatus | None, Query()] = None,
    validation_status: Annotated[ValidationStatus | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[ReviewItemSummary]:
    """List generated resumes awaiting or completed in manual review."""
    with session_scope(container.session_factory) as session:  # type: ignore[attr-defined]
        repo = PipelineRepository(session)
        return repo.list_reviews(
            review_status=review_status,
            validation_status=validation_status,
            limit=limit,
        )


@router.get("/reviews/{resume_id}/pdf")
def download_review_pdf(resume_id: UUID, container: ContainerDep) -> FileResponse:
    """Serve the generated PDF file for manual inspection, regenerating from DB if ephemeral disk cleared."""
    with session_scope(container.session_factory) as session:  # type: ignore[attr-defined]
        repo = PipelineRepository(session)
        record = repo.get_resume(resume_id)
        if record is None or not record.pdf_path:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="PDF not available")
        pdf_path = Path(record.pdf_path)
        structured = record.structured_content
        is_valid = record.validation_status == ValidationStatus.VALID.value

    if not pdf_path.exists():
        if is_valid and structured:
            tailored = TailoredResume.model_validate(structured)
            container.pipeline._pdf_renderer.render(tailored, pdf_path)  # type: ignore[attr-defined]
        else:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="PDF file missing on disk")

    return FileResponse(
        path=str(pdf_path),
        media_type="application/pdf",
        filename=pdf_path.name,
    )


@router.patch("/reviews/{resume_id}")
def update_review(
    resume_id: UUID,
    payload: ReviewUpdateRequest,
    container: ContainerDep,
) -> dict[str, object]:
    """Approve or discard a generated resume after manual review."""
    with session_scope(container.session_factory) as session:  # type: ignore[attr-defined]
        repo = PipelineRepository(session)
        updated = repo.update_review_status(
            resume_id=resume_id,
            review_status=payload.review_status,
            review_notes=payload.review_notes,
        )
        if updated is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Resume not found")
        return {
            "resume_id": str(updated.id),
            "review_status": updated.review_status,
            "review_notes": updated.review_notes,
        }
