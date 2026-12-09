"""Application configuration loaded and validated via pydantic-settings."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    """Centralized, validated configuration sourced from environment / .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application
    app_env: str = "development"
    log_level: str = "INFO"
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    pipeline_trigger_token: str = ""

    # Database (supports Neon pooled DATABASE_URL + direct DATABASE_URL_UNPOOLED)
    database_url: str = Field(
        default="postgresql+psycopg://curriculum:change_me_postgres_password@localhost:5432/curriculum_driven"
    )
    database_url_unpooled: str = ""

    @field_validator("database_url", "database_url_unpooled", mode="before")
    @classmethod
    def _normalize_database_url(cls, value: object) -> str:
        url = str(value).strip()
        if not url:
            return ""
        if url.startswith("postgres://"):
            return "postgresql+psycopg://" + url[len("postgres://") :]
        if url.startswith("postgresql://"):
            return "postgresql+psycopg://" + url[len("postgresql://") :]
        return url

    @property
    def effective_migration_url(self) -> str:
        """Prefer direct unpooled connection string for Alembic schema migrations."""
        return self.database_url_unpooled or self.database_url

    # Job Search (Serper.dev primary or SerpAPI)
    search_provider: Literal["serper", "serpapi"] = "serper"
    serper_api_key: str = ""
    serper_site_filter: str = (
        "(site:gupy.io OR site:linkedin.com/jobs/view OR site:boards.greenhouse.io "
        "OR site:jobs.lever.co OR site:inhire.app OR site:solides.jobs)"
    )
    serper_tbs: str = "qdr:w"
    serpapi_api_key: str = ""
    serpapi_queries: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: [
            "Desenvolvedor Full Stack Junior",
            "Desenvolvedor Python Junior",
            "Python Backend FastAPI",
            "AI Engineer LLM Python",
            "Automation Engineer Python",
        ]
    )
    serpapi_location: str = "Brazil"
    serpapi_gl: str = "br"
    serpapi_hl: str = "pt"
    serpapi_max_results_per_query: int = Field(default=15, ge=1, le=50)
    serpapi_timeout_seconds: int = Field(default=30, ge=5, le=120)

    @property
    def effective_serper_api_key(self) -> str:
        """Accept SERPER_API_KEY or fallback to SERPAPI_API_KEY when migrating keys."""
        return self.serper_api_key or self.serpapi_api_key

    # LLM (Gemini primary + Groq fallback)
    gemini_api_key: str = ""
    gemini_model: str = "gemini-4-hydrogen"
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"
    llm_temperature: float = Field(default=0.2, ge=0.0, le=1.0)
    llm_timeout_seconds: int = Field(default=45, ge=5, le=180)
    llm_max_synthesis_retries: int = Field(default=2, ge=0, le=5)

    # Scheduler
    scheduler_enabled: bool = True
    scheduler_hour: int = Field(default=8, ge=0, le=23)
    scheduler_minute: int = Field(default=0, ge=0, le=59)
    scheduler_timezone: str = "America/Sao_Paulo"

    # Compatibility Weights
    weight_tech: float = Field(default=0.40, ge=0.0, le=1.0)
    weight_responsibility: float = Field(default=0.25, ge=0.0, le=1.0)
    weight_seniority: float = Field(default=0.20, ge=0.0, le=1.0)
    weight_modality_location: float = Field(default=0.10, ge=0.0, le=1.0)
    weight_language: float = Field(default=0.05, ge=0.0, le=1.0)
    min_compatibility_score: float = Field(default=45.0, ge=0.0, le=100.0)

    # Content Character Limits
    limit_name: int = Field(default=40, ge=10, le=100)
    limit_headline: int = Field(default=80, ge=20, le=150)
    limit_summary: int = Field(default=600, ge=100, le=1500)
    limit_skills: int = Field(default=850, ge=100, le=2000)
    limit_experience: int = Field(default=800, ge=100, le=2000)
    limit_education: int = Field(default=200, ge=50, le=500)
    limit_languages: int = Field(default=120, ge=30, le=300)
    limit_contacts: int = Field(default=200, ge=50, le=400)

    # Candidate & Assets
    candidate_kicker: str = "FullStack Development | Product Engineer | AI Engineer"
    candidate_preferred_locations: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["Curitiba", "Paraná", "Brasil", "Brazil", "Remoto", "Remote"]
    )
    assets_category_dir: Path = Path("assets/category")
    background_image_path: Path = Path("assets/background/1.png")
    candidate_photo_path: Path = Path("assets/photo/1.png")
    output_pdf_dir: Path = Path("output/pdfs")

    # PDF Rendering
    pdf_page_format: str = "A4"
    pdf_render_timeout_ms: int = Field(default=30000, ge=5000, le=120000)
    pdf_enable_local_playwright: bool = True

    @field_validator("serpapi_queries", mode="before")
    @classmethod
    def _parse_queries(cls, value: object) -> list[str]:
        if isinstance(value, str):
            sep = ";" if ";" in value else ","
            return [item.strip() for item in value.split(sep) if item.strip()]
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        raise ValueError("serpapi_queries must be a delimited string or list of strings")

    @field_validator("candidate_preferred_locations", mode="before")
    @classmethod
    def _parse_locations(cls, value: object) -> list[str]:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        raise ValueError("candidate_preferred_locations must be a comma-separated string or list")

    @model_validator(mode="after")
    def _validate_weights_sum(self) -> Settings:
        total = (
            self.weight_tech
            + self.weight_responsibility
            + self.weight_seniority
            + self.weight_modality_location
            + self.weight_language
        )
        if abs(total - 1.0) > 1e-4:
            raise ValueError(f"Scoring weights must sum to 1.0, got {total:.4f}")
        return self

    @property
    def content_limits(self) -> dict[str, int]:
        """Return active character limits per resume section."""
        return {
            "name": self.limit_name,
            "headline": self.limit_headline,
            "summary": self.limit_summary,
            "skills": self.limit_skills,
            "experience": self.limit_experience,
            "education": self.limit_education,
            "languages": self.limit_languages,
            "contacts": self.limit_contacts,
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
