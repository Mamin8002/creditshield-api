"""Fenced background-job claiming and completion helpers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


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
