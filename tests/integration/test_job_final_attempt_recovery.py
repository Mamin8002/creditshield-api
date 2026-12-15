"""PostgreSQL regression tests for atomic final-attempt crash recovery."""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from creditshield.adapters.persistence.jobs import claim_next_explanation_job
from creditshield.adapters.persistence.models import (
    Decision,
    DecisionContext,
    DecisionRevision,
    Explanation,
    ExplanationJob,
    Integration,
    Organization,
    Subject,
)


def _url(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.skip(f"{name} is required for PostgreSQL job recovery tests")
    return value


@pytest.mark.postgres
def test_exhausted_job_recovery_is_atomic_fenced_and_replay_safe() -> None:
    _url("CREDITSHIELD_TEST_DATABASE_URL")
    worker_url = _url("CREDITSHIELD_WORKER_TEST_DATABASE_URL")
    migration_url = _url("CREDITSHIELD_MIGRATION_DATABASE_URL")

    async def scenario() -> None:
        worker_engine = create_async_engine(worker_url, pool_size=4, max_overflow=0)
        migration_engine = create_async_engine(migration_url)
        worker_sessions = async_sessionmaker(worker_engine, expire_on_commit=False)
        migration_sessions = async_sessionmaker(migration_engine, expire_on_commit=False)
        records: list[tuple[object, object, object, object, object]] = []

        async def seed(label: str, *, stale: bool, suspended: bool = False) -> None:
            organization_id, integration_id, subject_id = uuid4(), uuid4(), uuid4()
            decision_id, context_id = uuid4(), uuid4()
            old_revision_id, current_revision_id = uuid4(), uuid4()
            explanation_id, job_id = uuid4(), uuid4()
            digest = "a" * 64
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                session.add(
                    Organization(
                        id=organization_id,
                        slug=f"job-recovery-{label}-{organization_id.hex}",
                        display_name=f"Job recovery {label}",
                        status="SUSPENDED" if suspended else "ACTIVE",
                    )
                )
                await session.flush()
                session.add(
                    Integration(
                        id=integration_id,
                        organization_id=organization_id,
                        name=f"integration-{label}",
                        environment="test",
                        permissions=["contexts:write", "decisions:write", "explanation:read"],
                    )
                )
                session.add(
                    Subject(
                        organization_id=organization_id,
                        id=subject_id,
                        external_ref_hash=bytes([len(label)]) * 32,
                    )
                )
                await session.flush()
                session.add(
                    DecisionContext(
                        id=context_id,
                        organization_id=organization_id,
                        integration_id=integration_id,
                        subject_id=subject_id,
                        context_version=1,
                        operation="REGISTER_DECISION",
                        subject_binding_ref_hash=b"b" * 32,
                        product_code="TEST_PRODUCT",
                        profile_version="profile-1",
                        trusted_metadata={"test_case": label},
                        data_hash=digest,
                    )
                )
                session.add(
                    Decision(
                        id=decision_id,
                        organization_id=organization_id,
                        integration_id=integration_id,
                        subject_id=subject_id,
                        external_decision_ref_hash=bytes([len(label) + 1]) * 32,
                    )
                )
                await session.flush()
                session.add_all(
                    [
                        DecisionRevision(
                            id=old_revision_id,
                            organization_id=organization_id,
                            decision_id=decision_id,
                            integration_id=integration_id,
                            subject_id=subject_id,
                            context_id=context_id,
                            revision_version=1,
                            schema_version="creditshield.features.v1",
                            feature_snapshot={"feature_count": 10, "synthetic": True},
                            trusted_snapshot={"profile_version": "profile-1"},
                            data_hash=digest,
                        ),
                    ]
                )
                if stale:
                    session.add(
                        DecisionRevision(
                            id=current_revision_id,
                            organization_id=organization_id,
                            decision_id=decision_id,
                            integration_id=integration_id,
                            subject_id=subject_id,
                            context_id=context_id,
                            revision_version=2,
                            previous_revision_id=old_revision_id,
                            schema_version="creditshield.features.v1",
                            feature_snapshot={"feature_count": 10, "synthetic": True},
                            trusted_snapshot={"profile_version": "profile-1"},
                            data_hash=digest,
                        )
                    )
                await session.flush()
                await session.execute(
                    text(
                        "UPDATE creditshield.decisions SET current_revision_id=:revision_id, "
                        "current_version=:version WHERE organization_id=:organization_id "
                        "AND id=:decision_id"
                    ),
                    {
                        "revision_id": current_revision_id if stale else old_revision_id,
                        "version": 2 if stale else 1,
                        "organization_id": organization_id,
                        "decision_id": decision_id,
                    },
                )
                session.add(
                    Explanation(
                        id=explanation_id,
                        organization_id=organization_id,
                        decision_id=decision_id,
                        revision_id=old_revision_id,
                        subject_id=subject_id,
                        status="RUNNING",
                    )
                )
                session.add(
                    ExplanationJob(
                        id=job_id,
                        organization_id=organization_id,
                        subject_id=subject_id,
                        explanation_id=explanation_id,
                        status="RUNNING",
                        attempts=3,
                        max_attempts=3,
                        locked_by=f"crashed-{label}",
                        locked_until=datetime.now(UTC) - timedelta(minutes=1),
                        fencing_token=9,
                    )
                )
            records.append((organization_id, job_id, explanation_id, stale, suspended))

        try:
            await seed("current", stale=False)
            await seed("stale", stale=True)
            await seed("suspended", stale=False, suspended=True)

            # A rolled-back claim must roll back both sides of the terminal transition.
            with pytest.raises(RuntimeError, match="rollback recovery transaction"):
                async with worker_sessions() as session, session.begin():
                    assert (
                        await claim_next_explanation_job(session, worker_id="rollback-probe")
                        is None
                    )
                    raise RuntimeError("rollback recovery transaction")

            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                for _organization_id, job_id, explanation_id, _stale, _suspended in records:
                    job = await session.get(ExplanationJob, job_id)
                    explanation = await session.get(Explanation, explanation_id)
                    assert job is not None and job.status == "RUNNING"
                    assert explanation is not None and explanation.status == "RUNNING"

            # Two independent reclaimers race on the same expired final-attempt rows.
            async def reclaim(worker_id: str):
                async with worker_sessions() as session, session.begin():
                    return await claim_next_explanation_job(session, worker_id=worker_id)

            results = await asyncio.gather(reclaim("reclaimer-a"), reclaim("reclaimer-b"))
            assert results == [None, None]

            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                for _organization_id, job_id, explanation_id, stale, suspended in records:
                    job = await session.get(ExplanationJob, job_id)
                    explanation = await session.get(Explanation, explanation_id)
                    assert job is not None and explanation is not None
                    if suspended:
                        assert job.status == "RUNNING"
                        assert explanation.status == "RUNNING"
                        assert job.last_error_code is None
                        assert explanation.failure_code is None
                        continue
                    if stale:
                        assert job.status == "SUPERSEDED"
                        assert job.last_error_code == "REVISION_SUPERSEDED"
                        assert explanation.status == "SUPERSEDED"
                        assert explanation.failure_code == "REVISION_SUPERSEDED"
                        assert explanation.current is False
                    else:
                        assert job.status == "DEAD"
                        assert job.last_error_code == "MAX_ATTEMPTS_EXCEEDED"
                        assert explanation.status == "FAILED"
                        assert explanation.failure_code == "MAX_ATTEMPTS_EXCEEDED"
                    assert job.locked_by is None and job.locked_until is None

            # Repeated claims are no-ops; terminal records and failure codes are stable.
            assert await reclaim("replay-worker") is None
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                for _organization_id, job_id, explanation_id, stale, suspended in records:
                    job = await session.get(ExplanationJob, job_id)
                    explanation = await session.get(Explanation, explanation_id)
                    assert job is not None and explanation is not None
                    if suspended:
                        assert job.status == "RUNNING"
                        assert explanation.status == "RUNNING"
                        continue
                    expected = "REVISION_SUPERSEDED" if stale else "MAX_ATTEMPTS_EXCEEDED"
                    assert job.last_error_code == expected
                    assert explanation.failure_code == expected
        finally:
            await worker_engine.dispose()
            await migration_engine.dispose()

    asyncio.run(scenario())
