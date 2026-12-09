"""Generate all 4 mock tailored resume PDFs + PNG previews in mock/ using the real pipeline."""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

from curriculum_driven.application.pipeline import CurriculumPipeline
from curriculum_driven.config import get_settings
from curriculum_driven.domain.models import RawJobPosting, TailoredResume
from curriculum_driven.infrastructure.db.orm import GeneratedResumeORM
from curriculum_driven.infrastructure.db.session import (
    create_db_engine,
    create_session_factory,
    init_db,
)
from curriculum_driven.infrastructure.external.llm_client import GeminiWithGroqFallbackLLMClient
from curriculum_driven.infrastructure.rendering.pdf_renderer import PlaywrightPDFRenderer

MOCK_DIR = Path(__file__).resolve().parent


class MockJobSearchClient:
    """Loads mock job postings from mock/jobs_mock.json."""

    def __init__(self, json_path: Path) -> None:
        self._json_path = json_path

    def fetch_jobs(self) -> list[RawJobPosting]:
        items = json.loads(self._json_path.read_text(encoding="utf-8"))
        return [RawJobPosting.model_validate(item) for item in items]


def main() -> None:
    base_cfg = get_settings()

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        cfg = base_cfg.model_copy(
            update={
                "database_url": f"sqlite+pysqlite:///{tmp_path / 'mock_e2e.db'}",
                "output_pdf_dir": tmp_path / "pdfs",
                "scheduler_enabled": False,
            }
        )
        engine = create_db_engine(cfg.database_url)
        init_db(engine)
        session_factory = create_session_factory(engine)

        llm_client = GeminiWithGroqFallbackLLMClient(cfg)
        pdf_renderer = PlaywrightPDFRenderer(cfg)
        pipeline = CurriculumPipeline(
            settings=cfg,
            session_factory=session_factory,
            job_search_client=MockJobSearchClient(MOCK_DIR / "jobs_mock.json"),
            llm_client=llm_client,
            pdf_renderer=pdf_renderer,
        )

        summary = pipeline.run(trigger_type="mock-e2e")
        print("PIPELINE SUMMARY:", summary.model_dump_json(indent=2))

        with session_factory() as session:
            rows = session.query(GeneratedResumeORM).all()
            for row in rows:
                out_pdf = MOCK_DIR / f"{row.family}_mock.pdf"
                out_png = MOCK_DIR / f"{row.family}_mock.png"
                out_json = MOCK_DIR / f"{row.family}_mock.json"

                if row.pdf_path and Path(row.pdf_path).exists():
                    shutil.copy2(row.pdf_path, out_pdf)

                if row.structured_content:
                    tailored = TailoredResume.model_validate(row.structured_content)
                    out_json.write_text(
                        tailored.model_dump_json(indent=2), encoding="utf-8"
                    )
                    pdf_renderer.render(tailored, out_pdf, png_preview_path=out_png)

                print(
                    f"GENERATED {row.family}: status={row.validation_status}, "
                    f"provider={row.llm_provider}/{row.llm_model}, "
                    f"attempts={row.synthesis_attempts}, pdf={out_pdf.name}"
                )

        # Idempotency check: second run must deduplicate all 6 items and generate 0 new resumes
        summary_2 = pipeline.run(trigger_type="mock-e2e-repeat")
        print("IDEMPOTENCY CHECK:", summary_2.model_dump_json(indent=2))
        assert summary_2.jobs_new == 0
        assert summary_2.jobs_deduplicated == summary.jobs_fetched
        assert summary_2.resumes_generated == 0

        engine.dispose()


if __name__ == "__main__":
    main()
