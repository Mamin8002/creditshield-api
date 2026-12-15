"""Least-privilege PostgreSQL gateway for durable outbox dispatch."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal, cast
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

OutboxErrorCode = Literal["SINK_TRANSIENT_FAILURE", "SINK_FAILURE", "SINK_TIMEOUT"]


@dataclass(frozen=True, slots=True)
class ClaimedOutboxEvent:
    """Allowlisted notification metadata; the stored JSON payload is never returned."""

    event_type: Literal["explanation.ready", "review.created"]
    event_id: UUID
    schema_version: str
    organization_id: UUID
    decision_id: UUID
    revision_id: UUID
    result_version: int | None
    review_id: UUID | None
    event_version: int
    outcome: Literal["READY", "CREATED"]
    fencing_token: int
    occurred_at: datetime = field(default_factory=lambda: datetime.now(UTC))


async def claim_next_outbox_event(
    session: AsyncSession, *, worker_id: str, lease_seconds: int = 30
) -> ClaimedOutboxEvent | None:
    """Claim one current ready notification; caller commits before sending."""

    if (
        not isinstance(worker_id, str)
        or not worker_id.strip()
        or len(worker_id) > 120
        or type(lease_seconds) is not int
        or not 5 <= lease_seconds <= 300
    ):
        raise ValueError("worker id and lease between 5 and 300 seconds are required")
    await session.execute(text("SET LOCAL ROLE creditshield_worker"))
    row = (
        (
            await session.execute(
                text(
                    "SELECT event_id, event_type, schema_version, organization_id, decision_id, "
                    "revision_id, result_version, review_id, event_version, outcome, fencing_token "
                    "FROM creditshield.claim_next_outbox_event(:worker_id, :lease_seconds)"
                ),
                {"worker_id": worker_id, "lease_seconds": lease_seconds},
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return None
    occurred_at = await session.scalar(
        text(
            "SELECT creditshield.get_claimed_outbox_event_created_at("
            ":event_id, :worker_id, :fencing_token)"
        ),
        {
            "event_id": row["event_id"],
            "worker_id": worker_id,
            "fencing_token": row["fencing_token"],
        },
    )
    if not isinstance(occurred_at, datetime) or occurred_at.tzinfo is None:
        raise RuntimeError("database returned an invalid outbox event timestamp")
    return ClaimedOutboxEvent(
        event_type=row["event_type"],
        event_id=row["event_id"],
        schema_version=row["schema_version"],
        organization_id=row["organization_id"],
        decision_id=row["decision_id"],
        revision_id=row["revision_id"],
        result_version=row["result_version"],
        review_id=row["review_id"],
        event_version=row["event_version"],
        outcome=row["outcome"],
        fencing_token=row["fencing_token"],
        occurred_at=occurred_at.astimezone(UTC),
    )


async def complete_outbox_event(
    session: AsyncSession,
    *,
    event: ClaimedOutboxEvent,
    worker_id: str,
    delivered: bool,
    error_code: OutboxErrorCode | None = None,
) -> Literal["DELIVERED", "PENDING", "DEAD", "SUPERSEDED"]:
    """Acknowledge/retry only the current lease and fencing token."""

    if not isinstance(worker_id, str) or not worker_id.strip() or len(worker_id) > 120:
        raise ValueError("worker id is required")
    if type(delivered) is not bool:
        raise ValueError("delivered must be a boolean")
    if not isinstance(event.event_id, UUID) or type(event.fencing_token) is not int:
        raise ValueError("outbox event identity is invalid")
    if event.fencing_token < 1:
        raise ValueError("outbox fencing token must be positive")
    if delivered and error_code is not None:
        raise ValueError("a successful delivery cannot include an error code")
    if not delivered and error_code not in (
        "SINK_TRANSIENT_FAILURE",
        "SINK_FAILURE",
        "SINK_TIMEOUT",
    ):
        raise ValueError("a failed delivery requires an allowed stable error code")
    await session.execute(text("SET LOCAL ROLE creditshield_worker"))
    status = await session.scalar(
        text(
            "SELECT creditshield.complete_outbox_event("
            ":event_id, :worker_id, :fencing_token, :delivered, :error_code)"
        ),
        {
            "event_id": event.event_id,
            "worker_id": worker_id,
            "fencing_token": event.fencing_token,
            "delivered": delivered,
            "error_code": error_code,
        },
    )
    if status not in {"DELIVERED", "PENDING", "DEAD", "SUPERSEDED"}:
        raise RuntimeError("database returned an unknown outbox state")
    return cast(Literal["DELIVERED", "PENDING", "DEAD", "SUPERSEDED"], status)
