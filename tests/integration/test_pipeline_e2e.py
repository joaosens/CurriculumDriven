"""Integration tests for end-to-end idempotent pipeline, deduplication, retries, and FastAPI."""

from pathlib import Path

from fastapi.testclient import TestClient

from curriculum_driven.application.pipeline import CurriculumPipeline
from curriculum_driven.application.ports import LLMGenerationResult
from curriculum_driven.config import Settings
from curriculum_driven.domain.enums import ReviewStatus, ValidationStatus
from curriculum_driven.domain.models import (
    ExperienceEntry,
    RawJobPosting,
    SkillGroup,
    TailoredResumeLLMOutput,
)
from curriculum_driven.infrastructure.db.orm import GeneratedResumeORM, JobORM
from curriculum_driven.infrastructure.db.session import (
    create_db_engine,
    create_session_factory,
    init_db,
)
from curriculum_driven.infrastructure.scheduler import DailyPipelineScheduler
from curriculum_driven.main import AppContainer, create_app


class StubJobSearchClient:
    def __init__(self, jobs: list[RawJobPosting]) -> None:
        self._jobs = jobs

    def fetch_jobs(self) -> list[RawJobPosting]:
        return list(self._jobs)


class StubLLMClient:
    def __init__(self, overflow_first_attempt: bool = False, always_overflow: bool = False) -> None:
        self.calls = 0
        self.overflow_first_attempt = overflow_first_attempt
        self.always_overflow = always_overflow

    def tailor_resume(self, canonical, job, limits, retry_feedback=None) -> LLMGenerationResult:
        self.calls += 1
        summary = (
            "Desenvolvedor Python com 2 anos de experiência prática em FastAPI, PostgreSQL e React."
        )
        if self.always_overflow or (self.overflow_first_attempt and retry_feedback is None):
            summary = "Python FastAPI PostgreSQL " * 28  # 728 chars > limit_summary(600), <= schema(900)

        output = TailoredResumeLLMOutput(
            headline="Desenvolvedor Python & FastAPI",
            summary=summary,
            skills=[
                SkillGroup(category="Backend", items=["Python", "FastAPI", "PostgreSQL"]),
                SkillGroup(category="Frontend", items=["React", "TypeScript"]),
            ],
            experiences=[
                ExperienceEntry(
                    role="Desenvolvedor Independente de Software",
                    context="Desenvolvimento independente · 2 anos",
                    bullets=["Desenvolvimento de APIs REST em Python e FastAPI."],
                ),
                ExperienceEntry(
                    role="Sens Labs — Founder & Builder",
                    context="Venture Studio de Software",
                    bullets=["Concepção e desenvolvimento de produtos digitais."],
                ),
            ],
        )
        return LLMGenerationResult(output=output, provider="gemini", model="gemini-4-hydrogen")


class StubPDFRenderer:
    def __init__(self) -> None:
        self.rendered_paths: list[Path] = []

    def render(self, resume, output_path: Path) -> str:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"%PDF-1.4\n%StubPDF\n")
        self.rendered_paths.append(output_path)
        return "abc123deadbeef"


def _sample_jobs() -> list[RawJobPosting]:
    return [
        RawJobPosting(
            title="Desenvolvedor Python Backend FastAPI",
            company_name="Beta Sistemas",
            location="Remoto",
            description=(
                "Vaga remota para desenvolvedor Python com FastAPI, PostgreSQL, SQLAlchemy, "
                "Pydantic, Redis e Docker. Experiência de 2 anos com APIs REST e persistência."
            ),
            apply_links=["https://beta.example.com/jobs/101?utm_source=google"],
        ),
        RawJobPosting(
            # Duplicate of job 1 with different tracking query param
            title="Desenvolvedor Python Backend FastAPI",
            company_name="Beta Sistemas",
            location="Remoto",
            description="Mesma vaga duplicada.",
            apply_links=["https://www.beta.example.com/jobs/101/?ref=linkedin"],
        ),
        RawJobPosting(
            title="Desenvolvedor Full Stack React TypeScript Python",
            company_name="Gamma Apps",
            location="Curitiba, PR",
            description=(
                "Desenvolvimento web Full Stack com React, TypeScript, Tailwind CSS, Next.js, "
                "Python e FastAPI. Foco em interfaces modernas e produto digital."
            ),
            apply_links=["https://gamma.example.com/careers/202"],
        ),
        RawJobPosting(
            title="Diretor Executivo Mainframe COBOL",
            company_name="Legacy Corp",
            location="Manaus, AM",
            description="Presencial em Manaus. Mainframe COBOL JCL 15 anos de experiência.",
            apply_links=["https://legacy.example.com/jobs/999"],
        ),
        RawJobPosting(
            title="Desenvolvedor Python Sênior",
            company_name="Senior Only Corp",
            location="Remoto",
            description="Vaga Python FastAPI PostgreSQL SQLAlchemy Redis Docker.",
            apply_links=["https://senior.example.com/jobs/888"],
        ),
        RawJobPosting(
            title="Estágio Desenvolvimento Full Stack",
            company_name="Intern Corp",
            location="Remoto",
            description="Estágio em React TypeScript Python FastAPI.",
            apply_links=["https://intern.example.com/jobs/777"],
        ),
    ]


def test_pipeline_deduplication_and_idempotency(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    cfg = Settings(
        database_url=f"sqlite+pysqlite:///{db_path}",
        assets_category_dir=Path("assets/category"),
        output_pdf_dir=tmp_path / "pdfs",
        scheduler_enabled=False,
        min_compatibility_score=45.0,
    )
    engine = create_db_engine(cfg.database_url)
    init_db(engine)
    session_factory = create_session_factory(engine)

    llm = StubLLMClient()
    pdf = StubPDFRenderer()
    pipeline = CurriculumPipeline(
        settings=cfg,
        session_factory=session_factory,
        job_search_client=StubJobSearchClient(_sample_jobs()),
        llm_client=llm,
        pdf_renderer=pdf,
    )

    # First run
    run1 = pipeline.run(trigger_type="test")
    assert run1.jobs_fetched == 6
    assert run1.jobs_new == 5
    assert run1.jobs_deduplicated == 1
    assert run1.jobs_rejected_low_score == 3
    assert run1.resumes_generated == 2
    assert llm.calls == 2
    assert len(pdf.rendered_paths) == 2

    # Second run with identical jobs: MUST NOT call LLM or render PDFs again
    run2 = pipeline.run(trigger_type="test")
    assert run2.jobs_new == 0
    assert run2.jobs_deduplicated == 6
    assert run2.resumes_generated == 0
    assert llm.calls == 2
    assert len(pdf.rendered_paths) == 2

    with session_factory() as session:
        assert session.query(JobORM).count() == 5
        assert session.query(GeneratedResumeORM).count() == 2

    # Verify FastAPI review endpoints
    scheduler = DailyPipelineScheduler(cfg, lambda: None)
    app = create_app(
        AppContainer(
            settings=cfg,
            engine=engine,
            session_factory=session_factory,
            pipeline=pipeline,
            scheduler=scheduler,
        )
    )
    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["database"] == "connected"

        reviews = client.get("/reviews")
        assert reviews.status_code == 200
        items = reviews.json()
        assert len(items) == 2

        resume_id = items[0]["resume_id"]
        pdf_resp = client.get(f"/reviews/{resume_id}/pdf")
        assert pdf_resp.status_code == 200
        assert pdf_resp.content.startswith(b"%PDF")

        patch_resp = client.patch(
            f"/reviews/{resume_id}",
            json={"review_status": ReviewStatus.APPROVED.value, "review_notes": "Ok para envio"},
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["review_status"] == "APPROVED"

    engine.dispose()


def test_overflow_triggers_retry_and_persistent_overflow_marks_needs_review(tmp_path: Path) -> None:
    db_path = tmp_path / "retry_test.db"
    cfg = Settings(
        database_url=f"sqlite+pysqlite:///{db_path}",
        assets_category_dir=Path("assets/category"),
        output_pdf_dir=tmp_path / "pdfs",
        scheduler_enabled=False,
        llm_max_synthesis_retries=1,
    )
    engine = create_db_engine(cfg.database_url)
    init_db(engine)
    session_factory = create_session_factory(engine)

    # Case 1: recovers on retry 2
    llm_recover = StubLLMClient(overflow_first_attempt=True)
    pdf = StubPDFRenderer()
    job_a = _sample_jobs()[0]
    p1 = CurriculumPipeline(
        settings=cfg,
        session_factory=session_factory,
        job_search_client=StubJobSearchClient([job_a]),
        llm_client=llm_recover,
        pdf_renderer=pdf,
    )
    r1 = p1.run(trigger_type="test")
    assert r1.resumes_generated == 1
    assert llm_recover.calls == 2

    # Case 2: persistent overflow -> NEEDS_REVIEW, no PDF rendered
    llm_fail = StubLLMClient(always_overflow=True)
    job_b = _sample_jobs()[2]
    p2 = CurriculumPipeline(
        settings=cfg,
        session_factory=session_factory,
        job_search_client=StubJobSearchClient([job_b]),
        llm_client=llm_fail,
        pdf_renderer=pdf,
    )
    r2 = p2.run(trigger_type="test")
    assert r2.resumes_needs_review == 1
    assert r2.resumes_generated == 0

    with session_factory() as session:
        needs_review = (
            session.query(GeneratedResumeORM)
            .filter(GeneratedResumeORM.validation_status == ValidationStatus.NEEDS_REVIEW.value)
            .one()
        )
        assert needs_review.pdf_path is None
        assert needs_review.synthesis_attempts == 2

    engine.dispose()
