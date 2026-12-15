"""Bounded, injected-sink dispatcher for privacy-minimized outbox notifications."""

from __future__ import annotations

import asyncio
import inspect
import logging
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal, Protocol
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from creditshield.adapters.logging import log_event
from creditshield.adapters.persistence.outbox import (
    ClaimedOutboxEvent,
    OutboxErrorCode,
    claim_next_outbox_event,
    complete_outbox_event,
)

_LOGGER = logging.getLogger("creditshield.worker.outbox")


@dataclass(frozen=True, slots=True)
class OutboxNotification:
    """The complete public sink contract; deliberately excludes stored payloads."""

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
    occurred_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class OutboxSink(Protocol):
    async def send(self, event: OutboxNotification) -> None:
        """Send only the allowlisted notification metadata."""


class RestoreQuarantineGate(Protocol):
    @property
    def quarantined(self) -> bool:
        """True unless independent restore reconciliation has verified OPEN."""


class OutboxDatabase(Protocol):
    _sessions: async_sessionmaker[AsyncSession]

    async def check(self) -> None: ...


class TransientOutboxFailure(RuntimeError):
    """A sink failure eligible for bounded retry; its message is never logged."""


@dataclass(frozen=True, slots=True)
class DispatchReport:
    claimed: int = 0
    delivered: int = 0
    retried: int = 0
    dead: int = 0
    superseded: int = 0
    skipped_no_sink: bool = False
    stopped_by_quarantine: bool = False
    stopped_by_shutdown: bool = False


def _notification(event: ClaimedOutboxEvent) -> OutboxNotification:
    return OutboxNotification(
        event_type=event.event_type,
        event_id=event.event_id,
        schema_version=event.schema_version,
        organization_id=event.organization_id,
        decision_id=event.decision_id,
        revision_id=event.revision_id,
        result_version=event.result_version,
        review_id=event.review_id,
        event_version=event.event_version,
        outcome=event.outcome,
        occurred_at=event.occurred_at,
    )


def _is_quarantined(quarantine: RestoreQuarantineGate) -> bool:
    """Read the verified gate through a function to avoid stale flow narrowing."""

    return quarantine.quarantined


async def _wait_for_stop(stop_event: asyncio.Event, interval_seconds: float) -> None:
    """Sleep for one bounded poll interval, but wake immediately on shutdown."""

    with suppress(TimeoutError):
        await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)


async def dispatch_outbox_batch(
    database: OutboxDatabase,
    *,
    worker_id: str,
    quarantine: RestoreQuarantineGate,
    sink: OutboxSink | None = None,
    batch_size: int = 10,
    lease_seconds: int = 30,
    send_timeout_seconds: float = 20.0,
    stop_event: asyncio.Event | None = None,
) -> DispatchReport:
    """Dispatch at most ``batch_size`` events; never claims without a sink/open gate.

    The process outer loop must call this only after restore reconciliation. The gate is
    checked here as a second fail-closed barrier and again immediately before each send.
    A process crash leaves a lease to expire; the next claim is fenced by a new token.
    """

    if (
        not isinstance(worker_id, str)
        or not worker_id.strip()
        or len(worker_id) > 120
        or type(batch_size) is not int
        or not 1 <= batch_size <= 100
    ):
        raise ValueError("worker id and batch size 1..100 are required")
    if (
        type(lease_seconds) is not int
        or not 5 <= lease_seconds <= 300
        or not 0 < send_timeout_seconds < lease_seconds
    ):
        raise ValueError("send timeout must be positive and shorter than the lease")
    if sink is None:
        return DispatchReport(skipped_no_sink=True)
    if stop_event is not None and stop_event.is_set():
        return DispatchReport(stopped_by_shutdown=True)
    if _is_quarantined(quarantine):
        return DispatchReport(stopped_by_quarantine=True)

    claimed_count = delivered_count = retried_count = dead_count = superseded_count = 0
    for _ in range(batch_size):
        if stop_event is not None and stop_event.is_set():
            return DispatchReport(
                claimed_count,
                delivered_count,
                retried_count,
                dead_count,
                superseded_count,
                stopped_by_shutdown=True,
            )
        if _is_quarantined(quarantine):
            return DispatchReport(
                claimed_count,
                delivered_count,
                retried_count,
                dead_count,
                superseded_count,
                stopped_by_quarantine=True,
            )
        async with database._sessions() as session, session.begin():
            event = await claim_next_outbox_event(
                session, worker_id=worker_id, lease_seconds=lease_seconds
            )
        if event is None:
            break
        claimed_count += 1

        if stop_event is not None and stop_event.is_set():
            # The claim has committed. Leave the lease untouched so another worker
            # can recover it after expiry; shutdown must not start a fresh send.
            return DispatchReport(
                claimed_count,
                delivered_count,
                retried_count,
                dead_count,
                superseded_count,
                stopped_by_shutdown=True,
            )
        if _is_quarantined(quarantine):
            # Do not acknowledge; lease expiry safely returns this event to the queue.
            return DispatchReport(
                claimed_count,
                delivered_count,
                retried_count,
                dead_count,
                superseded_count,
                stopped_by_quarantine=True,
            )

        try:
            async with asyncio.timeout(send_timeout_seconds):
                await sink.send(_notification(event))
            delivered = True
            error_code: OutboxErrorCode | None = None
        except TimeoutError:
            delivered = False
            error_code = "SINK_TIMEOUT"
        except TransientOutboxFailure:
            delivered = False
            error_code = "SINK_TRANSIENT_FAILURE"
        except Exception:
            # Never serialize exception text: sinks may accidentally include payload/PII.
            delivered = False
            error_code = "SINK_FAILURE"

        if _is_quarantined(quarantine):
            # The receiver may already have accepted the event. Do not ack while
            # quarantined; stable event_id makes the later redelivery deduplicable.
            return DispatchReport(
                claimed_count,
                delivered_count,
                retried_count,
                dead_count,
                superseded_count,
                stopped_by_quarantine=True,
            )

        async with database._sessions() as session, session.begin():
            status = await complete_outbox_event(
                session,
                event=event,
                worker_id=worker_id,
                delivered=delivered,
                error_code=error_code,
            )
        if status == "DELIVERED":
            delivered_count += 1
        elif status == "PENDING":
            retried_count += 1
        elif status == "DEAD":
            dead_count += 1
        else:
            superseded_count += 1

    log_event(
        _LOGGER,
        "outbox_batch_completed",
        dependency="postgresql",
        error_code="OUTBOX_RETRY" if retried_count or dead_count else None,
    )
    return DispatchReport(
        claimed_count,
        delivered_count,
        retried_count,
        dead_count,
        superseded_count,
        stopped_by_shutdown=stop_event is not None and stop_event.is_set(),
    )


async def run_outbox_dispatcher(
    database: OutboxDatabase,
    stop_event: asyncio.Event,
    *,
    worker_id: str,
    quarantine: RestoreQuarantineGate,
    sink: OutboxSink | None,
    service_name: str = "creditshield-worker",
    environment: str = "local",
    poll_interval_seconds: float = 1.0,
    batch_size: int = 10,
    lease_seconds: int = 30,
    send_timeout_seconds: float = 20.0,
    sink_close_timeout_seconds: float = 5.0,
) -> None:
    """Run the durable dispatcher until shutdown, remaining inert without a sink.

    The sink is an explicit dependency: no default sender, endpoint discovery or
    implicit network delivery is performed. A stop signal lets an in-flight send
    finish and be acknowledged, then prevents the next claim. If shutdown arrives
    after a claim but before send, its lease is left for fenced recovery.
    """

    if not isinstance(worker_id, str) or not worker_id.strip() or len(worker_id) > 120:
        raise ValueError("worker_id must contain 1..120 characters")
    if not 0.05 <= poll_interval_seconds <= 30:
        raise ValueError("poll interval must be between 0.05 and 30 seconds")
    if type(batch_size) is not int or not 1 <= batch_size <= 100:
        raise ValueError("batch size must be between 1 and 100")
    if (
        type(lease_seconds) is not int
        or not 5 <= lease_seconds <= 300
        or not 0 < send_timeout_seconds < lease_seconds
    ):
        raise ValueError("send timeout must be positive and shorter than the lease")
    if not 0.05 <= sink_close_timeout_seconds <= 30:
        raise ValueError("sink close timeout must be between 0.05 and 30 seconds")

    try:
        await database.check()
        if sink is None:
            log_event(
                _LOGGER,
                "outbox_dispatcher_standby",
                worker_mode="standby",
                outbox_dispatch_enabled=False,
                reason="sink_unavailable",
                service_name=service_name,
                environment=environment,
            )
            await stop_event.wait()
            log_event(_LOGGER, "outbox_dispatcher_shutdown", worker_mode="standby")
            return

        log_event(
            _LOGGER,
            "outbox_dispatcher_started",
            worker_mode="dispatching",
            outbox_dispatch_enabled=True,
            service_name=service_name,
            environment=environment,
        )
        while not stop_event.is_set():
            if _is_quarantined(quarantine):
                await _wait_for_stop(stop_event, poll_interval_seconds)
                continue

            report = await dispatch_outbox_batch(
                database,
                worker_id=worker_id,
                quarantine=quarantine,
                sink=sink,
                batch_size=batch_size,
                lease_seconds=lease_seconds,
                send_timeout_seconds=send_timeout_seconds,
                stop_event=stop_event,
            )
            if report.stopped_by_shutdown or stop_event.is_set():
                break
            if report.stopped_by_quarantine or report.claimed < batch_size:
                await _wait_for_stop(stop_event, poll_interval_seconds)
        log_event(_LOGGER, "outbox_dispatcher_shutdown", worker_mode="dispatching")
    finally:
        if sink is not None:
            close = getattr(sink, "close", None)
            if not callable(close):
                close = getattr(sink, "aclose", None)
            if callable(close):
                try:
                    result = close()
                    if inspect.isawaitable(result):
                        async with asyncio.timeout(sink_close_timeout_seconds):
                            await result
                except TimeoutError:
                    log_event(
                        _LOGGER,
                        "outbox_sink_close_timed_out",
                        timeout_seconds=sink_close_timeout_seconds,
                    )
                except Exception as exc:
                    log_event(
                        _LOGGER,
                        "outbox_sink_close_failed",
                        error_type=type(exc).__name__,
                    )
