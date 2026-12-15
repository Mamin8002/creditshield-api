"""PostgreSQL acceptance tests for typed Core projection job completion."""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from creditshield.adapters.persistence.jobs import ClaimedExplanationJob, complete_explanation_job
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


def _url(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.skip(f"{name} is required for typed Core completion tests")
    return value


def _envelope(
    decision_id: UUID,
    revision_id: UUID,
    revision_version: int,
    digest: str,
    *,
    mode: str | None,
    decision_at: str | None = None,
) -> dict[str, Any]:
    facts: list[dict[str, Any]] = []
    reasons: list[dict[str, Any]] = []
    risks: list[dict[str, Any]] = []
    recommendations: list[dict[str, Any]] = []
    evidence_id = "evidence-income" if mode == "FACTS_ONLY" else "evidence-bank"
    catalog_entry: dict[str, str] | None = None
    if mode == "FACTS_ONLY":
        facts.append(
            {
                "type": "fact",
                "assertion_id": "fact-income",
                "field": "MonthlyIncome",
                "value": "synthetic",
                "unit": None,
                "title": "Income",
                "explanation": "Synthetic confirmed fact",
                "evidence_refs": ["evidence-income"],
            }
        )
        catalog_entry = {
            "entry_id": "fact:MonthlyIncome",
            "title": "Income",
            "explanation": "Synthetic confirmed fact",
        }
    elif mode == "VERIFIED":
        reasons.append(
            {
                "type": "official_reason",
                "assertion_id": "reason-bank",
                "code": "BANK_REASON_1",
                "catalog_version": "catalog-1",
                "title": "Bank reason",
                "explanation": "Synthetic official bank reason",
                "evidence_refs": ["evidence-bank"],
            }
        )
        catalog_entry = {
            "entry_id": "reason:BANK_REASON_1",
            "title": "Bank reason",
            "explanation": "Synthetic official bank reason",
        }
    snapshot = {
        "decision_id": str(decision_id),
        "revision_id": str(revision_id),
        "revision_version": revision_version,
        "decision_at": decision_at
        if decision_at is not None
        else None
        if mode is None
        else "2026-12-15T08:00:00Z",
        "snapshot_hash": digest,
        "facts": facts,
        "official_reasons": reasons,
        "risk_factors": risks,
        "recommendations": recommendations,
        "model_availability": "NOT_EXPECTED" if mode is None else "AVAILABLE",
        "model_version": None,
        "profile_version": "profile-1",
        "policy_version": "policy-1",
        "catalog_version": "catalog-1",
    }
    return {
        "schema": "creditshield.typed-explanation-material",
        "schema_version": 1,
        "identity": {
            "decision_id": str(decision_id),
            "revision_id": str(revision_id),
            "revision_version": revision_version,
            "profile_version": "profile-1",
            "snapshot_hash": digest,
        },
        "snapshot": snapshot,
        "evidence": []
        if mode is None
        else [
            {
                "evidence_id": evidence_id,
                "decision_id": str(decision_id),
                "source_id": "synthetic-source",
                "field_refs": ["synthetic-field"],
                "observed_at": "2026-12-15T08:00:00Z",
                "rule_or_formula": "synthetic-test-rule",
                "version": "source-v1",
                "permission_id": "synthetic-permission",
                "status": "VERIFIED",
            }
        ],
        "catalog": {
            "version": "catalog-1",
            "entries": [] if catalog_entry is None else [catalog_entry],
        },
        "model_compatibility": [],
    }


@pytest.mark.postgres
def test_typed_core_projection_controls_atomic_completion_and_ready_outbox() -> None:
    worker_url = _url("CREDITSHIELD_WORKER_TEST_DATABASE_URL")
    api_url = _url("CREDITSHIELD_API_TEST_DATABASE_URL")
    migration_url = _url("CREDITSHIELD_MIGRATION_DATABASE_URL")

    async def scenario() -> None:
        worker_engine = create_async_engine(worker_url, pool_size=4, max_overflow=0)
        api_engine = create_async_engine(api_url, pool_size=2, max_overflow=0)
        migration_engine = create_async_engine(migration_url)
        worker_sessions = async_sessionmaker(worker_engine, expire_on_commit=False)
        api_sessions = async_sessionmaker(api_engine, expire_on_commit=False)
        migration_sessions = async_sessionmaker(migration_engine, expire_on_commit=False)
        cases: dict[str, ClaimedExplanationJob] = {}
        identifiers: dict[str, tuple[UUID, UUID, UUID, UUID, int, str]] = {}

        async def seed_case(
            name: str,
            *,
            mode: str | None = "VERIFIED",
            invalid: str | None = None,
            decision_at: str | None = None,
        ) -> None:
            organization_id, integration_id, subject_id = uuid4(), uuid4(), uuid4()
            decision_id, context_id = uuid4(), uuid4()
            revision_id, explanation_id, job_id = uuid4(), uuid4(), uuid4()
            digest = (f"{len(name):x}" * 64)[:64]
            payload = _envelope(
                decision_id,
                revision_id,
                1,
                digest,
                mode=mode,
                decision_at=decision_at,
            )
            if invalid == "decision":
                payload["identity"]["decision_id"] = str(uuid4())
            elif invalid == "revision":
                payload["identity"]["revision_id"] = str(uuid4())
            elif invalid == "version":
                payload["identity"]["revision_version"] = 2
            elif invalid == "hash":
                payload["identity"]["snapshot_hash"] = "f" * 64
            elif invalid == "missing_evidence":
                payload["snapshot"]["official_reasons"][0]["evidence_refs"] = []
            elif invalid == "malformed_array":
                payload["snapshot"]["facts"] = {"not": "an array"}
            elif invalid == "schema":
                payload["schema"] = "creditshield.untyped-projection"
            elif invalid == "legacy":
                payload = {
                    "facts": [{"field": "MonthlyIncome", "value": "synthetic"}],
                    "official_reasons": [],
                    "risk_factors": [],
                }

            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                session.add(
                    Organization(
                        id=organization_id,
                        slug=f"typed-core-{name}-{organization_id.hex}",
                        display_name=f"Typed Core {name}",
                    )
                )
                await session.flush()
                session.add(
                    Integration(
                        id=integration_id,
                        organization_id=organization_id,
                        name=f"typed-core-integration-{name}",
                        environment="test",
                        permissions=["contexts:write", "decisions:write", "explanation:read"],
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
                        subject_binding_ref_hash=b"t" * 32,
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
                await session.flush()
                await session.execute(
                    text(
                        "UPDATE creditshield.decisions SET current_revision_id=:revision_id, "
                        "current_version=1 WHERE organization_id=:organization_id "
                        "AND id=:decision_id"
                    ),
                    {
                        "revision_id": revision_id,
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
                        max_attempts=4,
                        locked_by=f"typed-worker-{name}",
                        locked_until=datetime.now(UTC) + timedelta(minutes=2),
                        fencing_token=17,
                    )
                )
                session.add(
                    Projection(
                        id=uuid4(),
                        organization_id=organization_id,
                        subject_id=subject_id,
                        explanation_id=explanation_id,
                        result_version=1,
                        rule_version="creditshield.core-explanation.v1",
                        mode=mode,
                        projection=payload,
                        projection_hash="a" * 64,
                    )
                )
            cases[name] = ClaimedExplanationJob(
                job_id, organization_id, subject_id, integration_id, 17
            )
            identifiers[name] = (
                organization_id,
                subject_id,
                decision_id,
                revision_id,
                1,
                digest,
            )

        async def finish(
            name: str,
            *,
            scope_name: str | None = None,
            fencing_token: int = 17,
        ) -> None:
            job = cases[name]
            scope_job = cases[scope_name or name]
            worker_id = f"typed-worker-{name}"
            async with worker_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_worker"))
                await session.execute(
                    text("SELECT creditshield.set_worker_tenant_scope(:job_id,:worker_id)"),
                    {"job_id": scope_job.job_id, "worker_id": f"typed-worker-{scope_name or name}"},
                )
                await complete_explanation_job(
                    session,
                    job=ClaimedExplanationJob(
                        job.job_id,
                        job.organization_id,
                        job.subject_id,
                        job.integration_id,
                        fencing_token,
                    ),
                    worker_id=worker_id,
                    final_status="DONE",
                )

        async def state(name: str) -> tuple[str, str, int]:
            job = cases[name]
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                row = (
                    await session.execute(
                        text(
                            "SELECT job.status, explanation.status, "
                            "(SELECT count(*) FROM creditshield.outbox_events event "
                            "WHERE event.organization_id=job.organization_id "
                            "AND event.event_type='explanation.ready') "
                            "FROM creditshield.explanation_jobs job "
                            "JOIN creditshield.explanations explanation "
                            "ON explanation.organization_id=job.organization_id "
                            "AND explanation.id=job.explanation_id WHERE job.id=:job_id"
                        ),
                        {"job_id": job.job_id},
                    )
                ).one()
                return row[0], row[1], row[2]

        try:
            await seed_case("verified", mode="VERIFIED")
            await seed_case("limited", mode=None)
            await seed_case(
                "limited_known_time",
                mode=None,
                decision_at="2026-12-15T08:00:00Z",
            )
            await seed_case("version_allocator")
            for name, invalid in (
                ("wrong_decision", "decision"),
                ("wrong_revision", "revision"),
                ("wrong_version", "version"),
                ("wrong_hash", "hash"),
                ("missing_refs", "missing_evidence"),
                ("bad_array", "malformed_array"),
                ("bad_schema", "schema"),
                ("legacy", "legacy"),
            ):
                await seed_case(name, invalid=invalid)

            await finish("verified")
            assert await state("verified") == ("DONE", "COMPLETED", 1)
            await finish("limited")
            assert await state("limited") == ("DONE", "LIMITED", 0)
            await finish("limited_known_time")
            assert await state("limited_known_time") == ("DONE", "LIMITED", 0)

            allocator_job = cases["version_allocator"]
            allocator_worker_id = "typed-worker-version_allocator"

            async def allocate_version(
                *,
                fencing_token: int = 17,
                revision_id: UUID | None = None,
                scope_job: ClaimedExplanationJob | None = None,
                scope_worker_id: str | None = None,
            ) -> int:
                scoped_job = scope_job or allocator_job
                async with worker_sessions() as session, session.begin():
                    await session.execute(text("SET LOCAL ROLE creditshield_worker"))
                    await session.execute(
                        text("SELECT creditshield.set_worker_tenant_scope(:job_id,:worker_id)"),
                        {
                            "job_id": scoped_job.job_id,
                            "worker_id": scope_worker_id or allocator_worker_id,
                        },
                    )
                    return (
                        await session.execute(
                            text(
                                "SELECT creditshield.next_explanation_result_version("
                                ":job_id, :worker_id, :fencing_token, :revision_id)"
                            ),
                            {
                                "job_id": allocator_job.job_id,
                                "worker_id": allocator_worker_id,
                                "fencing_token": fencing_token,
                                "revision_id": revision_id or identifiers["version_allocator"][3],
                            },
                        )
                    ).scalar_one()

            async with api_sessions() as session:
                with pytest.raises(DBAPIError) as denied:
                    async with session.begin():
                        await session.execute(text("SET LOCAL ROLE creditshield_api"))
                        await session.execute(
                            text(
                                "SELECT creditshield.next_explanation_result_version("
                                ":job_id, :worker_id, :fencing_token, :revision_id)"
                            ),
                            {
                                "job_id": allocator_job.job_id,
                                "worker_id": allocator_worker_id,
                                "fencing_token": 17,
                                "revision_id": identifiers["version_allocator"][3],
                            },
                        )
                assert getattr(denied.value.orig, "sqlstate", None) == "42501"

            with pytest.raises(DBAPIError) as stale_lease:
                await allocate_version(fencing_token=18)
            assert getattr(stale_lease.value.orig, "sqlstate", None) == "40001"
            with pytest.raises(DBAPIError) as stale_revision:
                await allocate_version(revision_id=uuid4())
            assert getattr(stale_revision.value.orig, "sqlstate", None) == "40001"
            with pytest.raises(DBAPIError) as foreign_scope:
                await allocate_version(
                    scope_job=cases["verified"],
                    scope_worker_id="typed-worker-verified",
                )
            assert getattr(foreign_scope.value.orig, "sqlstate", None) == "42501"

            assert await allocate_version() == 2

            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                privileges = (
                    await session.execute(
                        text(
                            "SELECT has_table_privilege('creditshield_worker', "
                            "'creditshield.explanations', 'UPDATE'), "
                            "has_function_privilege('creditshield_worker', "
                            "'creditshield.next_explanation_result_version("
                            "uuid,text,bigint,uuid)', 'EXECUTE'), "
                            "has_function_privilege('creditshield_api', "
                            "'creditshield.next_explanation_result_version("
                            "uuid,text,bigint,uuid)', 'EXECUTE')"
                        )
                    )
                ).one()
                assert privileges == (False, True, False)

            for name in (
                "wrong_decision",
                "wrong_revision",
                "wrong_version",
                "wrong_hash",
                "missing_refs",
                "bad_array",
                "bad_schema",
                "legacy",
            ):
                with pytest.raises(DBAPIError):
                    await finish(name)
                assert await state(name) == ("RUNNING", "RUNNING", 0)

            with pytest.raises(DBAPIError):
                await finish("wrong_decision", fencing_token=18)
            assert await state("wrong_decision") == ("RUNNING", "RUNNING", 0)
            with pytest.raises(DBAPIError):
                await finish("wrong_decision", scope_name="verified")
            assert await state("wrong_decision") == ("RUNNING", "RUNNING", 0)
        finally:
            await worker_engine.dispose()
            await api_engine.dispose()
            await migration_engine.dispose()

    asyncio.run(scenario())
