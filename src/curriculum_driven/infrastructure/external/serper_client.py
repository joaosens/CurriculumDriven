"""Serper.dev Google Search client for job discovery with retries and backoff."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from curriculum_driven.config import Settings
from curriculum_driven.domain.models import RawJobPosting
from curriculum_driven.infrastructure.logging import get_logger

logger = get_logger(__name__)

_SERPER_ENDPOINT = "https://google.serper.dev/search"


class SerperError(RuntimeError):
    """Raised when Serper returns an unrecoverable error."""


class _TransientSerperError(SerperError):
    """Raised for HTTP 429/5xx or transport errors eligible for retry."""


def _unwrap_google_goto(url: str) -> str:
    """Extract target URL if Google wrapped an organic job link in /goto?url=..."""
    parsed = urlparse(url)
    if "google.com" in parsed.netloc and parsed.path == "/goto":
        qs = parse_qs(parsed.query)
        target = qs.get("url")
        if target:
            return target[0]
    return url


def _extract_title_and_company(raw_title: str) -> tuple[str, str]:
    """Parse common LinkedIn/Gupy/ATS title patterns into (title, company)."""
    cleaned = raw_title.strip()
    # Pattern: "Role at Company | LinkedIn" or "Role at Company"
    m_at = re.match(r"^(.+?)\s+at\s+([^|]+?)(?:\s*\|\s*LinkedIn)?$", cleaned, re.IGNORECASE)
    if m_at:
        return m_at.group(1).strip(), m_at.group(2).strip()

    # Pattern: "Role na empresa Company"
    m_na = re.match(r"^(.+?)\s+na empresa\s+([^|]+?)(?:\s*\.\.\.)?$", cleaned, re.IGNORECASE)
    if m_na:
        return m_na.group(1).strip(), m_na.group(2).strip()

    # Pattern: "Role - Company - Gupy"
    m_gupy = re.match(r"^(.+?)\s+-\s+(.+?)\s+-\s+Gupy$", cleaned, re.IGNORECASE)
    if m_gupy:
        return m_gupy.group(1).strip(), m_gupy.group(2).strip()

    return cleaned, ""


class SerperJobsClient:
    """Fetches job postings via Serper.dev Google Search (`https://google.serper.dev/search`)."""

    def __init__(self, settings: Settings, http_client: httpx.Client | None = None) -> None:
        self._settings = settings
        self._http_client = http_client

    @retry(
        reraise=True,
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=12),
        retry=retry_if_exception_type((_TransientSerperError, httpx.TransportError, httpx.TimeoutException)),
    )
    def _request_query(self, client: httpx.Client, query: str) -> dict[str, Any]:
        site_filter = self._settings.serper_site_filter.strip()
        effective_q = f"{site_filter} {query}".strip() if site_filter else query
        payload: dict[str, Any] = {
            "q": effective_q,
            "gl": self._settings.serpapi_gl,
            "hl": self._settings.serpapi_hl,
            "num": min(self._settings.serpapi_max_results_per_query, 20),
        }
        if self._settings.serper_tbs.strip():
            payload["tbs"] = self._settings.serper_tbs.strip()

        response = client.post(
            _SERPER_ENDPOINT,
            headers={
                "X-API-KEY": self._settings.effective_serper_api_key,
                "Content-Type": "application/json",
            },
            json=payload,
        )
        if response.status_code in (429, 500, 502, 503, 504):
            raise _TransientSerperError(
                f"Serper transient HTTP {response.status_code} for query '{query}'"
            )
        if response.status_code >= 400:
            raise SerperError(
                f"Serper HTTP {response.status_code} for query '{query}': {response.text[:300]}"
            )
        return response.json()

    def fetch_jobs(self) -> list[RawJobPosting]:
        """Execute configured queries on Serper and map organic/job results to RawJobPosting."""
        api_key = self._settings.effective_serper_api_key
        if not api_key or api_key.startswith("your_"):
            raise SerperError("SERPER_API_KEY is not configured")

        results: list[RawJobPosting] = []
        own_client = self._http_client is None
        client = self._http_client or httpx.Client(timeout=self._settings.serpapi_timeout_seconds)

        try:
            for query in self._settings.serpapi_queries:
                logger.info("serper_query_started", query=query)
                data = self._request_query(client, query)

                # Prefer structured jobs block if Serper returns one, plus organic job listings
                structured_jobs = data.get("jobs") or []
                for item in structured_jobs[: self._settings.serpapi_max_results_per_query]:
                    link = _unwrap_google_goto(item.get("link") or "")
                    results.append(
                        RawJobPosting(
                            source_job_id=item.get("jobId") or link or None,
                            source_query=query,
                            title=item.get("title") or "Sem título",
                            company_name=item.get("company") or "",
                            location=item.get("location") or self._settings.serpapi_location,
                            description=item.get("snippet") or item.get("description") or "",
                            apply_links=[link] if link else [],
                            posted_at=item.get("date"),
                            raw_payload=item,
                        )
                    )

                organic = data.get("organic") or []
                for item in organic[: self._settings.serpapi_max_results_per_query]:
                    raw_title = item.get("title") or "Sem título"
                    parsed_title, parsed_company = _extract_title_and_company(raw_title)
                    link = _unwrap_google_goto(item.get("link") or "")
                    snippet = item.get("snippet") or ""
                    results.append(
                        RawJobPosting(
                            source_job_id=link or None,
                            source_query=query,
                            title=parsed_title,
                            company_name=parsed_company,
                            location=self._settings.serpapi_location,
                            description=snippet,
                            apply_links=[link] if link else [],
                            posted_at=item.get("date"),
                            raw_payload=item,
                        )
                    )
                logger.info(
                    "serper_query_finished",
                    query=query,
                    jobs_count=len(structured_jobs),
                    organic_count=len(organic),
                )
        finally:
            if own_client:
                client.close()

        return results
