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
