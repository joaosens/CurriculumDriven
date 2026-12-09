"""SerpAPI Google Jobs client with retries and exponential backoff."""

from __future__ import annotations

from typing import Any

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from curriculum_driven.config import Settings
from curriculum_driven.domain.models import RawJobPosting
from curriculum_driven.infrastructure.logging import get_logger

logger = get_logger(__name__)

_SERPAPI_ENDPOINT = "https://serpapi.com/search.json"


class SerpAPIError(RuntimeError):
    """Raised when SerpAPI returns an unrecoverable error."""


class _TransientSerpAPIError(SerpAPIError):
    """Raised for HTTP 429/5xx or transport errors eligible for retry."""


class SerpAPIGoogleJobsClient:
    """Fetches Google Jobs results via SerpAPI."""

    def __init__(self, settings: Settings, http_client: httpx.Client | None = None) -> None:
        self._settings = settings
        self._http_client = http_client

    @retry(
        reraise=True,
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=12),
        retry=retry_if_exception_type((_TransientSerpAPIError, httpx.TransportError, httpx.TimeoutException)),
    )
    def _request_query(self, client: httpx.Client, query: str) -> dict[str, Any]:
        params = {
            "engine": "google_jobs",
            "q": query,
            "location": self._settings.serpapi_location,
            "gl": self._settings.serpapi_gl,
            "hl": self._settings.serpapi_hl,
            "api_key": self._settings.serpapi_api_key,
        }
        response = client.get(_SERPAPI_ENDPOINT, params=params)
        if response.status_code in (429, 500, 502, 503, 504):
            raise _TransientSerpAPIError(
                f"SerpAPI transient HTTP {response.status_code} for query '{query}'"
            )
        if response.status_code >= 400:
            raise SerpAPIError(
                f"SerpAPI HTTP {response.status_code} for query '{query}': {response.text[:300]}"
            )
        data = response.json()
        if "error" in data:
            raise SerpAPIError(f"SerpAPI error for query '{query}': {data['error']}")
        return data

    def fetch_jobs(self) -> list[RawJobPosting]:
        """Execute all configured queries and return normalized RawJobPosting objects."""
        if not self._settings.serpapi_api_key or self._settings.serpapi_api_key.startswith("your_"):
            raise SerpAPIError("SERPAPI_API_KEY is not configured")

        results: list[RawJobPosting] = []
        own_client = self._http_client is None
        client = self._http_client or httpx.Client(timeout=self._settings.serpapi_timeout_seconds)

        try:
            for query in self._settings.serpapi_queries:
                logger.info("serpapi_query_started", query=query)
                payload = self._request_query(client, query)
                jobs_raw = payload.get("jobs_results") or []
                limited = jobs_raw[: self._settings.serpapi_max_results_per_query]
                for item in limited:
                    apply_links = [
                        opt.get("link", "")
                        for opt in (item.get("apply_options") or [])
                        if isinstance(opt, dict) and opt.get("link")
                    ]
                    detected = item.get("detected_extensions") or {}
                    results.append(
                        RawJobPosting(
                            source_job_id=item.get("job_id"),
                            source_query=query,
                            title=item.get("title") or "Sem título",
                            company_name=item.get("company_name") or "",
                            location=item.get("location") or "",
                            description=item.get("description") or "",
                            apply_links=apply_links,
                            share_link=item.get("share_link"),
                            posted_at=detected.get("posted_at") if isinstance(detected, dict) else None,
                            extensions=item.get("extensions") or [],
                            detected_extensions=detected if isinstance(detected, dict) else {},
                            raw_payload=item,
                        )
                    )
                logger.info("serpapi_query_finished", query=query, count=len(limited))
        finally:
            if own_client:
                client.close()

        return results
