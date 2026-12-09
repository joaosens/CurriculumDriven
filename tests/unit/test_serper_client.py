"""Unit tests for SerperJobsClient parsing, company extraction, and Google /goto unwrapping."""

import httpx

from curriculum_driven.config import Settings
from curriculum_driven.infrastructure.external.serper_client import (
    SerperJobsClient,
    _extract_title_and_company,
    _unwrap_google_goto,
)


def test_unwrap_google_goto_and_title_parsing() -> None:
    wrapped = "https://www.google.com/goto?url=https%3A%2F%2Fjobs.acme.com%2F123&gsessionid=abc"
    assert _unwrap_google_goto(wrapped) == "https://jobs.acme.com/123"
    assert _extract_title_and_company("Desenvolvedor Python at BairesDev | LinkedIn") == (
        "Desenvolvedor Python",
        "BairesDev",
    )
    assert _extract_title_and_company("DESENVOLVEDOR PYTHON - Grupo Roma Brasil - Gupy") == (
        "DESENVOLVEDOR PYTHON",
        "Grupo Roma Brasil",
    )


def test_serper_client_fetches_and_maps_results() -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["X-API-KEY"] == "test-serper-key"
        return httpx.Response(
            200,
            json={
                "organic": [
                    {
                        "title": "Desenvolvedor Python Júnior at Keeps | LinkedIn",
                        "link": "https://br.linkedin.com/jobs/view/dev-python-jr-123",
                        "snippet": "Vaga remota Python FastAPI PostgreSQL.",
                    }
                ]
            },
        )

    transport = httpx.MockTransport(_handler)
    cfg = Settings(
        database_url="sqlite+pysqlite:///:memory:",
        search_provider="serper",
        serper_api_key="test-serper-key",
        serpapi_queries=["Desenvolvedor Python Junior"],
        scheduler_enabled=False,
    )
    with httpx.Client(transport=transport) as http_client:
        jobs = SerperJobsClient(cfg, http_client=http_client).fetch_jobs()

    assert len(jobs) == 1
    assert jobs[0].title == "Desenvolvedor Python Júnior"
    assert jobs[0].company_name == "Keeps"
    assert jobs[0].apply_links == ["https://br.linkedin.com/jobs/view/dev-python-jr-123"]
