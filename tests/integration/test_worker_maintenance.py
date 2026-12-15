"""Real-PostgreSQL tests for maintenance-only explanation-job terminalization."""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from creditshield.adapters.persistence.jobs import sweep_explanation_jobs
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


@pytest.mark.postgres
def test_worker_maintenance_only_terminalizes_allowed_rows() -> None:
    worker_url = os.environ.get("CREDITSHIELD_WORKER_TEST_DATABASE_URL")
    migration_url = os.environ.get("CREDITSHIELD_MIGRATION_DATABASE_URL")
    if not worker_url or not migration_url:
        pytest.skip(
            "CREDITSHIELD_WORKER_TEST_DATABASE_URL and "
            "CREDITSHIELD_MIGRATION_DATABASE_URL are required"
        )

    async def scenario() -> None:
        worker_engine = create_async_engine(worker_url, pool_size=4, max_overflow=0)
        migration_engine = create_async_engine(migration_url)
        worker_sessions = async_sessionmaker(worker_engine, expire_on_commit=False)
        migration_sessions = async_sessionmaker(migration_engine, expire_on_commit=False)
        records: dict[str, tuple[object, object, object]] = {}
        organization_ids = []

        async def seed(label: str, *, state: str, suspended: bool = False) -> None:
            organization_id, integration_id, subject_id = uuid4(), uuid4(), uuid4()
            decision_id, context_id = uuid4(), uuid4()
            old_revision_id, current_revision_id = uuid4(), uuid4()
            explanation_id, job_id = uuid4(), uuid4()
            digest = "c" * 64
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                session.add(
                    Organization(
                        id=organization_id,
                        slug=f"maintenance-{label}-{organization_id.hex}",
                        display_name=f"Maintenance {label}",
                        status="SUSPENDED" if suspended else "ACTIVE",
                    )
                )
                await session.flush()
                session.add(
                    Integration(
                        id=integration_id,
                        organization_id=organization_id,
                        name=f"maintenance-{label}",
                        environment="test",
                        permissions=["contexts:write", "decisions:write", "explanation:read"],
                    )
                )
                session.add(
                    Subject(
                        organization_id=organization_id,
                        id=subject_id,
                        external_ref_hash=bytes([len(label) + 1]) * 32,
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
                        subject_binding_ref_hash=b"d" * 32,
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
                        external_decision_ref_hash=bytes([len(label) + 2]) * 32,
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
                            feature_snapshot={"feature_count": 4, "synthetic": True},
                            trusted_snapshot={"profile_version": "profile-1"},
                            data_hash=digest,
                        ),
                    ]
                )
                if state == "stale_queued":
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
                            feature_snapshot={"feature_count": 4, "synthetic": True},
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
                        "revision_id": current_revision_id
                        if state == "stale_queued"
                        else old_revision_id,
                        "version": 2 if state == "stale_queued" else 1,
                        "organization_id": organization_id,
                        "decision_id": decision_id,
                    },
                )
                explanation_status = (
                    "QUEUED" if state in {"stale_queued", "current_queued"} else "RUNNING"
                )
                session.add(
                    Explanation(
                        id=explanation_id,
                        organization_id=organization_id,
                        decision_id=decision_id,
                        revision_id=old_revision_id,
                        subject_id=subject_id,
                        status=explanation_status,
                    )
                )
                expired = state in {"expired_exhausted", "suspended"}
                session.add(
                    ExplanationJob(
                        id=job_id,
                        organization_id=organization_id,
                        subject_id=subject_id,
                        explanation_id=explanation_id,
                        status=explanation_status,
                        attempts=3 if expired else 0,
                        max_attempts=3,
                        locked_by="expired-worker"
                        if expired or state == "active_running"
                        else None,
                        locked_until=(
                            datetime.now(UTC) - timedelta(minutes=2)
                            if expired
                            else datetime.now(UTC) + timedelta(minutes=5)
                            if state == "active_running"
                            else None
                        ),
                        fencing_token=7 if expired or state == "active_running" else 0,
                    )
                )
            records[label] = (organization_id, job_id, explanation_id)
            organization_ids.append(organization_id)

        async def read_effect_counts(session) -> dict[str, int]:
            counts = {}
            for table in ("projections", "outbox_events", "delivery_tokens", "usage_operations"):
                counts[table] = int(
                    await session.scalar(
                        text(
                            f"SELECT count(*) FROM creditshield.{table} "
                            "WHERE organization_id = ANY(:organization_ids)"
                        ),
                        {"organization_ids": organization_ids},
                    )
                    or 0
                )
            return counts

        try:
            await seed("expired_exhausted", state="expired_exhausted")
            await seed("stale_queued", state="stale_queued")
            await seed("current_queued", state="current_queued")
            await seed("active_running", state="active_running")
            await seed("suspended", state="suspended", suspended=True)

            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                effects_before = await read_effect_counts(session)
                function_security = (
                    (
                        await session.execute(
                            text(
                                "SELECT prosecdef, proconfig, "
                                "has_function_privilege('creditshield_worker', "
                                "'creditshield.sweep_explanation_jobs()', 'EXECUTE') "
                                "AS worker_can_run, "
                                "has_function_privilege('creditshield_api', "
                                "'creditshield.sweep_explanation_jobs()', 'EXECUTE') "
                                "AS api_can_run "
                                "FROM pg_proc WHERE oid = "
                                "'creditshield.sweep_explanation_jobs()'::regprocedure"
                            )
                        )
                    )
                    .mappings()
                    .one()
                )
                assert function_security["prosecdef"] is True
                assert "search_path=creditshield, pg_temp" in function_security["proconfig"]
                assert function_security["worker_can_run"] is True
                assert function_security["api_can_run"] is False

            async def sweep_once():
                async with worker_sessions() as session, session.begin():
                    return await sweep_explanation_jobs(session)

            first = await sweep_once()
            assert first.dead == 1
            assert first.superseded == 1

            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                expected = {
                    "expired_exhausted": ("DEAD", "FAILED", "MAX_ATTEMPTS_EXCEEDED"),
                    "stale_queued": ("SUPERSEDED", "SUPERSEDED", "REVISION_SUPERSEDED"),
                    "current_queued": ("QUEUED", "QUEUED", None),
                    "active_running": ("RUNNING", "RUNNING", None),
                    "suspended": ("RUNNING", "RUNNING", None),
                }
                for label, (_organization_id, job_id, explanation_id) in records.items():
                    job = await session.get(ExplanationJob, job_id)
                    explanation = await session.get(Explanation, explanation_id)
                    assert job is not None and explanation is not None
                    job_status, explanation_status, error_code = expected[label]
                    assert job.status == job_status
                    assert explanation.status == explanation_status
                    assert job.last_error_code == error_code
                    assert explanation.failure_code == error_code
                    if label in {"expired_exhausted", "stale_queued"}:
                        assert job.locked_by is None and job.locked_until is None
                    else:
                        assert job.locked_by == (
                            "expired-worker" if label in {"active_running", "suspended"} else None
                        )
                    assert explanation.current is (label != "stale_queued")
                effects_after = await read_effect_counts(session)
                assert effects_after == effects_before

            # A second invocation and two simultaneous invocations are all no-ops.
            second = await sweep_once()
            assert second.dead == 0 and second.superseded == 0
            concurrent = await asyncio.gather(sweep_once(), sweep_once())
            assert concurrent == [
                type(first)(dead=0, superseded=0),
                type(first)(dead=0, superseded=0),
            ]
        finally:
            await worker_engine.dispose()
            await migration_engine.dispose()

    asyncio.run(scenario())
