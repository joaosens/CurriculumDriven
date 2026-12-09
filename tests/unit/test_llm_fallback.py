"""Unit tests for Gemini primary + Groq fallback LLM client and strict schema."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from curriculum_driven.config import Settings
from curriculum_driven.domain.canonical_resume import load_all_canonical_resumes
from curriculum_driven.domain.deduplication import normalize_job
from curriculum_driven.domain.enums import ResumeFamily
from curriculum_driven.domain.models import RawJobPosting, TailoredResumeLLMOutput
from curriculum_driven.infrastructure.external.llm_client import (
    GeminiWithGroqFallbackLLMClient,
    _make_gemini_json_schema,
    _make_strict_json_schema,
)


def test_schema_helpers_for_gemini_and_groq() -> None:
    raw = TailoredResumeLLMOutput.model_json_schema()
    gemini_schema = _make_gemini_json_schema(raw)
    groq_schema = _make_strict_json_schema(raw)
    assert "additionalProperties" not in str(gemini_schema)
    assert groq_schema.get("additionalProperties") is False


def test_llm_output_rejects_extra_fields() -> None:
    with pytest.raises(ValidationError):
        TailoredResumeLLMOutput.model_validate(
            {
                "headline": "Python Backend Developer",
                "summary": "Desenvolvedor Python com 2 anos de experiência prática.",
                "skills": [
                    {"category": "Backend", "items": ["Python", "FastAPI"]},
                    {"category": "Dados", "items": ["PostgreSQL"]},
                ],
                "experiences": [
                    {"role": "Dev", "context": "2 anos", "bullets": ["APIs REST"]},
                    {"role": "Sens Labs", "context": "Studio", "bullets": ["Produtos"]},
                ],
                "unexpected_field": "should fail",
            }
        )


def test_gemini_failure_falls_back_to_groq(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = Settings(
        database_url="sqlite+pysqlite:///:memory:",
        gemini_api_key="fake-gemini-key",
        groq_api_key="fake-groq-key",
        assets_category_dir=Path("assets/category"),
        scheduler_enabled=False,
    )
    canonical = load_all_canonical_resumes(cfg.assets_category_dir)[ResumeFamily.PYTHON_BACKEND]
    job = normalize_job(
        RawJobPosting(
            title="Python Backend Developer",
            company_name="Acme",
            location="Remoto",
            description="FastAPI e PostgreSQL.",
        )
    )

    client = GeminiWithGroqFallbackLLMClient(cfg)

    def _boom(*args, **kwargs):
        raise RuntimeError("Gemini quota exhausted")

    valid_json = (
        '{"headline":"Desenvolvedor Python Backend | FastAPI",'
        '"summary":"Desenvolvedor Python com 2 anos de experiência em FastAPI e PostgreSQL.",'
        '"skills":[{"category":"Backend","items":["Python","FastAPI"]},{"category":"DB","items":["PostgreSQL"]}],'
        '"experiences":[{"role":"Desenvolvedor Independente","context":"2 anos","bullets":["APIs REST em Python."]},'
        '{"role":"Sens Labs — Founder & Builder","context":"Venture Studio","bullets":["Produtos digitais."]}]}'
    )

    monkeypatch.setattr(client, "_call_gemini", _boom)
    monkeypatch.setattr(
        client,
        "_call_groq",
        lambda sys_p, usr_p: TailoredResumeLLMOutput.model_validate_json(valid_json),
    )

    result = client.tailor_resume(canonical, job, cfg.content_limits)
    assert result.provider == "groq"
    assert result.model == cfg.groq_model
    assert "FastAPI" in result.output.headline
