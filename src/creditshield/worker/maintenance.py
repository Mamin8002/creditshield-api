"""Bounded maintenance-only worker loop; never consumes explanation jobs."""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from typing import Literal, Protocol

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from creditshield.adapters.logging import log_event
from creditshield.adapters.persistence.jobs import sweep_explanation_jobs, worker_session

_LOGGER = logging.getLogger("creditshield.worker")
_DEFAULT_INTERVAL_SECONDS = 5.0


class _WorkerDatabase(Protocol):
    _sessions: async_sessionmaker[AsyncSession]

    @property
    def _role(self) -> Literal["api", "worker"]: ...


async def run_worker_maintenance(
    database: _WorkerDatabase,
    stop_event: asyncio.Event,
    *,
    poll_interval_seconds: float = _DEFAULT_INTERVAL_SECONDS,
) -> None:
    """Sweep stale/exhausted jobs at a bounded interval until shutdown.

    Errors are deliberately reduced to a stable safe code; the loop retries after
    the same bounded interval and never falls back to the normal claim function.
    """

    if not 0.5 <= poll_interval_seconds <= 30:
        raise ValueError("maintenance interval must be between 0.5 and 30 seconds")
    if database._role != "worker":
        raise RuntimeError("maintenance loop requires the worker database adapter")

    while not stop_event.is_set():
        try:
            async with worker_session(database) as session:
                counts = await sweep_explanation_jobs(session)
            log_event(
                _LOGGER,
                "worker_maintenance_sweep_completed",
                dead_count=counts.dead,
                superseded_count=counts.superseded,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            log_event(
                _LOGGER,
                "worker_maintenance_sweep_failed",
                error_code="MAINTENANCE_SWEEP_FAILED",
            )

        if not stop_event.is_set():
            with suppress(TimeoutError):
                await asyncio.wait_for(stop_event.wait(), timeout=poll_interval_seconds)
