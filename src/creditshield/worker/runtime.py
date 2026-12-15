"""Bounded PostgreSQL explanation-job worker lifecycle."""

from __future__ import annotations

import asyncio
import inspect
import logging
from contextlib import AbstractAsyncContextManager, suppress
from dataclasses import dataclass
from typing import Literal, Protocol
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from creditshield.adapters.logging import log_event
from creditshield.adapters.persistence.jobs import (
    ClaimedExplanationJob,
    claim_next_explanation_job,
    complete_explanation_job,
)

_LOGGER = logging.getLogger("creditshield.worker")
_LEASE_COMPLETION_MARGIN_SECONDS = 5
_EXECUTOR_CLOSE_TIMEOUT_SECONDS = 5.0


class PermanentJobFailure(RuntimeError):
    """A job cannot succeed with the currently persisted trusted inputs."""

    def __init__(
        self,
        error_code: Literal["TYPED_CONTEXT_UNAVAILABLE", "PROMPT_BUDGET_EXCEEDED"],
    ) -> None:
        super().__init__(error_code)
        self.error_code = error_code


@dataclass(frozen=True, slots=True)
class JobExecutionReceipt:
    """Proof returned after persisting a current, typed client projection."""

    output_id: UUID
    output_persisted: bool
    source: Literal["local_llm", "deterministic_core"]
    result_kind: Literal["client_projection", "intent_plan"] = "intent_plan"
    revision_current: bool = False
    policy_current: bool = False
    projection_verified: bool = False


class JobExecutor(Protocol):
    def is_authorized(self) -> bool: ...

    async def execute(
        self, session: AsyncSession, job: ClaimedExplanationJob
    ) -> JobExecutionReceipt:
        """Persist a typed result validated against current revision and policy."""


class WorkerDatabase(Protocol):
    _sessions: async_sessionmaker[AsyncSession]

    async def check(self) -> None: ...

    def worker_transaction(
        self, *, job_id: UUID, worker_id: str
    ) -> AbstractAsyncContextManager[AsyncSession]: ...


async def _claim(
    database: WorkerDatabase, *, worker_id: str, lease_seconds: int
) -> ClaimedExplanationJob | None:
    # The claim function uses SET LOCAL ROLE and SKIP LOCKED. Commit the lease before
    # running user code so a crash cannot roll the claim back with the processing tx.
    async with database._sessions() as session, session.begin():
        return await claim_next_explanation_job(
            session, worker_id=worker_id, lease_seconds=lease_seconds
        )


async def _complete_if_retry_budget_exhausted(
    database: WorkerDatabase,
    job: ClaimedExplanationJob,
    *,
    worker_id: str,
) -> bool:
    """Fail the explanation on the last live attempt; stale leases cannot do so."""

    async with database.worker_transaction(job_id=job.job_id, worker_id=worker_id) as session:
        row = (
            (
                await session.execute(
                    text(
                        "SELECT attempts, max_attempts FROM creditshield.explanation_jobs "
                        "WHERE id=:job_id AND status='RUNNING' AND locked_by=:worker_id "
                        "AND fencing_token=:fencing_token AND locked_until > now()"
                    ),
                    {
                        "job_id": job.job_id,
                        "worker_id": worker_id,
                        "fencing_token": job.fencing_token,
                    },
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None or row["attempts"] < row["max_attempts"]:
            return False
        await complete_explanation_job(
            session,
            job=job,
            worker_id=worker_id,
            final_status="DEAD",
            error_code="RETRY_LIMIT_EXCEEDED",
        )
        return True


async def _process(
    database: WorkerDatabase,
    executor: JobExecutor,
    job: ClaimedExplanationJob,
    *,
    worker_id: str,
    lease_seconds: int,
) -> bool:
    """Run within the verified job scope; return True only after fenced completion."""

    try:
        # There is no lease-renewal primitive. Leave time for fenced completion
        # after bounded execution, otherwise a second worker could reclaim the job.
        async with asyncio.timeout(max(1, lease_seconds - _LEASE_COMPLETION_MARGIN_SECONDS)):
            async with database.worker_transaction(
                job_id=job.job_id, worker_id=worker_id
            ) as session:
                if not executor.is_authorized():
                    raise PermissionError("authorized executor was revoked before execution")
                receipt = await executor.execute(session, job)
                if (
                    not isinstance(receipt, JobExecutionReceipt)
                    or receipt.output_persisted is not True
                    or receipt.source not in {"local_llm", "deterministic_core"}
                    or not isinstance(receipt.output_id, UUID)
                    or receipt.result_kind != "client_projection"
                    or receipt.revision_current is not True
                    or receipt.policy_current is not True
                    or receipt.projection_verified is not True
                ):
                    # The database completion function maps DEAD to a neutral FAILED
                    # explanation. An intent plan or template alone is not a projection.
                    await complete_explanation_job(
                        session,
                        job=job,
                        worker_id=worker_id,
                        final_status="DEAD",
                        error_code="TYPED_RESULT_UNAVAILABLE",
                    )
                    log_event(
                        _LOGGER,
                        "worker_job_failed",
                        job_id=str(job.job_id),
                        fencing_token=job.fencing_token,
                        error_code="TYPED_RESULT_UNAVAILABLE",
                    )
                    return False
                await complete_explanation_job(
                    session,
                    job=job,
                    worker_id=worker_id,
                    final_status="DONE",
                )
        log_event(
            _LOGGER,
            "worker_job_completed",
            job_id=str(job.job_id),
            fencing_token=job.fencing_token,
        )
        return True
    except asyncio.CancelledError:
        # The processing transaction rolls back. The committed lease expires and the
        # PostgreSQL claim function makes the job eligible for a fenced retry.
        raise
    except PermanentJobFailure as exc:
        try:
            async with database.worker_transaction(
                job_id=job.job_id, worker_id=worker_id
            ) as session:
                await complete_explanation_job(
                    session,
                    job=job,
                    worker_id=worker_id,
                    final_status="DEAD",
                    error_code=exc.error_code,
                )
        except Exception as completion_error:
            log_event(
                _LOGGER,
                "worker_terminal_failure_deferred",
                job_id=str(job.job_id),
                fencing_token=job.fencing_token,
                error_type=type(completion_error).__name__,
            )
            return False
        log_event(
            _LOGGER,
            "worker_job_failed",
            job_id=str(job.job_id),
            fencing_token=job.fencing_token,
            error_code=exc.error_code,
        )
        return False
    except Exception as exc:
        # A failed non-final attempt is retried by PostgreSQL after lease expiry.
        # On the last still-live attempt, complete DEAD so the explanation also
        # becomes FAILED. A stale/reclaimed lease cannot pass the worker scope check.
        try:
            exhausted = await _complete_if_retry_budget_exhausted(
                database, job, worker_id=worker_id
            )
        except Exception as completion_error:
            exhausted = False
            log_event(
                _LOGGER,
                "worker_retry_state_unavailable",
                job_id=str(job.job_id),
                fencing_token=job.fencing_token,
                error_type=type(completion_error).__name__,
            )
        log_event(
            _LOGGER,
            "worker_job_failed" if exhausted else "worker_job_deferred",
            job_id=str(job.job_id),
            fencing_token=job.fencing_token,
            error_type=type(exc).__name__,
            error_code="RETRY_LIMIT_EXCEEDED" if exhausted else None,
        )
        return exhausted


async def run_worker(
    database: WorkerDatabase,
    stop_event: asyncio.Event,
    *,
    executor: JobExecutor | None,
    worker_id: str,
    service_name: str = "creditshield-worker",
    environment: str = "local",
    poll_interval_seconds: float = 1.0,
    lease_seconds: int = 60,
) -> None:
    """Poll and process jobs until shutdown, failing closed without an executor."""

    if not worker_id or len(worker_id) > 120:
        raise ValueError("worker_id must contain 1..120 characters")
    if not 0.05 <= poll_interval_seconds <= 30:
        raise ValueError("poll interval must be between 0.05 and 30 seconds")
    if not 5 <= lease_seconds <= 300:
        raise ValueError("lease must be between 5 and 300 seconds")

    try:
        await database.check()
        if executor is None or not executor.is_authorized():
            log_event(
                _LOGGER,
                "worker_standby",
                worker_mode="standby",
                work_consumption_enabled=False,
                reason="authorized_executor_unavailable",
                service_name=service_name,
                environment=environment,
            )
            await stop_event.wait()
            log_event(_LOGGER, "worker_shutdown", worker_mode="standby")
            return

        log_event(
            _LOGGER,
            "worker_started",
            worker_mode="polling",
            work_consumption_enabled=True,
            service_name=service_name,
            environment=environment,
        )
        while not stop_event.is_set():
            if not executor.is_authorized():
                log_event(
                    _LOGGER,
                    "worker_standby",
                    worker_mode="standby",
                    work_consumption_enabled=False,
                    reason="authorized_executor_revoked",
                )
                break
            job = await _claim(database, worker_id=worker_id, lease_seconds=lease_seconds)
            if stop_event.is_set():
                # A claim committed concurrently with shutdown is safely recovered by
                # lease expiry; do not begin fresh work after the shutdown signal.
                break
            if job is None:
                with suppress(TimeoutError):
                    await asyncio.wait_for(stop_event.wait(), timeout=poll_interval_seconds)
                continue
            await _process(
                database,
                executor,
                job,
                worker_id=worker_id,
                lease_seconds=lease_seconds,
            )

        log_event(_LOGGER, "worker_shutdown", worker_mode="polling")
    finally:
        if executor is not None:
            close = getattr(executor, "close", None)
            if callable(close):
                try:
                    result = close()
                    if inspect.isawaitable(result):
                        async with asyncio.timeout(_EXECUTOR_CLOSE_TIMEOUT_SECONDS):
                            await result
                except TimeoutError:
                    log_event(
                        _LOGGER,
                        "worker_executor_close_timed_out",
                        timeout_seconds=_EXECUTOR_CLOSE_TIMEOUT_SECONDS,
                    )
                except Exception as exc:
                    log_event(
                        _LOGGER,
                        "worker_executor_close_failed",
                        error_type=type(exc).__name__,
                    )


# Kept for callers from the initial standby stage; the executable worker now uses
# run_worker and supplies no executor until an authorized implementation is wired.
async def run_worker_standby(
    database: WorkerDatabase,
    stop_event: asyncio.Event,
    *,
    service_name: str = "creditshield-worker",
    environment: str = "local",
) -> None:
    await run_worker(
        database,
        stop_event,
        executor=None,
        worker_id="standby",
        service_name=service_name,
        environment=environment,
    )
