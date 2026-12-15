"""Fenced background-job and maintenance persistence helpers."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Literal, Protocol
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


@dataclass(frozen=True, slots=True)
class ExplanationJobSweepCounts:
    """Aggregate-only result of the worker maintenance sweep."""

    dead: int
    superseded: int


class _WorkerSessionProvider(Protocol):
    """Internal adapter contract for opening a worker database transaction."""

    @property
    def _role(self) -> Literal["api", "worker"]: ...

    _sessions: async_sessionmaker[AsyncSession]


@asynccontextmanager
async def worker_session(database: _WorkerSessionProvider) -> AsyncIterator[AsyncSession]:
    """Open a worker transaction through the database adapter's session factory.

    This is the sole internal bridge to the adapter-owned session factory; worker
    loops must not create engines, resolve credentials, or duplicate DB settings.
    """

    if database._role != "worker":
        raise RuntimeError("worker session requires the worker database adapter")
    async with database._sessions() as session, session.begin():
        yield session


@dataclass(frozen=True, slots=True)
class ClaimedExplanationJob:
    job_id: UUID
    organization_id: UUID
    subject_id: UUID
    integration_id: UUID
    fencing_token: int


async def claim_next_explanation_job(
    session: AsyncSession, *, worker_id: str, lease_seconds: int = 60
) -> ClaimedExplanationJob | None:
    """Claim one job with SKIP LOCKED; the caller commits before processing it."""

    if not worker_id or not 5 <= lease_seconds <= 300:
        raise ValueError("worker id and lease between 5 and 300 seconds are required")
    await session.execute(text("SET LOCAL ROLE creditshield_worker"))
    row = (
        (
            await session.execute(
                text(
                    "SELECT job_id, organization_id, subject_id, integration_id, fencing_token "
                    "FROM creditshield.claim_next_explanation_job(:worker_id, :lease_seconds)"
                ),
                {"worker_id": worker_id, "lease_seconds": lease_seconds},
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return None
    return ClaimedExplanationJob(
        job_id=row["job_id"],
        organization_id=row["organization_id"],
        subject_id=row["subject_id"],
        integration_id=row["integration_id"],
        fencing_token=row["fencing_token"],
    )


async def complete_explanation_job(
    session: AsyncSession,
    *,
    job: ClaimedExplanationJob,
    worker_id: str,
    final_status: Literal["DONE", "DEAD"],
    error_code: str | None = None,
) -> None:
    """Complete only the current lease; PostgreSQL rejects stale fencing tokens."""

    await session.execute(
        text(
            "SELECT creditshield.complete_explanation_job("
            ":job_id, :worker_id, :fencing_token, :final_status, :error_code)"
        ),
        {
            "job_id": job.job_id,
            "worker_id": worker_id,
            "fencing_token": job.fencing_token,
            "final_status": final_status,
            "error_code": error_code,
        },
    )


async def sweep_explanation_jobs(session: AsyncSession) -> ExplanationJobSweepCounts:
    """Run only the maintenance SQL function; it never claims or leases jobs."""

    await session.execute(text("SET LOCAL ROLE creditshield_worker"))
    row = (
        (
            await session.execute(
                text(
                    "SELECT dead_count, superseded_count FROM creditshield.sweep_explanation_jobs()"
                )
            )
        )
        .mappings()
        .one()
    )
    return ExplanationJobSweepCounts(
        dead=int(row["dead_count"]), superseded=int(row["superseded_count"])
    )
