"""Strict Python-side factual, structural, and character-limit validation."""

from __future__ import annotations

import re

from curriculum_driven.config import Settings
from curriculum_driven.domain.canonical_resume import CanonicalFactRegistry
from curriculum_driven.domain.enums import ValidationStatus
from curriculum_driven.domain.models import (
    CanonicalResumeData,
    ExperienceEntry,
    SkillGroup,
    TailoredResume,
    TailoredResumeLLMOutput,
    ValidationIssue,
    ValidationReport,
)

# Common external technologies, credentials, and seniority claims absent from canonical resumes.
_EXTERNAL_TECH_OR_CLAIM_TERMS: tuple[str, ...] = (
    "aws", "amazon web services", "azure", "gcp", "google cloud", "kubernetes", "k8s",
    "terraform", "ansible", "jenkins", "github actions", "gitlab ci", "ci/cd",
    "java", "spring", "c#", ".net", "dotnet", "golang", "rust", "ruby", "rails",
    "php", "laravel", "django", "flask", "node.js", "nodejs", "express", "nestjs",
    "mongodb", "mysql", "oracle", "cassandra", "dynamodb", "elasticsearch",
    "kafka", "rabbitmq", "celery", "graphql", "grpc", "vue", "vuejs", "angular", "svelte",
    "pytorch", "tensorflow", "keras", "scikit-learn", "spark", "airflow", "dbt",
    "snowflake", "databricks", "power bi", "tableau", "figma",
    "mestrado", "doutorado", "mba", "pós-graduação", "pos-graduacao",
    "aws certified", "scrum master", "pmp",
)

_UNSUPPORTED_SENIORITY_TERMS: tuple[str, ...] = (
    "senior", "sênior", "sr.", "tech lead", "staff engineer", "principal engineer",
    "especialista", "arquiteto", "architect", "head of", "cto", "diretor",
)

_NUMBER_RE = re.compile(r"\b\d+(?:[.,]\d+)?%?\b")


def assemble_tailored_resume(
    canonical: CanonicalResumeData,
    llm_output: TailoredResumeLLMOutput,
) -> TailoredResume:
    """Anchor immutable candidate identity & facts from canonical source with tailored sections."""
    return TailoredResume(
        family=canonical.family,
        name=canonical.name,
        kicker=canonical.kicker,
        headline=llm_output.headline.strip(),
        location=canonical.location,
        email=canonical.email,
        phone=canonical.phone,
        github_url=canonical.github_url,
        linkedin_url=canonical.linkedin_url,
        contacts_text=canonical.contacts_text,
        summary=llm_output.summary.strip(),
        skills=llm_output.skills,
        experiences=llm_output.experiences,
        education=canonical.education,
        languages=canonical.languages,
    )


def format_skills_text(skills: list[SkillGroup]) -> str:
    """Serialize skills groups to measure rendered character length."""
    return "\n".join(f"{grp.category}: {', '.join(grp.items)}" for grp in skills)


def format_experience_text(exp: ExperienceEntry) -> str:
    """Serialize a single experience entry to measure rendered character length."""
    bullets = "\n".join(f"- {b}" for b in exp.bullets)
    return f"{exp.role}\n{exp.context}\n{bullets}"


def _contains_token(text_lower: str, token: str) -> bool:
    return bool(re.search(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", text_lower))


def validate_tailored_resume(
    resume: TailoredResume,
    canonical: CanonicalResumeData,
    fact_registry: CanonicalFactRegistry,
    settings: Settings,
) -> ValidationReport:
    """Run deterministic character-limit and factual grounding checks without silent truncation."""
    issues: list[ValidationIssue] = []
    overflow_fields: list[str] = []
    factual_errors: list[str] = []

    # 1. Exact kicker & immutable canonical field verification
    if resume.kicker != settings.candidate_kicker:
        msg = f"Kicker must equal '{settings.candidate_kicker}', got '{resume.kicker}'"
        issues.append(ValidationIssue(code="INVALID_KICKER", field="kicker", message=msg))
        factual_errors.append(msg)

    if resume.name != canonical.name:
        msg = f"Name altered from '{canonical.name}' to '{resume.name}'"
        issues.append(ValidationIssue(code="CANONICAL_TAMPERED", field="name", message=msg))
        factual_errors.append(msg)

    if resume.education != canonical.education:
        msg = "Education altered from canonical source"
        issues.append(ValidationIssue(code="CANONICAL_TAMPERED", field="education", message=msg))
        factual_errors.append(msg)

    # 2. Character limit checks (never silently truncate)
    limits = settings.content_limits
    scalar_checks = [
        ("name", resume.name, limits["name"]),
        ("headline", resume.headline, limits["headline"]),
        ("summary", resume.summary, limits["summary"]),
        ("skills", format_skills_text(resume.skills), limits["skills"]),
        ("education", resume.education, limits["education"]),
        ("languages", " | ".join(resume.languages), limits["languages"]),
        ("contacts", resume.contacts_text, limits["contacts"]),
    ]
    for field_name, text_val, limit in scalar_checks:
        actual = len(text_val)
        if actual > limit:
            overflow_fields.append(field_name)
            issues.append(
                ValidationIssue(
                    code="CHAR_LIMIT_EXCEEDED",
                    field=field_name,
                    message=f"Field '{field_name}' exceeds limit ({actual} > {limit} chars)",
                    actual_length=actual,
                    limit=limit,
                )
            )

    for idx, exp in enumerate(resume.experiences):
        exp_text = format_experience_text(exp)
        actual = len(exp_text)
        field_name = f"experience_{idx + 1}"
        if actual > limits["experience"]:
            overflow_fields.append(field_name)
            issues.append(
                ValidationIssue(
                    code="CHAR_LIMIT_EXCEEDED",
                    field=field_name,
                    message=f"Field '{field_name}' exceeds limit ({actual} > {limits['experience']} chars)",
                    actual_length=actual,
                    limit=limits["experience"],
                )
            )

    # 3. Factual verification: skills allowlist
    for grp in resume.skills:
        for item in grp.items:
            if not fact_registry.is_skill_documented(item):
                msg = f"Undocumented skill item '{item}' in category '{grp.category}'"
                issues.append(
                    ValidationIssue(code="FACTUAL_UNSUPPORTED_SKILL", field="skills", message=msg)
                )
                factual_errors.append(msg)

    # 4. Factual verification: experience anchor & Sens Labs preservation
    if len(resume.experiences) != len(canonical.experiences):
        msg = f"Expected {len(canonical.experiences)} experiences, got {len(resume.experiences)}"
        issues.append(ValidationIssue(code="FACTUAL_EXPERIENCE_COUNT", field="experiences", message=msg))
        factual_errors.append(msg)
    elif "sens labs" not in resume.experiences[1].role.lower():
        msg = f"Second experience must reference 'Sens Labs', got '{resume.experiences[1].role}'"
        issues.append(ValidationIssue(code="FACTUAL_COMPANY_ALTERED", field="experience_2", message=msg))
        factual_errors.append(msg)

    # 5. Factual verification: scan tailored text for external technologies, metrics, or seniority inflation
    tailored_blob = "\n".join(
        [
            resume.headline,
            resume.summary,
            format_skills_text(resume.skills),
            *[format_experience_text(exp) for exp in resume.experiences],
        ]
    )
    tailored_lower = tailored_blob.lower()

    for term in _EXTERNAL_TECH_OR_CLAIM_TERMS:
        if _contains_token(tailored_lower, term) and not _contains_token(fact_registry.corpus_lower, term):
            msg = f"Unsupported technology/credential claim '{term}' not in canonical resumes"
            issues.append(ValidationIssue(code="FACTUAL_HALLUCINATED_TERM", field="content", message=msg))
            factual_errors.append(msg)

    for sen in _UNSUPPORTED_SENIORITY_TERMS:
        if _contains_token(tailored_lower, sen) and not _contains_token(fact_registry.corpus_lower, sen):
            msg = f"Unsupported seniority claim '{sen}' not documented in canonical resumes"
            issues.append(ValidationIssue(code="FACTUAL_SENIORITY_INFLATION", field="content", message=msg))
            factual_errors.append(msg)

    for num in _NUMBER_RE.findall(tailored_lower):
        if num not in fact_registry.allowed_numbers:
            msg = f"Unsupported numeric/metric value '{num}' not present in canonical source"
            issues.append(ValidationIssue(code="FACTUAL_UNSUPPORTED_METRIC", field="content", message=msg))
            factual_errors.append(msg)

    if factual_errors or overflow_fields:
        status = ValidationStatus.NEEDS_REVIEW
    else:
        status = ValidationStatus.VALID

    return ValidationReport(
        status=status,
        issues=issues,
        overflow_fields=overflow_fields,
        factual_errors=factual_errors,
    )
