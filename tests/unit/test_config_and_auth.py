"""Unit tests for Neon DATABASE_URL normalization and trigger bearer token auth."""

from pathlib import Path

from fastapi.testclient import TestClient

from curriculum_driven.config import Settings
from curriculum_driven.infrastructure.db.session import (
    create_db_engine,
    create_session_factory,
    init_db,
)
from curriculum_driven.infrastructure.scheduler import DailyPipelineScheduler
from curriculum_driven.main import AppContainer, create_app


def test_neon_postgres_url_normalized_to_psycopg() -> None:
    cfg1 = Settings(
        database_url="postgres://user:pass@ep-cool.us-east-2.aws.neon.tech/neondb?sslmode=require"
    )
    cfg2 = Settings(
        database_url="postgresql://user:pass@ep-cool-pooler.us-east-2.aws.neon.tech/neondb?sslmode=require",
        database_url_unpooled="postgresql://user:pass@ep-cool.us-east-2.aws.neon.tech/neondb?sslmode=require",
    )
    assert cfg1.database_url.startswith("postgresql+psycopg://")
    assert cfg2.database_url.startswith("postgresql+psycopg://")
    assert cfg2.database_url_unpooled.startswith("postgresql+psycopg://")
    assert "-pooler" not in cfg2.effective_migration_url


def test_pipeline_trigger_requires_bearer_token_when_configured(tmp_path: Path) -> None:
    cfg = Settings(
        database_url=f"sqlite+pysqlite:///{tmp_path / 'auth.db'}",
        pipeline_trigger_token="super-secret-token",
        scheduler_enabled=False,
    )
    engine = create_db_engine(cfg.database_url)
    init_db(engine)
    session_factory = create_session_factory(engine)

    class _DummyPipeline:
        def run(self, trigger_type: str = "manual"):
            raise RuntimeError("already running")

    app = create_app(
        AppContainer(
            settings=cfg,
            engine=engine,
            session_factory=session_factory,
            pipeline=_DummyPipeline(),  # type: ignore[arg-type]
            scheduler=DailyPipelineScheduler(cfg, lambda: None),
        )
    )
    with TestClient(app) as client:
        unauth = client.post("/pipeline/run")
        assert unauth.status_code == 401

        bad = client.post("/pipeline/run", headers={"Authorization": "Bearer wrong"})
        assert bad.status_code == 401

        ok_auth = client.post(
            "/pipeline/run", headers={"Authorization": "Bearer super-secret-token"}
        )
        assert ok_auth.status_code == 409  # Passed auth, hit dummy RuntimeError

    engine.dispose()
