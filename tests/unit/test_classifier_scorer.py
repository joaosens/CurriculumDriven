"""Unit tests for deterministic classification and weighted compatibility scoring."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from curriculum_driven.config import Settings
from curriculum_driven.domain.canonical_resume import load_all_canonical_resumes
from curriculum_driven.domain.classifier_scorer import assess_job
from curriculum_driven.domain.deduplication import normalize_job
from curriculum_driven.domain.enums import ResumeFamily
from curriculum_driven.domain.models import RawJobPosting


def _settings() -> Settings:
    return Settings(
        database_url="sqlite+pysqlite:///:memory:",
        assets_category_dir=Path("assets/category"),
        scheduler_enabled=False,
    )


def test_settings_rejects_invalid_weight_sum() -> None:
    with pytest.raises(ValidationError):
        Settings(
            database_url="sqlite+pysqlite:///:memory:",
            weight_tech=0.90,
            weight_responsibility=0.25,
        )


@pytest.mark.parametrize(
    ("title", "desc", "expected_family"),
    [
        (
            "Desenvolvedor Full Stack React TypeScript",
            "Atuação em interfaces web modernas com React, TypeScript, Tailwind CSS, Next.js, UI/UX e APIs FastAPI.",
            ResumeFamily.FULLSTACK,
        ),
        (
            "Desenvolvedor Python Backend",
            "Construção de APIs REST com Python, FastAPI, SQLAlchemy, Pydantic, PostgreSQL, Redis e arquitetura modular.",
            ResumeFamily.PYTHON_BACKEND,
        ),
        (
            "AI Engineer - LLM & Agentes",
            "Integração de modelos de linguagem, LLM APIs, construção de AI workflows, agentes de IA e orquestração em Python.",
            ResumeFamily.AI_ENGINEERING,
        ),
        (
            "Engenheiro de Automação Python",
            "Automação de processos, RPA, workflows automatizados, web scraping, ETL, coleta e integração entre sistemas com Python.",
            ResumeFamily.AUTOMATION,
        ),
    ],
)
def test_deterministic_family_classification(
    title: str, desc: str, expected_family: ResumeFamily
) -> None:
    cfg = _settings()
    canonical = load_all_canonical_resumes(cfg.assets_category_dir)
    job = normalize_job(
        RawJobPosting(
            title=title,
            company_name="Tech Studio",
            location="Remoto",
            description=f"Vaga remota para {desc} Requisitos: 2 anos de experiência.",
        )
    )
    assessment = assess_job(job, canonical, cfg)
    assert assessment.selected_family == expected_family
    assert assessment.total_score >= 50.0


@pytest.mark.parametrize(
    ("title", "desc"),
    [
        ("Estágio em Desenvolvimento Python", "Python, FastAPI, PostgreSQL, Docker, SQLAlchemy."),
        ("Software Engineer Intern", "Python, React, TypeScript, FastAPI, PostgreSQL."),
        ("Programa Trainee Tech", "Desenvolvimento Full Stack com React, TypeScript e Python."),
        ("Desenvolvedor Python Sênior", "Python, FastAPI, SQLAlchemy, PostgreSQL, Redis, Docker."),
        ("Engenheiro de Software Sr.", "Python, React, TypeScript, FastAPI, PostgreSQL."),
        ("Tech Lead Python", "Liderança técnica em Python, FastAPI e PostgreSQL."),
        ("Desenvolvedor Full Stack", "Requisitos: mínimo 5 anos de experiência com React e Python."),
        (
            "Desenvolvedor Python - Trabalho Remoto",
            "Ser um Desenvolvedor Python Sênior em nossa equipe de desenvolvimento.",
        ),
    ],
)
def test_blocked_seniorities_are_completely_disqualified(title: str, desc: str) -> None:
    cfg = _settings()
    canonical = load_all_canonical_resumes(cfg.assets_category_dir)
    job = normalize_job(
        RawJobPosting(
            title=title,
            company_name="Tech Studio",
            location="Remoto",
            description=desc,
        )
    )
    assessment = assess_job(job, canonical, cfg)
    assert assessment.is_eligible is False
    assert assessment.total_score == 0.0
    assert assessment.seniority_score == 0.0
    assert assessment.disqualification_reason is not None


def test_junior_prioritized_and_pleno_relevant() -> None:
    cfg = _settings()
    canonical = load_all_canonical_resumes(cfg.assets_category_dir)
    base_desc = (
        "Vaga remota Python Backend com FastAPI, SQLAlchemy, Pydantic, PostgreSQL, Redis, "
        "REST API e persistência de dados."
    )
    jr_job = normalize_job(
        RawJobPosting(
            title="Desenvolvedor Python Backend Júnior",
            company_name="Tech Studio",
            location="Remoto",
            description=base_desc,
        )
    )
    pleno_job = normalize_job(
        RawJobPosting(
            title="Desenvolvedor Python Backend Pleno",
            company_name="Tech Studio",
            location="Remoto",
            description=base_desc,
        )
    )
    unspec_job = normalize_job(
        RawJobPosting(
            title="Desenvolvedor Python Backend",
            company_name="Tech Studio",
            location="Remoto",
            description=base_desc,
        )
    )

    jr_res = assess_job(jr_job, canonical, cfg)
    pleno_res = assess_job(pleno_job, canonical, cfg)
    unspec_res = assess_job(unspec_job, canonical, cfg)

    assert jr_res.is_eligible is True
    assert pleno_res.is_eligible is True
    assert unspec_res.is_eligible is True
    assert jr_res.seniority_score == 100.0
    assert pleno_res.seniority_score == 80.0
    assert unspec_res.seniority_score == 70.0
    assert jr_res.total_score > pleno_res.total_score > unspec_res.total_score
    assert pleno_res.total_score >= 70.0
