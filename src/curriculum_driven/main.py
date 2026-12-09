"""Application entrypoint: FastAPI app, dependency container, and CLI runner."""

from __future__ import annotations

import argparse
from contextlib import asynccontextmanager
from dataclasses import dataclass

from fastapi import FastAPI
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from curriculum_driven.api.routes import router
from curriculum_driven.application.pipeline import CurriculumPipeline
from curriculum_driven.application.ports import JobSearchClient
from curriculum_driven.config import Settings, get_settings
from curriculum_driven.infrastructure.db.session import (
    create_db_engine,
    create_session_factory,
    init_db,
)
from curriculum_driven.infrastructure.external.llm_client import GeminiWithGroqFallbackLLMClient
from curriculum_driven.infrastructure.external.serpapi_client import SerpAPIGoogleJobsClient
from curriculum_driven.infrastructure.external.serper_client import SerperJobsClient
from curriculum_driven.infrastructure.logging import configure_logging, get_logger
from curriculum_driven.infrastructure.rendering.pdf_renderer import PlaywrightPDFRenderer
from curriculum_driven.infrastructure.scheduler import DailyPipelineScheduler

logger = get_logger(__name__)


@dataclass
class AppContainer:
    """Runtime container holding wired application dependencies."""

    settings: Settings
    engine: Engine
    session_factory: sessionmaker[Session]
    pipeline: CurriculumPipeline
    scheduler: DailyPipelineScheduler


def build_container(settings: Settings | None = None) -> AppContainer:
    """Wire settings, database, external clients, renderer, pipeline, and scheduler."""
    cfg = settings or get_settings()
    configure_logging(cfg.log_level)

    engine = create_db_engine(cfg.database_url)
    session_factory = create_session_factory(engine)

    search_client: JobSearchClient = (
        SerperJobsClient(cfg)
        if cfg.search_provider == "serper"
        else SerpAPIGoogleJobsClient(cfg)
    )
    llm_client = GeminiWithGroqFallbackLLMClient(cfg)
    pdf_renderer = PlaywrightPDFRenderer(cfg)

    pipeline = CurriculumPipeline(
        settings=cfg,
        session_factory=session_factory,
        job_search_client=search_client,
        llm_client=llm_client,
        pdf_renderer=pdf_renderer,
    )

    scheduler = DailyPipelineScheduler(
        settings=cfg,
        job_callable=lambda: pipeline.run(trigger_type="scheduled"),
    )

    return AppContainer(
        settings=cfg,
        engine=engine,
        session_factory=session_factory,
        pipeline=pipeline,
        scheduler=scheduler,
    )


def create_app(container: AppContainer | None = None) -> FastAPI:
    """Create the FastAPI application with lifespan management."""

    @asynccontextmanager
    async def lifespan(fastapi_app: FastAPI):
        runtime = container or build_container()
        init_db(runtime.engine)
        runtime.scheduler.start()
        fastapi_app.state.container = runtime
        try:
            yield
        finally:
            runtime.scheduler.shutdown()
            runtime.engine.dispose()

    app = FastAPI(
        title="CurriculumDriven",
        description="Automated daily job matching and factual PDF resume tailoring",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.include_router(router)
    return app


app = create_app()


def cli() -> None:
    """CLI entrypoint for running one pipeline pass directly."""
    parser = argparse.ArgumentParser(description="CurriculumDriven CLI")
    parser.add_argument("command", choices=["run-once"], help="Command to execute")
    args = parser.parse_args()

    if args.command == "run-once":
        runtime = build_container()
        init_db(runtime.engine)
        summary = runtime.pipeline.run(trigger_type="cli")
        print(summary.model_dump_json(indent=2))


if __name__ == "__main__":
    cli()
