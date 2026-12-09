"""Deterministic job classification and weighted compatibility scoring."""

from __future__ import annotations

import re

from curriculum_driven.config import Settings
from curriculum_driven.domain.canonical_resume import CanonicalResumeData
from curriculum_driven.domain.deduplication import normalize_text
from curriculum_driven.domain.enums import JobLanguage, JobModality, ResumeFamily
from curriculum_driven.domain.models import FamilyScoreDetail, JobAssessment, NormalizedJob

_FAMILY_TECH_TERMS: dict[ResumeFamily, tuple[str, ...]] = {
    ResumeFamily.FULLSTACK: (
        "react", "typescript", "javascript", "next js", "nextjs", "vite", "tailwind",
        "frontend", "full stack", "fullstack", "ui", "ux", "design system", "html", "css",
        "python", "fastapi", "postgresql", "rest", "api", "docker", "sql",
    ),
    ResumeFamily.PYTHON_BACKEND: (
        "python", "fastapi", "sqlalchemy", "pydantic", "postgresql", "postgres", "redis",
        "rest", "api", "backend", "sql", "docker", "pytest", "arquitetura", "modular",
        "microservicos", "autenticacao", "etl", "pandas",
    ),
    ResumeFamily.AI_ENGINEERING: (
        "llm", "ai", "ia", "inteligencia artificial", "agentes", "agents", "rag",
        "openai", "gemini", "langchain", "workflow", "workflows", "prompt", "python",
        "fastapi", "orquestracao", "orquestracao de apis", "automacao inteligente",
    ),
    ResumeFamily.AUTOMATION: (
        "automacao", "automation", "rpa", "workflow", "n8n", "scraping", "web scraping",
        "etl", "elt", "integracao", "orquestracao", "python", "pandas", "numpy",
        "apis", "pipeline", "pipelines", "processamento", "scripts",
    ),
}

_FAMILY_RESP_TERMS: dict[ResumeFamily, tuple[str, ...]] = {
    ResumeFamily.FULLSTACK: (
        "interface", "interfaces", "aplicacoes web", "web", "produto", "product engineer",
        "usabilidade", "responsiva", "componentizacao", "frontend", "backend", "end to end",
    ),
    ResumeFamily.PYTHON_BACKEND: (
        "servico", "servicos", "backend", "api rest", "persistencia", "banco de dados",
        "modelagem", "validacao de dados", "regras de negocio", "escalabilidade", "integracao",
    ),
    ResumeFamily.AI_ENGINEERING: (
        "modelos de linguagem", "inteligencia artificial", "fluxos inteligentes", "agentes",
        "integracao de ia", "ai workflows", "automacao", "produto", "orquestracao",
    ),
    ResumeFamily.AUTOMATION: (
        "automatizar", "automacao de processos", "reduzir trabalho manual", "conectar sistemas",
        "coleta", "transformacao", "rotinas", "workflows automatizados", "integracao entre sistemas",
    ),
}

_TITLE_BOOST_TERMS: dict[ResumeFamily, tuple[str, ...]] = {
    ResumeFamily.FULLSTACK: ("full stack", "fullstack", "frontend", "product engineer", "react"),
    ResumeFamily.PYTHON_BACKEND: ("backend", "python", "api", "back end"),
    ResumeFamily.AI_ENGINEERING: ("ai ", " ia", "llm", "genai", "machine learning", "inteligencia artificial"),
    ResumeFamily.AUTOMATION: ("automation", "automacao", "rpa", "integracoes", "etl", "scraping"),
}


_BLOCKED_INTERN_TITLE_TERMS: tuple[str, ...] = (
    "estagio",
    "estagiario",
    "estagiaria",
    "intern",
    "internship",
    "trainee",
    "jovem aprendiz",
    "aprendiz",
)
_BLOCKED_INTERN_DESC_TERMS: tuple[str, ...] = (
    "vaga de estagio",
    "programa de estagio",
    "programa trainee",
    "programa de trainee",
    "vaga trainee",
)
_BLOCKED_SENIOR_TITLE_TERMS: tuple[str, ...] = (
    "senior",
    "sr",
    "staff",
    "principal",
    "architect",
    "arquiteto",
    "tech lead",
    "team lead",
    "lead engineer",
    "lead developer",
    "head",
    "diretor",
    "director",
    "especialista",
    "coordenador",
    "gerente",
    "cto",
)
_BLOCKED_SENIOR_DESC_TERMS: tuple[str, ...] = (
    "nivel senior",
    "vaga senior",
    "perfil senior",
    "senior level",
    "desenvolvedor senior",
    "desenvolvedor python senior",
    "desenvolvedor full stack senior",
    "desenvolvedor backend senior",
    "engenheiro senior",
    "senior developer",
    "senior engineer",
    "5 anos",
    "6 anos",
    "7 anos",
    "8 anos",
    "10 anos",
    "5 years",
    "6 years",
    "7 years",
    "8 years",
    "10 years",
    "minimo 5 anos",
    "at least 5 years",
)


def _contains_term(corpus: str, term: str) -> bool:
    return bool(re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", corpus))


def _score_seniority(title_norm: str, desc_norm: str) -> tuple[float, str, bool, str | None]:
    """Restrict estagio/trainee/senior completely; prioritize junior and keep pleno relevant."""
    blob = f"{title_norm} {desc_norm}"

    if any(_contains_term(title_norm, tok) for tok in _BLOCKED_INTERN_TITLE_TERMS) or any(
        _contains_term(desc_norm, tok) for tok in _BLOCKED_INTERN_DESC_TERMS
    ):
        return 0.0, "blocked_intern_trainee", False, "Senioridade bloqueada: estágio/trainee"

    if any(_contains_term(title_norm, tok) for tok in _BLOCKED_SENIOR_TITLE_TERMS) or any(
        _contains_term(desc_norm, tok) for tok in _BLOCKED_SENIOR_DESC_TERMS
    ):
        return 0.0, "blocked_senior", False, "Senioridade bloqueada: sênior/liderança"

    if any(_contains_term(title_norm, tok) for tok in ("junior", "jr", "entry level")) or any(
        _contains_term(blob, tok) for tok in ("junior", "jr", "1 ano", "2 anos", "1 year", "2 years")
    ):
        return 100.0, "junior_priority", True, None

    if any(_contains_term(blob, tok) for tok in ("pleno", "mid", "mid level", "middle")):
        return 80.0, "pleno_relevant", True, None

    return 70.0, "unspecified", True, None


def _score_modality_location(
    modality: JobModality,
    location: str,
    preferred_locations: list[str],
) -> float:
    loc_norm = normalize_text(location)
    pref_norms = [normalize_text(p) for p in preferred_locations if p.strip()]
    location_match = any(p in loc_norm for p in pref_norms if p)

    if modality == JobModality.REMOTE:
        return 100.0 if (location_match or "brasil" in loc_norm or "brazil" in loc_norm or "latam" in loc_norm or "unspecified" in loc_norm or "nao" in loc_norm) else 85.0
    if modality == JobModality.HYBRID:
        if "curitiba" in loc_norm:
            return 90.0
        return 45.0 if location_match else 25.0
    if modality == JobModality.ONSITE:
        if "curitiba" in loc_norm:
            return 85.0
        return 20.0
    # Unknown modality
    return 70.0 if location_match else 55.0


def _score_language(language: JobLanguage) -> float:
    if language == JobLanguage.PT:
        return 100.0
    if language == JobLanguage.EN:
        return 90.0
    if language == JobLanguage.UNKNOWN:
        return 75.0
    return 35.0


def assess_job(
    job: NormalizedJob,
    canonical_resumes: dict[ResumeFamily, CanonicalResumeData],
    settings: Settings,
) -> JobAssessment:
    """Deterministically score a normalized job across all four resume families."""
    title_norm = normalize_text(job.title)
    desc_norm = job.description_normalized
    combined = f"{title_norm} {desc_norm}"

    seniority_score, seniority_signal, is_eligible, disqualification_reason = _score_seniority(
        title_norm, desc_norm
    )
    modality_score = _score_modality_location(
        job.modality, job.location, settings.candidate_preferred_locations
    )
    language_score = _score_language(job.language)

    weights = {
        "tech": settings.weight_tech,
        "responsibility": settings.weight_responsibility,
        "seniority": settings.weight_seniority,
        "modality_location": settings.weight_modality_location,
        "language": settings.weight_language,
    }

    details: dict[str, FamilyScoreDetail] = {}
    for family in ResumeFamily:
        tech_terms = _FAMILY_TECH_TERMS[family]
        matched_tech = [t for t in tech_terms if _contains_term(combined, t)]
        # Reach 100% tech score around 6+ matched family tech signals
        raw_tech = min(100.0, (len(matched_tech) / 6.0) * 100.0)
        if any(bt in title_norm for bt in _TITLE_BOOST_TERMS[family]):
            raw_tech = min(100.0, raw_tech + 20.0)

        resp_terms = _FAMILY_RESP_TERMS[family]
        matched_resp = [r for r in resp_terms if _contains_term(combined, r)]
        raw_resp = min(100.0, (len(matched_resp) / 4.0) * 100.0)
        if not matched_resp and raw_tech > 0:
            raw_resp = min(50.0, raw_tech * 0.5)

        total = (
            raw_tech * settings.weight_tech
            + raw_resp * settings.weight_responsibility
            + seniority_score * settings.weight_seniority
            + modality_score * settings.weight_modality_location
            + language_score * settings.weight_language
        )
        if not is_eligible:
            total = 0.0

        notes: list[str] = []
        if not is_eligible and disqualification_reason:
            notes.append(disqualification_reason)
        elif family in canonical_resumes and matched_tech:
            notes.append(f"Matched {len(matched_tech)} tech signals for {family.value}")

        details[family.value] = FamilyScoreDetail(
            family=family,
            total_score=round(total, 2),
            tech_score=round(raw_tech, 2),
            responsibility_score=round(raw_resp, 2),
            seniority_score=round(seniority_score, 2),
            modality_location_score=round(modality_score, 2),
            language_score=round(language_score, 2),
            matched_tech_terms=matched_tech,
            matched_responsibility_terms=matched_resp,
            seniority_signal=seniority_signal,
            notes=notes,
        )

    best_detail = max(
        details.values(),
        key=lambda d: (d.total_score, d.tech_score, d.responsibility_score),
    )

    return JobAssessment(
        selected_family=best_detail.family,
        total_score=best_detail.total_score,
        tech_score=best_detail.tech_score,
        responsibility_score=best_detail.responsibility_score,
        seniority_score=best_detail.seniority_score,
        modality_location_score=best_detail.modality_location_score,
        language_score=best_detail.language_score,
        all_family_scores=details,
        weights_snapshot=weights,
        is_eligible=is_eligible,
        disqualification_reason=disqualification_reason,
    )
