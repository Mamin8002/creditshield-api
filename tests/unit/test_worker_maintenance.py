"""Unit tests for the worker's non-claiming maintenance loop and adapter."""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from creditshield.adapters.persistence import jobs
from creditshield.adapters.persistence.jobs import sweep_explanation_jobs
from creditshield.worker import maintenance


def test_sweep_adapter_sets_worker_role_and_calls_only_maintenance_function() -> None:
    result = SimpleNamespace(
        mappings=lambda: SimpleNamespace(one=lambda: {"dead_count": 2, "superseded_count": 3})
    )
    session = SimpleNamespace(execute=AsyncMock(side_effect=[None, result]))

    counts = asyncio.run(sweep_explanation_jobs(session))  # type: ignore[arg-type]

    assert counts.dead == 2
    assert counts.superseded == 3
    statements = [str(call.args[0]) for call in session.execute.await_args_list]
    assert statements == [
        "SET LOCAL ROLE creditshield_worker",
        "SELECT dead_count, superseded_count FROM creditshield.sweep_explanation_jobs()",
    ]
    assert "claim_next_explanation_job" not in " ".join(statements)


def test_maintenance_stops_after_stop_event(monkeypatch: pytest.MonkeyPatch) -> None:
    stop = asyncio.Event()
    calls = 0

    @asynccontextmanager
    async def session(_database):
        yield object()

    async def sweep(_session):
        nonlocal calls
        calls += 1
        stop.set()
        return jobs.ExplanationJobSweepCounts(dead=0, superseded=0)

    monkeypatch.setattr(maintenance, "worker_session", session)
    monkeypatch.setattr(maintenance, "sweep_explanation_jobs", sweep)

    asyncio.run(
        maintenance.run_worker_maintenance(
            SimpleNamespace(_role="worker"), stop, poll_interval_seconds=0.5
        )
    )
    assert calls == 1


def test_maintenance_retries_errors_after_bounded_interval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stop = asyncio.Event()
    calls = 0
    timestamps: list[float] = []

    @asynccontextmanager
    async def session(_database):
        yield object()

    async def sweep(_session):
        nonlocal calls
        calls += 1
        timestamps.append(time.monotonic())
        if calls == 1:
            raise RuntimeError("private database detail")
        stop.set()
        return jobs.ExplanationJobSweepCounts(dead=0, superseded=0)

    monkeypatch.setattr(maintenance, "worker_session", session)
    monkeypatch.setattr(maintenance, "sweep_explanation_jobs", sweep)

    asyncio.run(
        maintenance.run_worker_maintenance(
            SimpleNamespace(_role="worker"), stop, poll_interval_seconds=0.5
        )
    )
    assert calls == 2
    assert timestamps[1] - timestamps[0] >= 0.45


@pytest.mark.parametrize("interval", [0.0, 0.49, 30.01])
def test_maintenance_rejects_unbounded_interval(interval: float) -> None:
    with pytest.raises(ValueError, match="maintenance interval"):
        asyncio.run(
            maintenance.run_worker_maintenance(
                SimpleNamespace(_role="worker"),
                asyncio.Event(),
                poll_interval_seconds=interval,
            )
        )


def test_maintenance_requires_worker_database_role() -> None:
    with pytest.raises(RuntimeError, match="worker database adapter"):
        asyncio.run(
            maintenance.run_worker_maintenance(SimpleNamespace(_role="api"), asyncio.Event())
        )
