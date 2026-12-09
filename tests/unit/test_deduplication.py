"""Unit tests for job normalization and deduplication keys."""

from curriculum_driven.domain.deduplication import (
    compute_dedup_key,
    normalize_job,
    normalize_url,
)
from curriculum_driven.domain.models import RawJobPosting


def test_normalize_url_strips_tracking_and_normalizes_host() -> None:
    u1 = "https://www.Example.com/jobs/123/?utm_source=google&utm_medium=cpc&id=42"
    u2 = "http://example.com/jobs/123?id=42&fbclid=xyz"
    # Scheme differs, host/path/query normalized identically per scheme
    assert normalize_url(u1) == "https://example.com/jobs/123?id=42"
    assert normalize_url(u2) == "http://example.com/jobs/123?id=42"


def test_dedup_key_same_for_tracking_variants() -> None:
    raw1 = RawJobPosting(
        title="Desenvolvedor Python",
        company_name="Acme Tech",
        location="Curitiba, PR",
        description="Vaga Python FastAPI",
        apply_links=["https://jobs.acme.com/vaga/99?utm_source=google_jobs"],
    )
    raw2 = RawJobPosting(
        title="Desenvolvedor Python",
        company_name="Acme Tech",
        location="Curitiba, PR",
        description="Vaga Python FastAPI",
        apply_links=["https://www.jobs.acme.com/vaga/99/?ref=serpapi"],
    )
    n1 = normalize_job(raw1)
    n2 = normalize_job(raw2)
    assert n1.dedup_key == n2.dedup_key


def test_dedup_key_fallback_uses_normalized_metadata() -> None:
    k1 = compute_dedup_key(None, "São Paulo Tech!", "Dev Full Stack", "Curitiba - PR")
    k2 = compute_dedup_key(None, "sao paulo tech", "dev full   stack", "Curitiba PR")
    k3 = compute_dedup_key(None, "Outra Empresa", "dev full stack", "Curitiba PR")
    assert k1 == k2
    assert k1 != k3
