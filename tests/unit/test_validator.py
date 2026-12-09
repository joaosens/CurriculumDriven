"""Unit tests for strict Python factual validation and character limits."""

from pathlib import Path

from curriculum_driven.config import Settings
from curriculum_driven.domain.canonical_resume import (
    CanonicalFactRegistry,
    load_all_canonical_resumes,
)
from curriculum_driven.domain.enums import ResumeFamily, ValidationStatus
from curriculum_driven.domain.models import ExperienceEntry, SkillGroup, TailoredResumeLLMOutput
from curriculum_driven.domain.validator import assemble_tailored_resume, validate_tailored_resume


def _setup(family: ResumeFamily = ResumeFamily.PYTHON_BACKEND):
    cfg = Settings(
        database_url="sqlite+pysqlite:///:memory:",
        assets_category_dir=Path("assets/category"),
        scheduler_enabled=False,
    )
    resumes = load_all_canonical_resumes(cfg.assets_category_dir)
    registry = CanonicalFactRegistry(resumes)
    canonical = resumes[family]
    return cfg, resumes, registry, canonical


def _valid_llm_output() -> TailoredResumeLLMOutput:
    return TailoredResumeLLMOutput(
        headline="Desenvolvedor Python Backend | FastAPI, PostgreSQL & SQLAlchemy",
        summary=(
            "Desenvolvedor de Software com 2 anos de experiência prática em desenvolvimento "
            "independente de aplicações e sistemas Python Backend, APIs REST com FastAPI, "
            "PostgreSQL, SQLAlchemy, Redis e Pydantic."
        ),
        skills=[
            SkillGroup(
                category="Python & Backend",
                items=["Python", "FastAPI", "REST APIs", "SQLAlchemy", "Pydantic"],
            ),
            SkillGroup(
                category="Dados & Infraestrutura",
                items=["PostgreSQL", "Redis", "Docker", "Pytest", "Git"],
            ),
        ],
        experiences=[
            ExperienceEntry(
                role="Desenvolvedor Independente de Software & Sistemas",
                context="Desenvolvimento independente · 2 anos",
                bullets=[
                    "Desenvolvimento de serviços backend e APIs REST com Python e FastAPI.",
                    "Integração com PostgreSQL e Redis para persistência e gerenciamento de dados.",
                ],
            ),
            ExperienceEntry(
                role="Sens Labs — Founder & Builder",
                context="Venture Studio de Software",
                bullets=[
                    "Concepção e desenvolvimento de produtos digitais com engenharia backend e automação."
                ],
            ),
        ],
    )


def test_valid_tailored_resume_passes() -> None:
    cfg, _, registry, canonical = _setup()
    assembled = assemble_tailored_resume(canonical, _valid_llm_output())
    report = validate_tailored_resume(assembled, canonical, registry, cfg)
    assert report.status == ValidationStatus.VALID
    assert report.issues == []


def test_invalid_kicker_rejected() -> None:
    cfg, _, registry, canonical = _setup()
    assembled = assemble_tailored_resume(canonical, _valid_llm_output())
    assembled.kicker = "Senior Backend Architect"
    report = validate_tailored_resume(assembled, canonical, registry, cfg)
    assert report.status == ValidationStatus.NEEDS_REVIEW
    assert any(i.code == "INVALID_KICKER" for i in report.issues)


def test_character_overflow_flagged_not_truncated() -> None:
    cfg, _, registry, canonical = _setup()
    output = _valid_llm_output()
    output.summary = "Python FastAPI " * 50  # > 600 chars
    assembled = assemble_tailored_resume(canonical, output)
    report = validate_tailored_resume(assembled, canonical, registry, cfg)
    assert report.status == ValidationStatus.NEEDS_REVIEW
    assert "summary" in report.overflow_fields


def test_hallucinated_skill_and_metric_rejected() -> None:
    cfg, _, registry, canonical = _setup()
    output = _valid_llm_output()
    output.skills[0].items.append("Kubernetes")
    output.summary += " Aumentou performance em 45% com 5 anos de AWS."
    assembled = assemble_tailored_resume(canonical, output)
    report = validate_tailored_resume(assembled, canonical, registry, cfg)
    assert report.status == ValidationStatus.NEEDS_REVIEW
    codes = {i.code for i in report.issues}
    assert "FACTUAL_UNSUPPORTED_SKILL" in codes
    assert "FACTUAL_HALLUCINATED_TERM" in codes
    assert "FACTUAL_UNSUPPORTED_METRIC" in codes


def test_seniority_inflation_rejected() -> None:
    cfg, _, registry, canonical = _setup()
    output = _valid_llm_output()
    output.headline = "Tech Lead Sênior Python Backend"
    assembled = assemble_tailored_resume(canonical, output)
    report = validate_tailored_resume(assembled, canonical, registry, cfg)
    assert report.status == ValidationStatus.NEEDS_REVIEW
    assert any(i.code == "FACTUAL_SENIORITY_INFLATION" for i in report.issues)
