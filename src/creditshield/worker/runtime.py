"""P1 worker process lifecycle; it deliberately does not claim or fake jobs."""

import asyncio
import logging

from creditshield.adapters.logging import log_event
from creditshield.application.ports import DatabaseHealthPort


async def run_worker_standby(
    database: DatabaseHealthPort,
    stop_event: asyncio.Event,
    *,
    service_name: str = "creditshield-worker",
    environment: str = "local",
) -> None:
    """Verify PostgreSQL and remain in explicit standby until graceful shutdown."""

    await database.check()
    logger = logging.getLogger("creditshield.worker")
    log_event(
        logger,
        "worker_standby",
        worker_mode="standby",
        work_consumption_enabled=False,
        dependency="postgresql",
        service_name=service_name,
        environment=environment,
    )
    await stop_event.wait()
    log_event(logger, "worker_shutdown", worker_mode="standby")
