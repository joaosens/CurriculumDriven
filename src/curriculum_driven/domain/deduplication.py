"""Deterministic job normalization and persistent deduplication key generation."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from curriculum_driven.domain.enums import JobLanguage, JobModality
from curriculum_driven.domain.models import NormalizedJob, RawJobPosting

_TRACKING_PARAM_PREFIXES = ("utm_", "ref", "fbclid", "gclid", "mc_", "trk", "source", "gh_src")
_WHITESPACE_RE = re.compile(r"\s+")


def normalize_text(value: str) -> str:
    """Normalize text for stable comparisons and fallback deduplication."""
    decomposed = unicodedata.normalize("NFKD", value or "")
    ascii_folded = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    cleaned = re.sub(r"[^\w\s]", " ", ascii_folded.lower())
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


def normalize_url(url: str | None) -> str | None:
    """Normalize an HTTP/HTTPS URL by removing tracking params and trailing slashes."""
    if not url:
        return None
    raw = url.strip()
    if not raw:
        return None
    parsed = urlparse(raw)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return None

    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]

    filtered_params = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if not any(k.lower().startswith(prefix) for prefix in _TRACKING_PARAM_PREFIXES)
    ]
    filtered_params.sort(key=lambda item: (item[0], item[1]))
    query = urlencode(filtered_params)
    path = parsed.path.rstrip("/") or "/"

    return urlunparse((parsed.scheme.lower(), host, path, "", query, ""))


def select_canonical_url(raw: RawJobPosting) -> str | None:
    """Pick the most stable URL from apply links or share link."""
    for link in raw.apply_links:
        norm = normalize_url(link)
        if norm and "google.com/search" not in norm:
            return norm
    if raw.share_link:
        norm = normalize_url(raw.share_link)
        if norm:
            return norm
    for link in raw.apply_links:
        norm = normalize_url(link)
        if norm:
            return norm
    return None


def compute_dedup_key(
    canonical_url: str | None,
    company: str,
    title: str,
    location: str,
) -> str:
    """Compute a deterministic SHA-256 deduplication key.

    Uses normalized canonical URL when available, otherwise falls back to
    normalized (company, title, location).
    """
    if canonical_url:
        payload = f"url:{canonical_url}"
    else:
        payload = (
            f"meta:{normalize_text(company)}|"
            f"{normalize_text(title)}|"
            f"{normalize_text(location)}"
        )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def detect_modality(title: str, location: str, description: str, extensions: list[str]) -> JobModality:
    """Infer work modality deterministically from job fields."""
    blob = normalize_text(" ".join([title, location, description, " ".join(extensions)]))
    if any(tok in blob for tok in ("hibrido", "hybrid", "modelo hibrido")):
        return JobModality.HYBRID
    if any(tok in blob for tok in ("remoto", "remote", "home office", "trabalho remoto", "anywhere")):
        return JobModality.REMOTE
    if any(tok in blob for tok in ("presencial", "on site", "onsite", "in office")):
        return JobModality.ONSITE
    return JobModality.UNKNOWN


def detect_language(title: str, description: str) -> JobLanguage:
    """Detect primary posting language using deterministic lexical markers."""
    text = f" {normalize_text(title)} {normalize_text(description)} "
    pt_markers = (
        " vaga ", " requisitos ", " experiencia ", " desenvolvimento ", " habilidades ",
        " conhecimento ", " atuacao ", " salario ", " beneficios ", " trabalho ", " para ", " com ",
    )
    en_markers = (
        " requirements ", " experience ", " responsibilities ", " skills ", " we are looking ",
        " software ", " engineer ", " developer ", " benefits ", " with ", " and ", " the ",
    )
    es_markers = (
        " requisitos ", " experiencia ", " puesto ", " desarrollo ", " buscamos ", " trabajo ", " con ",
    )
    pt_hits = sum(1 for m in pt_markers if m in text)
    en_hits = sum(1 for m in en_markers if m in text)
    es_hits = sum(1 for m in es_markers if m in text)

    if pt_hits >= en_hits and pt_hits >= 2:
        return JobLanguage.PT
    if en_hits > pt_hits and en_hits >= 2:
        return JobLanguage.EN
    if es_hits > max(pt_hits, en_hits) and es_hits >= 2:
        return JobLanguage.ES
    if pt_hits > 0:
        return JobLanguage.PT
    if en_hits > 0:
        return JobLanguage.EN
    return JobLanguage.UNKNOWN


def normalize_job(raw: RawJobPosting) -> NormalizedJob:
    """Convert a raw SerpAPI job posting into a clean NormalizedJob."""
    title = _WHITESPACE_RE.sub(" ", raw.title).strip()
    company = _WHITESPACE_RE.sub(" ", raw.company_name or "Empresa não informada").strip()
    location = _WHITESPACE_RE.sub(" ", raw.location or "Não especificada").strip()
    description_raw = (raw.description or "").strip()
    description_normalized = normalize_text(description_raw)
    canonical_url = select_canonical_url(raw)
    dedup_key = compute_dedup_key(canonical_url, company, title, location)
    modality = detect_modality(title, location, description_raw, raw.extensions)
    language = detect_language(title, description_raw)

    return NormalizedJob(
        dedup_key=dedup_key,
        canonical_url=canonical_url,
        source_job_id=raw.source_job_id,
        source_query=raw.source_query,
        title=title,
        company=company,
        location=location,
        modality=modality,
        language=language,
        description_raw=description_raw,
        description_normalized=description_normalized,
        posted_at_text=raw.posted_at,
        raw_payload=raw.raw_payload,
    )
