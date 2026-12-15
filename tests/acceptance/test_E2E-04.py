"""E2E-04 evidence for decision revisions racing an already-leased worker."""

from __future__ import annotations

import ast
import asyncio
import hashlib
import hmac
import importlib.util
import json
import os
import secrets
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from creditshield.adapters.config import Settings
from creditshield.adapters.database import SQLAlchemyDatabase
from creditshield.adapters.persistence.jobs import (
    ClaimedExplanationJob,
    claim_next_explanation_job,
    complete_explanation_job,
)
from creditshield.adapters.persistence.models import Integration, Organization

ROOT = Path(__file__).resolve().parents[2]
API_FLOW_TEST = ROOT / "tests" / "integration" / "test_api_decision_flow.py"
PRODUCER_TEST = ROOT / "tests" / "integration" / "test_outbox_producer.py"
MANIFEST = ROOT / "artifacts" / "evidence" / "full-criterion" / "E2E-04-LOCAL_OPS.json"
COMMAND = "make acceptance ID=E2E-04 PROFILE=LOCAL_OPS"


def _load_test_module(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _required_url(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.skip(f"{name} is required for the E2E-04 PostgreSQL race test")
    return value


@pytest.mark.postgres
def test_real_postgres_asgi_revision_conflicts_and_supersedes_queued_jobs(
    tmp_path: Path,
) -> None:
    """Exercise the complete existing ASGI revision flow on real PostgreSQL."""
    module = _load_test_module("e2e_04_api_decision_flow", API_FLOW_TEST)
    module.test_real_postgres_asgi_context_decision_revision_flow(tmp_path)


@pytest.mark.postgres
def test_real_postgres_rejects_completion_after_revision_changes() -> None:
    """Exercise DB stale-revision completion fencing on real PostgreSQL."""
    module = _load_test_module("e2e_04_outbox_producer", PRODUCER_TEST)
    module.test_job_completion_publishes_only_current_verified_projection_atomically()


@pytest.mark.postgres
def test_real_postgres_asgi_revision_fences_an_already_leased_old_worker(
    tmp_path: Path,
) -> None:
    """Lease revision 1, commit revision 2 through ASGI, then reject old worker scope."""
    migration_url = _required_url("CREDITSHIELD_MIGRATION_DATABASE_URL")
    api_url = _required_url("CREDITSHIELD_API_TEST_DATABASE_URL")
    key_admin_url = _required_url("CREDITSHIELD_KEY_ADMIN_DATABASE_URL")
    worker_url = _required_url("CREDITSHIELD_WORKER_TEST_DATABASE_URL")
    api_flow = _load_test_module("e2e_04_api_helpers", API_FLOW_TEST)

    async def scenario() -> None:
        migration_engine = create_async_engine(migration_url, pool_pre_ping=True)
        key_admin_engine = create_async_engine(key_admin_url, pool_pre_ping=True)
        worker_engine = create_async_engine(worker_url, pool_pre_ping=True)
        migration_sessions = async_sessionmaker(migration_engine, expire_on_commit=False)
        worker_sessions = async_sessionmaker(worker_engine, expire_on_commit=False)
        organization_id, integration_id = uuid4(), uuid4()
        token = f"cs_test_{secrets.token_hex(6)}_{secrets.token_urlsafe(32)}"
        api_pepper = "e2e04-api-pepper-" + secrets.token_hex(24)
        subject_pepper = "e2e04-subject-pepper-" + secrets.token_hex(24)
        idempotency_pepper = "e2e04-idempotency-pepper-" + secrets.token_hex(24)
        worker_id = f"e2e04-old-worker-{uuid4().hex}"
        worker_database = SQLAlchemyDatabase(worker_engine, role="worker")

        try:
            policy = api_flow._policy("e2e04-policy-v1")
            policy_json = json.dumps(policy, sort_keys=True, separators=(",", ":"))
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                session.add(
                    Organization(
                        id=organization_id,
                        slug=f"e2e04-race-{organization_id.hex}",
                        display_name="E2E-04 in-flight revision race",
                    )
                )
                await session.flush()
                session.add(
                    Integration(
                        id=integration_id,
                        organization_id=organization_id,
                        name=f"e2e04-race-{integration_id.hex}",
                        environment="test",
                        permissions=api_flow._PERMISSIONS,
                    )
                )
                await session.flush()
                await session.execute(
                    text(
                        """
                        INSERT INTO creditshield.disclosure_policies (
                            organization_id, integration_id, version, policy_json,
                            policy_sha256, status, effective_at, expires_at,
                            actor_type, actor_id
                        ) VALUES (
                            :organization_id, :integration_id, :version,
                            CAST(:policy_json AS jsonb),
                            encode(
                                sha256(
                                    convert_to(CAST(CAST(:policy_json AS jsonb) AS text), 'UTF8')
                                ),
                                'hex'
                            ),
                            'ACTIVE', now() - interval '1 minute', NULL,
                            'ADMIN', 'e2e-04-inflight-race'
                        )
                        """
                    ),
                    {
                        "organization_id": organization_id,
                        "integration_id": integration_id,
                        "version": "e2e04-policy-v1",
                        "policy_json": policy_json,
                    },
                )

            async with key_admin_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_key_admin"))
                await connection.execute(
                    text(
                        """
                        SELECT creditshield.key_admin_issue(
                            :organization_id, :integration_id, :key_prefix,
                            :verification_hash, :token_digest, 'test',
                            CAST(:permissions AS jsonb), NULL, NULL
                        )
                        """
                    ),
                    {
                        "organization_id": organization_id,
                        "integration_id": integration_id,
                        "key_prefix": "_".join(token.split("_")[:3]),
                        "verification_hash": hmac.new(
                            api_pepper.encode(), token.encode("ascii"), hashlib.sha256
                        ).digest(),
                        "token_digest": hashlib.sha256(token.encode("ascii")).digest(),
                        "permissions": json.dumps(api_flow._PERMISSIONS),
                    },
                )

            settings = Settings(
                environment="test",
                database_url=SecretStr(api_url),
                worker_database_url=SecretStr(worker_url),
                api_key_pepper=SecretStr(api_pepper),
                subject_reference_pepper=SecretStr(subject_pepper),
                idempotency_key_pepper=SecretStr(idempotency_pepper),
                recovery_marker_path=tmp_path / "recovery" / "quarantine.json",
                recovery_journal_path=tmp_path / "recovery" / "journal.jsonl",
            )
            app = api_flow.create_app(
                settings=settings,
                recovery_quarantine=api_flow._initialize_recovery_state(tmp_path / "recovery"),
            )
            features_v1 = api_flow._features(income=62_000, debt_ratio=0.42, revolving=0.73)
            features_v2 = api_flow._features(income=64_000, debt_ratio=0.39, revolving=0.70)
            headers = {"Authorization": f"Bearer {token}"}

            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://creditshield.e2e04",
                ) as client,
            ):

                async def register_context(
                    *,
                    features: dict[str, object],
                    operation: str,
                    idempotency_key: str,
                    decision_id: str | None = None,
                    revision_payload: dict[str, object] | None = None,
                ) -> str:
                    if operation == "REGISTER_DECISION":
                        body_hash = api_flow._canonical_features_hash(features)
                    else:
                        assert revision_payload is not None
                        body_hash = api_flow._revision_context_hash(revision_payload)
                    payload: dict[str, object] = {
                        "schema_version": "decision-context.v1",
                        "data_hash": body_hash,
                        "subject_ref": f"e2e04-subject-{organization_id.hex}",
                        "subject_binding_ref": f"e2e04-binding-{organization_id.hex}",
                        "product_code": "synthetic-product",
                        "profile_version": "synthetic-profile-v1",
                        "target_operation": operation,
                        "trusted_metadata": {
                            "decision_outcome": "DECLINED",
                            "external_decision_id": (
                                f"e2e04-decision-{organization_id.hex}"
                                if operation == "REGISTER_DECISION"
                                else None
                            ),
                            "decision_at": datetime(2026, 1, 1, tzinfo=UTC).isoformat(),
                            "source_system": "synthetic-e2e04-test",
                            "official_reason_refs": [],
                            "additional_amounts": [],
                        },
                    }
                    if operation == "REVISE_DECISION":
                        payload["related_decision_id"] = decision_id
                    response = await client.post(
                        "/v1/decision-contexts",
                        headers={**headers, "Idempotency-Key": idempotency_key},
                        json=payload,
                    )
                    assert response.status_code == 201, response.text
                    return response.json()["id"]

                initial_context = await register_context(
                    features=features_v1,
                    operation="REGISTER_DECISION",
                    idempotency_key="e2e04-context-register",
                )
                created = await client.post(
                    "/v1/decisions",
                    headers={
                        **headers,
                        "Decision-Context-Id": initial_context,
                        "Idempotency-Key": "e2e04-decision-create",
                    },
                    json=features_v1,
                )
                assert created.status_code == 201, created.text
                original = created.json()
                old_revision_id = original["revision_id"]

                async with migration_engine.begin() as connection:
                    await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    old_job_row = (
                        await connection.execute(
                            text(
                                """
                                SELECT job.id AS job_id, explanation.id AS explanation_id
                                FROM creditshield.explanations AS explanation
                                JOIN creditshield.explanation_jobs AS job
                                  ON job.organization_id=explanation.organization_id
                                 AND job.explanation_id=explanation.id
                                 AND job.subject_id=explanation.subject_id
                                WHERE explanation.revision_id=:revision_id
                                """
                            ),
                            {"revision_id": old_revision_id},
                        )
                    ).one()
                    await connection.execute(
                        text(
                            "UPDATE creditshield.explanation_jobs "
                            "SET available_at=TIMESTAMPTZ '2000-01-01 00:00:00+00' "
                            "WHERE id=:job_id AND status='QUEUED'"
                        ),
                        {"job_id": old_job_row.job_id},
                    )

                # The lease is acquired and committed before the revision POST.
                async with worker_sessions() as session, session.begin():
                    old_job = await claim_next_explanation_job(
                        session, worker_id=worker_id, lease_seconds=60
                    )
                assert old_job is not None
                assert old_job.job_id == old_job_row.job_id
                assert old_job.fencing_token > 0

                revision_payload = api_flow._revision_body(
                    previous_revision_id=old_revision_id,
                    expected_version=1,
                    reason_code="BANK_DATA_CORRECTION",
                    features=features_v2,
                )
                revision_context = await register_context(
                    features=features_v2,
                    operation="REVISE_DECISION",
                    idempotency_key="e2e04-context-revision",
                    decision_id=original["id"],
                    revision_payload=revision_payload,
                )
                revised = await client.post(
                    f"/v1/decisions/{original['id']}/revisions",
                    headers={
                        **headers,
                        "Decision-Context-Id": revision_context,
                        "Idempotency-Key": "e2e04-revision-commit",
                    },
                    json=revision_payload,
                )
                assert revised.status_code == 201, revised.text
                current = revised.json()
                assert current["revision_version"] == 2
                assert current["revision_id"] != old_revision_id

                # set_worker_tenant_scope itself refuses the stale revision:
                # its SQL join requires decision.current_revision_id to equal
                # the leased job's explanation.revision_id. Consequently the
                # transaction never yields a tenant-scoped session and completion
                # cannot be attempted with the obsolete worker lease.
                with pytest.raises(DBAPIError) as rejected:
                    async with worker_database.worker_transaction(
                        job_id=old_job.job_id, worker_id=worker_id
                    ) as session:
                        await complete_explanation_job(
                            session,
                            job=ClaimedExplanationJob(
                                old_job.job_id,
                                old_job.organization_id,
                                old_job.subject_id,
                                old_job.integration_id,
                                old_job.fencing_token,
                            ),
                            worker_id=worker_id,
                            final_status="DONE",
                        )
                assert getattr(rejected.value.orig, "sqlstate", None) == "42501"

                async with migration_engine.begin() as connection:
                    await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    state = (
                        await connection.execute(
                            text(
                                """
                                SELECT decision.current_revision_id,
                                       old_job.status AS old_job_status,
                                       old_job.last_error_code AS old_job_error,
                                       old_job.locked_by AS old_locked_by,
                                       old_job.locked_until AS old_lease_expires_at,
                                       old_job.locked_until > now() AS old_lease_active,
                                       old_explanation.status AS old_explanation_status,
                                       current_job.id AS current_job_id,
                                       current_job.status AS current_job_status,
                                       (SELECT count(*) FROM creditshield.projections AS p
                                        WHERE p.explanation_id=old_explanation.id)
                                            AS old_projections,
                                       (SELECT count(*) FROM creditshield.outbox_events AS event
                                        WHERE event.event_type='explanation.ready'
                                          AND event.payload->>'revision_id'=:old_revision_id_text)
                                            AS old_events
                                FROM creditshield.decisions AS decision
                                JOIN creditshield.explanations AS old_explanation
                                  ON old_explanation.decision_id=decision.id
                                 AND old_explanation.revision_id=:old_revision_id
                                JOIN creditshield.explanation_jobs AS old_job
                                  ON old_job.explanation_id=old_explanation.id
                                JOIN creditshield.explanations AS current_explanation
                                  ON current_explanation.decision_id=decision.id
                                 AND current_explanation.revision_id=decision.current_revision_id
                                JOIN creditshield.explanation_jobs AS current_job
                                  ON current_job.explanation_id=current_explanation.id
                                WHERE decision.id=:decision_id
                                """
                            ),
                            {
                                "old_revision_id": old_revision_id,
                                "old_revision_id_text": str(old_revision_id),
                                "decision_id": original["id"],
                            },
                        )
                    ).one()
                assert str(state.current_revision_id) == current["revision_id"]
                assert state.old_job_status in {"RUNNING", "SUPERSEDED"}
                assert state.old_explanation_status == "SUPERSEDED"
                if state.old_job_status == "SUPERSEDED":
                    assert state.old_job_error == "REVISION_SUPERSEDED"
                else:
                    assert state.old_job_error is None
                    assert state.old_locked_by == worker_id
                    assert state.old_lease_expires_at is not None
                    assert state.old_lease_active is True
                assert state.current_job_status == "QUEUED"
                assert state.current_job_id != old_job.job_id
                assert state.old_projections == 0
                assert state.old_events == 0
        finally:
            await worker_database.close()
            await key_admin_engine.dispose()
            await migration_engine.dispose()

    asyncio.run(scenario())


def test_worker_scope_rejects_a_job_whose_revision_is_no_longer_current() -> None:
    """Pin the DB tenant-scope guard that safely blocks stale worker access."""
    database_source = (ROOT / "src" / "creditshield" / "adapters" / "database.py").read_text(
        encoding="utf-8"
    )
    migration_source = (
        ROOT / "alembic" / "versions" / "b7e9c2a4d610_worker_org_suspension.py"
    ).read_text(encoding="utf-8")
    database_tree = ast.parse(database_source)
    database_class = next(
        node
        for node in database_tree.body
        if isinstance(node, ast.ClassDef) and node.name == "SQLAlchemyDatabase"
    )
    worker_transaction = next(
        node
        for node in database_class.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "worker_transaction"
    )
    worker_transaction_source = ast.get_source_segment(database_source, worker_transaction) or ""
    assert "SET LOCAL ROLE creditshield_worker" in worker_transaction_source
    assert "creditshield.set_worker_tenant_scope(:job_id, :worker_id)" in worker_transaction_source
    assert "decision.current_revision_id = explanation.revision_id" in migration_source
    assert (
        "worker job lease is invalid, expired, or organization is unavailable" in migration_source
    )


def test_manifest_is_written_only_after_full_success_on_a_clean_tree(
    request: pytest.FixtureRequest,
) -> None:
    status = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=True,
    ).stdout
    required_environment = (
        "CREDITSHIELD_MIGRATION_DATABASE_URL",
        "CREDITSHIELD_API_TEST_DATABASE_URL",
        "CREDITSHIELD_KEY_ADMIN_DATABASE_URL",
        "CREDITSHIELD_WORKER_TEST_DATABASE_URL",
    )
    if (
        status.strip()
        or request.session.testsfailed
        or any(not os.environ.get(name) for name in required_environment)
    ):
        assert not MANIFEST.exists(), (
            "dirty, skipped-PostgreSQL, or failed test runs must not emit criterion evidence"
        )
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
        "criterion_id": "E2E-04",
        "profile": "LOCAL_OPS",
        "tested_sha": tested_sha,
        "registry_sha256": registry_sha256,
        "command": COMMAND,
        "result": "PASS",
        "coverage": "FULL_CRITERION",
        "checks": [
            "real PostgreSQL ASGI creates the initial decision, explanation and queued job",
            (
                "the exact initial job is claimed through claim_next_explanation_job and "
                "its lease transaction commits before revision POST"
            ),
            (
                "a valid authenticated revision context and idempotent ASGI revision "
                "request commit the next current revision"
            ),
            (
                "the old worker attempts completion with its original job id, worker id "
                "and fencing token through worker_transaction"
            ),
            (
                "PostgreSQL tenant-scope guard rejects the old worker with SQLSTATE 42501 "
                "before yielding a session because its revision is no longer current"
            ),
            (
                "old job/explanation are superseded by revision processing or remain "
                "unchanged under safe scope rejection; no stale projection or ready event "
                "is published"
            ),
            (
                "the decision current_revision_id remains the newly committed revision "
                "and its explanation job remains QUEUED"
            ),
        ],
        "verified_by": "tests/acceptance/test_E2E-04.py",
    }
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
