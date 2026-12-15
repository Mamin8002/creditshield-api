from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import uuid4

import pytest
from sqlalchemy.exc import DBAPIError

from creditshield.adapters.persistence.jobs import ClaimedExplanationJob
from creditshield.worker import runtime
from creditshield.worker.runtime import (
    JobExecutionReceipt,
    PermanentJobFailure,
    run_worker,
    run_worker_standby,
)


def _job(token: int = 1) -> ClaimedExplanationJob:
    return ClaimedExplanationJob(uuid4(), uuid4(), uuid4(), uuid4(), token)


def _projection_receipt() -> JobExecutionReceipt:
    return JobExecutionReceipt(
        uuid4(),
        True,
        "local_llm",
        result_kind="client_projection",
        revision_current=True,
        policy_current=True,
        projection_verified=True,
    )


class _Session:
    def __init__(self, database: _Database) -> None:
        self.database = database

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[None]:
        try:
            yield
        finally:
            self.database.claim_transaction_closed = True


class _SessionFactory:
    def __init__(self, database: _Database) -> None:
        self.database = database

    async def __aenter__(self) -> _Session:
        return _Session(self.database)

    async def __aexit__(self, *_args: object) -> None:
        return None

    def __call__(self) -> _SessionFactory:
        return self


class _Database:
    def __init__(self) -> None:
        self.checked = False
        self.claim_transaction_closed = False
        self.processing_rolled_back = False
        self._sessions = _SessionFactory(self)

    async def check(self) -> None:
        self.checked = True

    @asynccontextmanager
    async def worker_transaction(self, *, job_id, worker_id) -> AsyncIterator[object]:
        assert job_id is not None and worker_id
        try:
            yield object()
        except BaseException:
            self.processing_rolled_back = True
            raise


class _RetryStateResult:
    def mappings(self):
        return self

    def one_or_none(self):
        return {"attempts": 5, "max_attempts": 5}


class _RetryStateSession:
    async def execute(self, *_args, **_kwargs):
        return _RetryStateResult()


class _LastAttemptDatabase(_Database):
    @asynccontextmanager
    async def worker_transaction(self, *, job_id, worker_id):
        assert job_id is not None and worker_id
        yield _RetryStateSession()


class _Executor:
    def is_authorized(self) -> bool:
        return True

    def __init__(self, database: _Database, stop: asyncio.Event) -> None:
        self.database = database
        self.stop = stop
        self.calls = 0
        self.closed = False

    async def execute(self, _session, _job) -> JobExecutionReceipt:
        assert self.database.claim_transaction_closed is True
        self.calls += 1
        self.stop.set()
        return _projection_receipt()

    def close(self) -> None:
        self.closed = True


def test_worker_claims_commits_processes_and_completes_authorized_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        database = _Database()
        stop = asyncio.Event()
        job = _job()
        completed: list[ClaimedExplanationJob] = []
        timeout_values: list[float] = []
        original_timeout = runtime.asyncio.timeout

        def recording_timeout(seconds: float):
            timeout_values.append(seconds)
            return original_timeout(seconds)

        monkeypatch.setattr(runtime.asyncio, "timeout", recording_timeout)

        async def claim(_session, *, worker_id, lease_seconds):
            assert worker_id == "worker-a" and lease_seconds == 30
            return job

        async def complete(_session, *, job, worker_id, final_status, error_code=None):
            assert worker_id == "worker-a" and final_status == "DONE"
            completed.append(job)

        monkeypatch.setattr(runtime, "claim_next_explanation_job", claim)
        monkeypatch.setattr(runtime, "complete_explanation_job", complete)
        executor = _Executor(database, stop)
        await run_worker(
            database,
            stop,
            executor=executor,
            worker_id="worker-a",
            poll_interval_seconds=0.05,
            lease_seconds=30,
        )
        assert database.checked
        assert executor.calls == 1
        assert completed == [job]
        assert executor.closed
        assert timeout_values == [25]

    asyncio.run(scenario())


def test_worker_retries_after_database_reclaims_expired_lease(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        database = _Database()
        stop = asyncio.Event()
        first, reclaimed = _job(1), None
        claimed: list[ClaimedExplanationJob] = []
        completed: list[ClaimedExplanationJob] = []

        async def claim(_session, *, worker_id, lease_seconds):
            nonlocal reclaimed
            if not claimed:
                claimed.append(first)
                return first
            if reclaimed is None:
                reclaimed = ClaimedExplanationJob(
                    first.job_id,
                    first.organization_id,
                    first.subject_id,
                    first.integration_id,
                    first.fencing_token + 1,
                )
                claimed.append(reclaimed)
                return reclaimed
            stop.set()
            return None

        async def complete(_session, *, job, worker_id, final_status, error_code=None):
            completed.append(job)

        class FlakyExecutor:
            calls = 0

            def is_authorized(self) -> bool:
                return True

            async def execute(self, _session, _job):
                self.calls += 1
                if self.calls == 1:
                    raise TimeoutError("transient model runtime timeout")
                return _projection_receipt()

        monkeypatch.setattr(runtime, "claim_next_explanation_job", claim)
        monkeypatch.setattr(runtime, "complete_explanation_job", complete)
        executor = FlakyExecutor()
        await run_worker(
            database,
            stop,
            executor=executor,
            worker_id="worker-retry",
            poll_interval_seconds=0.05,
            lease_seconds=30,
        )
        assert executor.calls == 2
        assert database.processing_rolled_back
        assert claimed[1].job_id == first.job_id
        assert claimed[1].fencing_token > first.fencing_token
        assert completed == [claimed[1]]

    asyncio.run(scenario())


def test_worker_marks_explanation_failed_when_last_live_attempt_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        database = _LastAttemptDatabase()
        stop = asyncio.Event()
        job = _job()
        claims = 0
        completed: list[tuple[str, str | None]] = []

        async def claim(_session, **_kwargs):
            nonlocal claims
            claims += 1
            if claims == 1:
                return job
            stop.set()
            return None

        async def complete(_session, **kwargs):
            completed.append((kwargs["final_status"], kwargs.get("error_code")))

        class FailingExecutor:
            def is_authorized(self) -> bool:
                return True

            async def execute(self, _session, _job):
                raise TimeoutError("last attempt timed out")

        monkeypatch.setattr(runtime, "claim_next_explanation_job", claim)
        monkeypatch.setattr(runtime, "complete_explanation_job", complete)
        await run_worker(
            database,
            stop,
            executor=FailingExecutor(),
            worker_id="worker-final-attempt",
            poll_interval_seconds=0.05,
            lease_seconds=30,
        )
        assert completed == [("DEAD", "RETRY_LIMIT_EXCEEDED")]

    asyncio.run(scenario())


def test_worker_terminally_fails_when_trusted_execution_context_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        database = _Database()
        stop = asyncio.Event()
        job = _job()
        claims = 0
        completed: list[tuple[str, str | None]] = []

        async def claim(_session, **_kwargs):
            nonlocal claims
            claims += 1
            if claims == 1:
                return job
            stop.set()
            return None

        async def complete(_session, **kwargs):
            completed.append((kwargs["final_status"], kwargs.get("error_code")))

        class MissingContextExecutor:
            def is_authorized(self) -> bool:
                return True

            async def execute(self, _session, _job):
                raise PermanentJobFailure("TYPED_CONTEXT_UNAVAILABLE")

        monkeypatch.setattr(runtime, "claim_next_explanation_job", claim)
        monkeypatch.setattr(runtime, "complete_explanation_job", complete)
        await run_worker(
            database,
            stop,
            executor=MissingContextExecutor(),
            worker_id="worker-no-context",
            poll_interval_seconds=0.05,
            lease_seconds=30,
        )
        assert completed == [("DEAD", "TYPED_CONTEXT_UNAVAILABLE")]

    asyncio.run(scenario())


def test_worker_cancellation_rolls_back_processing_and_leaves_lease_for_reclaim(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        database = _Database()
        started = asyncio.Event()
        job = _job()

        async def claim(_session, **_kwargs):
            return job

        async def complete(*_args, **_kwargs):
            raise AssertionError("cancelled work must not be completed")

        class WaitingExecutor:
            def is_authorized(self) -> bool:
                return True

            async def execute(self, _session, _job):
                started.set()
                await asyncio.Event().wait()
                return _projection_receipt()

        monkeypatch.setattr(runtime, "claim_next_explanation_job", claim)
        monkeypatch.setattr(runtime, "complete_explanation_job", complete)
        task = asyncio.create_task(
            run_worker(
                database,
                asyncio.Event(),
                executor=WaitingExecutor(),
                worker_id="worker-cancel",
                lease_seconds=30,
            )
        )
        await asyncio.wait_for(started.wait(), timeout=1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert database.claim_transaction_closed
        assert database.processing_rolled_back

    asyncio.run(scenario())


def test_worker_stale_fencing_completion_is_rejected_and_not_retried_as_done(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        database = _Database()
        stop = asyncio.Event()
        job = _job()
        complete_attempts = 0
        claims = 0

        async def claim(_session, **_kwargs):
            nonlocal claims
            claims += 1
            if claims == 1:
                return job
            stop.set()
            return None

        async def complete(*_args, **_kwargs):
            nonlocal complete_attempts
            complete_attempts += 1
            raise DBAPIError.instance(
                "SELECT", {}, RuntimeError("stale worker fencing token"), Exception
            )

        class AuthorizedExecutor:
            def is_authorized(self) -> bool:
                return True

            async def execute(self, _session, _job):
                return _projection_receipt()

        monkeypatch.setattr(runtime, "claim_next_explanation_job", claim)
        monkeypatch.setattr(runtime, "complete_explanation_job", complete)
        await run_worker(
            database,
            stop,
            executor=AuthorizedExecutor(),
            worker_id="worker-stale",
            poll_interval_seconds=0.05,
            lease_seconds=30,
        )
        assert complete_attempts == 1
        assert database.processing_rolled_back

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "receipt",
    [
        JobExecutionReceipt(uuid4(), False, "local_llm"),
        JobExecutionReceipt(uuid4(), True, "template"),  # type: ignore[arg-type]
        JobExecutionReceipt(uuid4(), True, "local_llm"),
        JobExecutionReceipt(
            uuid4(), True, "local_llm", result_kind="client_projection", revision_current=True
        ),
    ],
)
def test_worker_never_marks_template_or_unpersisted_output_done(
    monkeypatch: pytest.MonkeyPatch, receipt: JobExecutionReceipt
) -> None:
    async def scenario() -> None:
        database = _Database()
        stop = asyncio.Event()
        job = _job()
        claims = 0
        completions: list[tuple[str, str | None]] = []

        async def claim(_session, **_kwargs):
            nonlocal claims
            claims += 1
            if claims == 1:
                return job
            stop.set()
            return None

        async def complete(*_args, **_kwargs):
            completions.append((_kwargs["final_status"], _kwargs.get("error_code")))

        class InvalidOutputExecutor:
            def is_authorized(self) -> bool:
                return True

            async def execute(self, _session, _job):
                return receipt

        monkeypatch.setattr(runtime, "claim_next_explanation_job", claim)
        monkeypatch.setattr(runtime, "complete_explanation_job", complete)
        await run_worker(
            database,
            stop,
            executor=InvalidOutputExecutor(),
            worker_id="worker-invalid-output",
            poll_interval_seconds=0.05,
            lease_seconds=30,
        )
        assert completions == [("DEAD", "TYPED_RESULT_UNAVAILABLE")]
        assert not database.processing_rolled_back

    asyncio.run(scenario())


def test_worker_without_authorized_executor_never_claims_jobs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        database = _Database()
        stop = asyncio.Event()
        stop.set()

        async def forbidden_claim(*_args, **_kwargs):
            raise AssertionError("worker without executor must not claim")

        monkeypatch.setattr(runtime, "claim_next_explanation_job", forbidden_claim)
        await run_worker(database, stop, executor=None, worker_id="worker-no-executor")
        assert database.checked

        class UnauthorizedExecutor:
            closed = False

            def is_authorized(self) -> bool:
                return False

            async def execute(self, _session, _job):
                raise AssertionError("unauthorized executor must not run")

            def close(self) -> None:
                self.closed = True

        unauthorized = UnauthorizedExecutor()
        await run_worker(database, stop, executor=unauthorized, worker_id="worker-unauthorized")
        assert unauthorized.closed

    asyncio.run(scenario())


def test_worker_polls_at_bounded_interval_and_stops_cleanly_when_idle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        database = _Database()
        stop = asyncio.Event()
        polls = 0

        async def claim(_session, **_kwargs):
            nonlocal polls
            polls += 1
            if polls == 3:
                stop.set()
            return None

        class AuthorizedExecutor:
            def is_authorized(self) -> bool:
                return True

            async def execute(self, _session, _job):
                raise AssertionError("no job was claimed")

        monkeypatch.setattr(runtime, "claim_next_explanation_job", claim)
        await run_worker(
            database,
            stop,
            executor=AuthorizedExecutor(),
            worker_id="worker-idle",
            poll_interval_seconds=0.05,
            lease_seconds=30,
        )
        assert polls == 3

    asyncio.run(scenario())


def test_worker_gracefully_stops_from_standby() -> None:
    async def scenario() -> None:
        database = _Database()
        stop = asyncio.Event()
        stop.set()
        await run_worker_standby(database, stop)
        assert database.checked

    asyncio.run(scenario())


def test_worker_rejects_worker_identity_longer_than_database_contract() -> None:
    async def scenario() -> None:
        database = _Database()
        with pytest.raises(ValueError, match="worker_id"):
            await run_worker(
                database,
                asyncio.Event(),
                executor=None,
                worker_id="w" * 121,
            )
        assert not database.checked

    asyncio.run(scenario())


def test_worker_bounds_async_executor_cleanup_during_shutdown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        monkeypatch.setattr(runtime, "_EXECUTOR_CLOSE_TIMEOUT_SECONDS", 0.01)
        database = _Database()
        stop = asyncio.Event()
        stop.set()

        class SlowClosingExecutor:
            close_started = False

            def is_authorized(self) -> bool:
                return False

            async def execute(self, _session, _job):
                raise AssertionError("standby executor must not execute jobs")

            async def close(self) -> None:
                self.close_started = True
                await asyncio.Event().wait()

        executor = SlowClosingExecutor()
        await asyncio.wait_for(
            run_worker(
                database,
                stop,
                executor=executor,
                worker_id="worker-slow-close",
            ),
            timeout=1,
        )
        assert executor.close_started

    asyncio.run(scenario())
