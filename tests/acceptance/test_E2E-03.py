"""Real-PostgreSQL acceptance for interrupted explanation-job recovery."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from creditshield.adapters.database import SQLAlchemyDatabase
from creditshield.adapters.persistence.jobs import (
    ClaimedExplanationJob,
    claim_next_explanation_job,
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
    Subject,
)

ROOT = Path(__file__).resolve().parents[2]
_FULL_CRITERION_PASSED = False


@pytest.mark.postgres
def test_interrupted_worker_is_reclaimed_with_fencing_and_no_partial_output() -> None:
    required = (
        "CREDITSHIELD_MIGRATION_DATABASE_URL",
        "CREDITSHIELD_WORKER_TEST_DATABASE_URL",
    )
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        pytest.skip("real PostgreSQL E2E-03 requires: " + ", ".join(missing))
    migration_url = os.environ["CREDITSHIELD_MIGRATION_DATABASE_URL"]
    worker_url = os.environ["CREDITSHIELD_WORKER_TEST_DATABASE_URL"]

    async def scenario() -> None:
        migration_engine = create_async_engine(migration_url, pool_pre_ping=True)
        worker_engine = create_async_engine(worker_url, pool_pre_ping=True)
        migration_sessions = async_sessionmaker(migration_engine, expire_on_commit=False)
        worker_sessions = async_sessionmaker(worker_engine, expire_on_commit=False)

        organization_id, integration_id, subject_id = uuid4(), uuid4(), uuid4()
        context_id, decision_id, revision_id = uuid4(), uuid4(), uuid4()
        explanation_id, job_id = uuid4(), uuid4()
        worker_a, worker_b = "e2e03-worker-a", "e2e03-worker-b"
        digest = hashlib.sha256(b"e2e-03 synthetic decision context").hexdigest()
        quarantined_jobs: list[tuple[object, datetime]] = []

        try:
            # Seed a real queued job through the migrator role. This is a
            # synthetic fixture; no model/LLM executor is involved.
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                # A shared disposable database may contain eligible jobs from
                # another acceptance test. Temporarily defer only those rows;
                # preserve their timestamps and restore them in finally.
                unrelated = (
                    (
                        await session.execute(
                            text(
                                "SELECT id, available_at FROM creditshield.explanation_jobs "
                                "WHERE status='QUEUED' AND available_at <= now() "
                                "AND id <> :target_job_id"
                            ),
                            {"target_job_id": job_id},
                        )
                    )
                    .mappings()
                    .all()
                )
                for existing in unrelated:
                    quarantined_jobs.append((existing["id"], existing["available_at"]))
                    await session.execute(
                        text(
                            "UPDATE creditshield.explanation_jobs "
                            "SET available_at=now()+interval '1 hour' WHERE id=:job_id"
                        ),
                        {"job_id": existing["id"]},
                    )
                session.add(
                    Organization(
                        id=organization_id,
                        slug=f"e2e03-{organization_id.hex}",
                        display_name="E2E-03 synthetic organization",
                    )
                )
                await session.flush()
                session.add(
                    Integration(
                        id=integration_id,
                        organization_id=organization_id,
                        name="e2e03-integration",
                        environment="test",
                        permissions=["contexts:write", "decisions:write", "explanation:read"],
                    )
                )
                session.add(
                    Subject(
                        organization_id=organization_id,
                        id=subject_id,
                        external_ref_hash=hashlib.sha256(b"e2e03-subject").digest(),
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
                        subject_binding_ref_hash=hashlib.sha256(b"e2e03-binding").digest(),
                        product_code="SYNTHETIC",
                        profile_version="e2e03-profile-v1",
                        trusted_metadata={"scenario": "worker-interruption"},
                        data_hash=digest,
                    )
                )
                session.add(
                    Decision(
                        id=decision_id,
                        organization_id=organization_id,
                        integration_id=integration_id,
                        subject_id=subject_id,
                        external_decision_ref_hash=hashlib.sha256(b"e2e03-decision").digest(),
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
                        schema_version="creditshield.decision-features.v1",
                        feature_snapshot={"synthetic": True},
                        trusted_snapshot={"profile_version": "e2e03-profile-v1"},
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
                        status="QUEUED",
                    )
                )
                session.add(
                    ExplanationJob(
                        id=job_id,
                        organization_id=organization_id,
                        subject_id=subject_id,
                        explanation_id=explanation_id,
                        status="QUEUED",
                        max_attempts=4,
                    )
                )
                await session.flush()
                await session.execute(
                    text(
                        "UPDATE creditshield.explanation_jobs "
                        "SET available_at=now()-interval '1 minute' WHERE id=:job_id"
                    ),
                    {"job_id": job_id},
                )

            # Worker A claims and commits the lease, then is considered stopped
            # before it starts a processing transaction or writes any result.
            async with worker_sessions() as session, session.begin():
                claim_a = await claim_next_explanation_job(
                    session, worker_id=worker_a, lease_seconds=5
                )
            assert claim_a is not None, (
                "E2E-03 isolation precondition failed: no queued job was claimable; "
                "the seeded target job must be eligible"
            )
            assert claim_a.job_id == job_id, (
                "E2E-03 isolation precondition failed: claim_next returned unrelated "
                f"job {claim_a.job_id}, expected seeded target {job_id}"
            )
            assert claim_a.fencing_token == 1

            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                await session.execute(
                    text(
                        "UPDATE creditshield.explanation_jobs SET locked_until=:expired "
                        "WHERE id=:job_id AND locked_by=:worker_id AND fencing_token=:token"
                    ),
                    {
                        "expired": datetime.now(UTC) - timedelta(seconds=2),
                        "job_id": job_id,
                        "worker_id": worker_a,
                        "token": claim_a.fencing_token,
                    },
                )

            # Worker B reclaims the same durable job after A's lease expires.
            async with worker_sessions() as session, session.begin():
                claim_b = await claim_next_explanation_job(
                    session, worker_id=worker_b, lease_seconds=30
                )
            assert claim_b is not None, (
                "E2E-03 isolation precondition failed: replacement claim returned no job"
            )
            assert claim_b.job_id == job_id, (
                "E2E-03 isolation precondition failed: replacement claim returned "
                f"unrelated job {claim_b.job_id}, expected seeded target {job_id}"
            )
            assert claim_b.fencing_token == claim_a.fencing_token + 1

            # The worker scope binder is the supported entry point for completion.
            # It rejects A before complete_explanation_job() because A no longer
            # owns a live lease. Consequently the supported adapter cannot reach
            # the completion function's explicit fencing-token comparison for a
            # stale worker. Bypass would require privileged direct tenant-scope
            # insertion, so this test deliberately does not weaken DB isolation.
            worker_database = SQLAlchemyDatabase(worker_engine, role="worker")
            stale_claim = ClaimedExplanationJob(
                job_id=claim_a.job_id,
                organization_id=claim_a.organization_id,
                subject_id=claim_a.subject_id,
                integration_id=claim_a.integration_id,
                fencing_token=claim_a.fencing_token,
            )
            with pytest.raises(DBAPIError) as stale_scope_error:
                async with worker_database.worker_transaction(
                    job_id=stale_claim.job_id, worker_id=worker_a
                ) as session:
                    await complete_explanation_job(
                        session,
                        job=stale_claim,
                        worker_id=worker_a,
                        final_status="DONE",
                    )
            assert getattr(stale_scope_error.value.orig, "sqlstate", None) == "42501"

            # Current worker B can establish its live scope, but no executor is
            # called: the interrupted-job criterion must remain output-free.
            async with worker_database.worker_transaction(
                job_id=claim_b.job_id, worker_id=worker_b
            ) as session:
                row = (
                    (
                        await session.execute(
                            text(
                                "SELECT status, locked_by, fencing_token, "
                                "locked_until > now() AS live "
                                "FROM creditshield.explanation_jobs WHERE id=:job_id"
                            ),
                            {"job_id": job_id},
                        )
                    )
                    .mappings()
                    .one()
                )
                assert row["status"] == "RUNNING"
                assert row["locked_by"] == worker_b
                assert row["fencing_token"] == claim_b.fencing_token
                assert row["live"] is True

            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                job = await session.get(ExplanationJob, job_id)
                explanation = await session.get(Explanation, explanation_id)
                assert job is not None and explanation is not None
                assert job.status == "RUNNING"
                assert job.locked_by == worker_b
                assert job.fencing_token == 2
                assert job.attempts == 2
                assert job.locked_until is not None and job.locked_until > datetime.now(UTC)
                assert explanation.status == "QUEUED"
                assert explanation.result_version == 0
                no_output_queries = {
                    "projections": (
                        "SELECT count(*) FROM creditshield.projections WHERE explanation_id=:id",
                        {"id": explanation_id},
                    ),
                    "delivery_tokens": (
                        "SELECT count(*) FROM creditshield.delivery_tokens "
                        "WHERE explanation_id=:id",
                        {"id": explanation_id},
                    ),
                    "usage_operations": (
                        "SELECT count(*) FROM creditshield.usage_operations WHERE decision_id=:id",
                        {"id": decision_id},
                    ),
                    "outbox_events": (
                        "SELECT count(*) FROM creditshield.outbox_events "
                        "WHERE organization_id=:organization_id "
                        "AND (payload->>'decision_id'=:decision_id "
                        "OR payload->>'explanation_id'=:explanation_id)",
                        {
                            "organization_id": organization_id,
                            "decision_id": str(decision_id),
                            "explanation_id": str(explanation_id),
                        },
                    ),
                }
                for table, (query, params) in no_output_queries.items():
                    count = await session.scalar(text(query), params)
                    assert count == 0, f"interrupted worker must not create {table}"

        finally:
            if quarantined_jobs:
                async with migration_sessions() as session, session.begin():
                    await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    for quarantined_job_id, original_available_at in quarantined_jobs:
                        await session.execute(
                            text(
                                "UPDATE creditshield.explanation_jobs "
                                "SET available_at=:available_at "
                                "WHERE id=:job_id AND status='QUEUED'"
                            ),
                            {
                                "job_id": quarantined_job_id,
                                "available_at": original_available_at,
                            },
                        )
            await worker_engine.dispose()
            await migration_engine.dispose()

    import asyncio

    asyncio.run(scenario())
    global _FULL_CRITERION_PASSED
    _FULL_CRITERION_PASSED = True


def test_emit_full_criterion_manifest_only_when_repository_tree_is_clean() -> None:
    status = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=True,
    ).stdout
    manifest_path = ROOT / "artifacts" / "evidence" / "full-criterion" / "E2E-03-LOCAL_OPS.json"
    if status.strip() or not _FULL_CRITERION_PASSED:
        assert not manifest_path.exists()
        return

    tested_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=True,
    ).stdout.strip()
    registry_sha256 = hashlib.sha256(
        (ROOT / "docs" / "production-readiness.md").read_bytes()
    ).hexdigest()
    manifest = {
        "schema": "creditshield-criterion-evidence-v1",
        "criterion_id": "E2E-03",
        "profile": "LOCAL_OPS",
        "tested_sha": tested_sha,
        "registry_sha256": registry_sha256,
        "command": "make acceptance ID=E2E-03 PROFILE=LOCAL_OPS",
        "result": "PASS",
        "coverage": "FULL_CRITERION",
        "checks": [
            "a queued explanation job is created in real PostgreSQL using the migrator role",
            "worker A claims the job and commits its RUNNING lease before interruption",
            "the expired lease is advanced by a migrator transaction without worker A completion",
            "worker B reclaims the same job with incremented fencing token and attempt count",
            (
                "the stale worker A cannot establish the supported worker transaction scope "
                "after B reclaims"
            ),
            "worker B retains a live lease and verified worker scope after recovery",
            "the explanation remains queued with result_version zero until a worker completes",
            "no projection, delivery token, usage operation or outbox event is emitted",
            "the scenario uses no Qwen, LLM or mocked database behavior",
        ],
        "verified_by": "tests/acceptance/test_E2E-03.py",
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
