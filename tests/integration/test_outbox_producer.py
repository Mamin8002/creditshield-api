"""Atomic explanation completion -> verified ready outbox publication tests."""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from creditshield.adapters.persistence.jobs import (
    ClaimedExplanationJob,
    complete_explanation_job,
)
from creditshield.adapters.persistence.models import (
    Decision,
    DecisionContext,
    DecisionRevision,
    Explanation,
    ExplanationJob,
    Integration,
    Organization,
    Projection,
    Subject,
)
from creditshield.adapters.persistence.typed_projection_codec import serialize_typed_material
from creditshield.domain.canonical_json import canonical_sha256
from creditshield.domain.explanations import (
    CatalogEntry,
    DecisionSnapshot,
    EvidenceRecord,
    EvidenceStatus,
    ExplanationCatalog,
    ModelAvailability,
    VerifiedFact,
)


def _url(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.skip(f"{name} is required for PostgreSQL outbox producer tests")
    return value


def _typed_projection(
    *, decision_id: UUID, revision_id: UUID, snapshot_hash: str, profile_version: str
) -> tuple[dict[str, object], str]:
    observed_at = datetime(2026, 12, 1, tzinfo=UTC)
    evidence_id = "synthetic-outbox-evidence"
    title = "Synthetic monthly income"
    explanation = "Synthetic bank evidence supplied for the PostgreSQL outbox test."
    fact = VerifiedFact(
        assertion_id="synthetic-monthly-income",
        field="MonthlyIncome",
        value=1200,
        unit="currency",
        title=title,
        explanation=explanation,
        evidence_refs=(evidence_id,),
    )
    snapshot = DecisionSnapshot(
        decision_id=str(decision_id),
        revision_id=str(revision_id),
        revision_version=1,
        decision_at=observed_at,
        snapshot_hash=snapshot_hash,
        facts=(fact,),
        model_availability=ModelAvailability.NOT_EXPECTED,
        profile_version=profile_version,
        policy_version="synthetic-policy-v1",
        catalog_version="synthetic-catalog-v1",
    )
    evidence = (
        EvidenceRecord(
            evidence_id=evidence_id,
            decision_id=str(decision_id),
            source_id="synthetic-bank",
            field_refs=("MonthlyIncome",),
            observed_at=observed_at,
            rule_or_formula="BANK_FEATURE_FIELD",
            version="synthetic-resource-v1",
            permission_id="feature:read",
            status=EvidenceStatus.VERIFIED,
        ),
    )
    catalog = ExplanationCatalog(
        version="synthetic-catalog-v1",
        entries=(CatalogEntry("fact:MonthlyIncome", title, explanation),),
    )
    projection = serialize_typed_material(snapshot, evidence, catalog)
    return projection, canonical_sha256(projection)


@pytest.mark.postgres
def test_job_completion_publishes_only_current_verified_projection_atomically() -> None:
    worker_url = _url("CREDITSHIELD_WORKER_TEST_DATABASE_URL")
    migration_url = _url("CREDITSHIELD_MIGRATION_DATABASE_URL")

    async def scenario() -> None:
        worker_engine = create_async_engine(worker_url, pool_size=4, max_overflow=0)
        migration_engine = create_async_engine(migration_url)
        worker_sessions = async_sessionmaker(worker_engine, expire_on_commit=False)
        migration_sessions = async_sessionmaker(migration_engine, expire_on_commit=False)
        cases: dict[str, ClaimedExplanationJob] = {}
        revised_ids: dict[str, tuple[UUID, UUID]] = {}

        async def seed_case(
            name: str,
            *,
            final_status: str,
            typed_projection: bool,
            stale: bool = False,
        ) -> None:
            organization_id, integration_id, subject_id = uuid4(), uuid4(), uuid4()
            decision_id, context_id = uuid4(), uuid4()
            revision_id, current_revision_id = uuid4(), uuid4()
            explanation_id, job_id = uuid4(), uuid4()
            worker_id = f"producer-{name}"
            digest = "e" * 64
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                session.add(
                    Organization(
                        id=organization_id,
                        slug=f"outbox-producer-{name}-{organization_id.hex}",
                        display_name=f"Outbox producer {name}",
                    )
                )
                await session.flush()
                session.add(
                    Integration(
                        id=integration_id,
                        organization_id=organization_id,
                        name=f"producer-integration-{name}",
                        environment="test",
                        permissions=["contexts:write", "decisions:write"],
                    )
                )
                session.add(
                    Subject(
                        organization_id=organization_id,
                        id=subject_id,
                        external_ref_hash=bytes([len(name)]) * 32,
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
                        subject_binding_ref_hash=b"r" * 32,
                        product_code="TEST_PRODUCT",
                        profile_version="profile-1",
                        trusted_metadata={"test_case": name},
                        data_hash=digest,
                    )
                )
                session.add(
                    Decision(
                        id=decision_id,
                        organization_id=organization_id,
                        integration_id=integration_id,
                        subject_id=subject_id,
                        external_decision_ref_hash=bytes([len(name) + 1]) * 32,
                    )
                )
                await session.flush()
                session.add(
                    DecisionRevision(
                        id=revision_id,
                        organization_id=organization_id,
                        decision_id=decision_id,
                        integration_id=integration_id,
                        subject_id=subject_id,
                        context_id=context_id,
                        revision_version=1,
                        schema_version="creditshield.features.v1",
                        feature_snapshot={"synthetic": True},
                        trusted_snapshot={"profile_version": "profile-1"},
                        data_hash=digest,
                    )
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
                            previous_revision_id=revision_id,
                            schema_version="creditshield.features.v1",
                            feature_snapshot={"synthetic": True},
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
                        "revision_id": revision_id,
                        "version": 1,
                        "organization_id": organization_id,
                        "decision_id": decision_id,
                    },
                )
                session.add(
                    Explanation(
                        id=explanation_id,
                        organization_id=organization_id,
                        decision_id=decision_id,
                        revision_id=revision_id,
                        subject_id=subject_id,
                        status="RUNNING",
                        result_version=1,
                        current=not stale,
                    )
                )
                session.add(
                    ExplanationJob(
                        id=job_id,
                        organization_id=organization_id,
                        subject_id=subject_id,
                        explanation_id=explanation_id,
                        status="RUNNING",
                        attempts=1,
                        max_attempts=5,
                        locked_by=worker_id,
                        locked_until=datetime.now(UTC) + timedelta(minutes=2),
                        fencing_token=11,
                    )
                )
                if typed_projection:
                    projection_payload, projection_hash = _typed_projection(
                        decision_id=decision_id,
                        revision_id=revision_id,
                        snapshot_hash=digest,
                        profile_version="profile-1",
                    )
                    session.add(
                        Projection(
                            id=uuid4(),
                            organization_id=organization_id,
                            subject_id=subject_id,
                            explanation_id=explanation_id,
                            result_version=1,
                            rule_version="creditshield.core-explanation.v1",
                            mode="FACTS_ONLY",
                            projection=projection_payload,
                            projection_hash=projection_hash,
                        )
                    )
                elif name == "summary_only":
                    session.add(
                        Projection(
                            id=uuid4(),
                            organization_id=organization_id,
                            subject_id=subject_id,
                            explanation_id=explanation_id,
                            result_version=1,
                            rule_version="policy-test-v1",
                            mode="FACTS_ONLY",
                            projection={
                                "status": "COMPLETED",
                                "mode": "FACTS_ONLY",
                                "facts": [],
                                "official_reasons": [],
                                "risk_factors": [],
                                "summary": "summary is not a typed assertion",
                            },
                            projection_hash="a" * 64,
                        )
                    )
            cases[name] = ClaimedExplanationJob(
                job_id, organization_id, subject_id, integration_id, 11
            )
            if stale:
                revised_ids[name] = (decision_id, current_revision_id)

        async def finish_case(
            name: str,
            *,
            final_status: str,
            rollback: bool = False,
        ) -> None:
            job = cases[name]
            worker_id = f"producer-{name}"
            async with worker_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_worker"))
                await session.execute(
                    text("SELECT creditshield.set_worker_tenant_scope(:job_id,:worker_id)"),
                    {"job_id": job.job_id, "worker_id": worker_id},
                )
                if name in revised_ids:
                    decision_id, current_revision_id = revised_ids[name]
                    # A separate authorized transaction revises the decision
                    # after worker scope setup but before fenced completion.
                    async with migration_sessions() as migration_session, migration_session.begin():
                        await migration_session.execute(
                            text("SET LOCAL ROLE creditshield_migrator")
                        )
                        await migration_session.execute(
                            text(
                                "UPDATE creditshield.decisions "
                                "SET current_revision_id=:revision_id, "
                                "current_version=2 WHERE organization_id=:organization_id "
                                "AND id=:decision_id"
                            ),
                            {
                                "revision_id": current_revision_id,
                                "organization_id": job.organization_id,
                                "decision_id": decision_id,
                            },
                        )
                await complete_explanation_job(
                    session,
                    job=job,
                    worker_id=worker_id,
                    final_status=final_status,  # type: ignore[arg-type]
                    error_code="TEST_FAILURE" if final_status == "DEAD" else None,
                )
                if rollback:
                    raise RuntimeError("rollback result and outbox transaction")

        async def outbox_rows(job: ClaimedExplanationJob) -> list[dict[str, object]]:
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                rows = (
                    await session.execute(
                        text(
                            "SELECT event_id, payload, status FROM creditshield.outbox_events "
                            "WHERE organization_id=:organization_id"
                        ),
                        {"organization_id": job.organization_id},
                    )
                ).mappings()
                return [dict(row) for row in rows]

        async def terminal_state(job: ClaimedExplanationJob) -> tuple[str, str]:
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                row = (
                    await session.execute(
                        text(
                            "SELECT job.status, explanation.status "
                            "FROM creditshield.explanation_jobs AS job "
                            "JOIN creditshield.explanations AS explanation "
                            "ON explanation.organization_id=job.organization_id "
                            "AND explanation.id=job.explanation_id "
                            "WHERE job.id=:job_id"
                        ),
                        {"job_id": job.job_id},
                    )
                ).one()
                return row[0], row[1]

        try:
            await seed_case("success", final_status="DONE", typed_projection=True)
            await seed_case("failure", final_status="DEAD", typed_projection=True)
            await seed_case("stale", final_status="DONE", typed_projection=True, stale=True)
            await seed_case("rollback", final_status="DONE", typed_projection=True)
            await seed_case("summary_only", final_status="DONE", typed_projection=False)

            await finish_case("success", final_status="DONE")
            success_rows = await outbox_rows(cases["success"])
            assert len(success_rows) == 1
            assert success_rows[0]["status"] == "PENDING"
            success_payload = success_rows[0]["payload"]
            assert isinstance(success_payload, dict)
            assert set(success_payload) == {
                "decision_id",
                "revision_id",
                "result_version",
            }
            stable_event_id = success_rows[0]["event_id"]
            with pytest.raises(DBAPIError):
                await finish_case("success", final_status="DONE")
            assert (await outbox_rows(cases["success"]))[0]["event_id"] == stable_event_id

            await finish_case("failure", final_status="DEAD")
            assert await outbox_rows(cases["failure"]) == []

            await finish_case("stale", final_status="DONE")
            assert await outbox_rows(cases["stale"]) == []

            with pytest.raises(RuntimeError, match="rollback result and outbox transaction"):
                await finish_case("rollback", final_status="DONE", rollback=True)
            assert await outbox_rows(cases["rollback"]) == []

            with pytest.raises(DBAPIError):
                await finish_case("summary_only", final_status="DONE")
            assert await outbox_rows(cases["summary_only"]) == []
            assert await terminal_state(cases["summary_only"]) == ("RUNNING", "RUNNING")
        finally:
            await worker_engine.dispose()
            await migration_engine.dispose()

    asyncio.run(scenario())
