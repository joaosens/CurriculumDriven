"""Daily 08:00 America/Sao_Paulo scheduler powered by APScheduler."""

from __future__ import annotations

from collections.abc import Callable
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from curriculum_driven.config import Settings
from curriculum_driven.infrastructure.logging import get_logger

logger = get_logger(__name__)


class DailyPipelineScheduler:
    """Wraps APScheduler BackgroundScheduler for the daily 08:00 job."""

    def __init__(self, settings: Settings, job_callable: Callable[[], None]) -> None:
        self._settings = settings
        self._tz = ZoneInfo(settings.scheduler_timezone)
        self._scheduler = BackgroundScheduler(timezone=self._tz)
        self._job_callable = job_callable
        self._job_id = "daily_curriculum_pipeline"

    def start(self) -> None:
        if not self._settings.scheduler_enabled:
            logger.info("scheduler_disabled")
            return

        trigger = CronTrigger(
            hour=self._settings.scheduler_hour,
            minute=self._settings.scheduler_minute,
            timezone=self._tz,
        )
        self._scheduler.add_job(
            self._job_callable,
            trigger=trigger,
            id=self._job_id,
            replace_existing=True,
            coalesce=True,
            max_instances=1,
            misfire_grace_time=3600,
        )
        self._scheduler.start()
        logger.info(
            "scheduler_started",
            hour=self._settings.scheduler_hour,
            minute=self._settings.scheduler_minute,
            timezone=self._settings.scheduler_timezone,
            next_run=str(self.next_run_time),
        )

    def shutdown(self) -> None:
        if self._scheduler.running:
            self._scheduler.shutdown(wait=False)
            logger.info("scheduler_stopped")

    @property
    def next_run_time(self) -> str | None:
        if not self._scheduler.running:
            return None
        job = self._scheduler.get_job(self._job_id)
        return job.next_run_time.isoformat() if job and job.next_run_time else None
