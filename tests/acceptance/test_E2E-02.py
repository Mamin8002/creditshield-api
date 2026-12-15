"""Normative E2E-02: duplicate createExplanation requests are idempotent."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import secrets
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from creditshield.adapters.config import Settings
from creditshield.adapters.ops.recovery import (
    FileRecoveryJournal,
    Reconciliation,
    RestoreQuarantine,
)
from creditshield.adapters.persistence.models import Integration, Organization
from creditshield.api.main import create_app
from creditshield.domain.canonical_json import decision_data_hash, parse_json_preserving_numbers

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "artifacts/evidence/full-criterion/E2E-02-LOCAL_OPS.json"
COMMAND = "make acceptance ID=E2E-02 PROFILE=LOCAL_OPS"
PERMISSIONS = ["contexts:write", "decisions:write", "explanations:create", "explanations:read"]
POSTGRES_SCENARIO_EXECUTED = False


def _url(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.skip(f"{name} is required for real-PostgreSQL E2E-02")
    return value


def _policy() -> dict[str, object]:
    return {
        "version": "e2e02-policy-v1",
        "allowed_permission_ids": ["explanation:read"],
        "allowed_source_ids": ["synthetic:e2e02"],
        "allowed_fact_fields": ["DebtRatio"],
        "allowed_reason_codes": [],
        "allowed_risk_codes": [],
        "allowed_model_versions": [],
        "allowed_profile_versions": ["synthetic-profile-v1"],
        "allowed_catalog_versions": ["synthetic-catalog-v1"],
        "allowed_recommendation_codes": [],
        "max_raw_ratio_by_field": {"DebtRatio": "1.25"},
        "allow_official_reasons": False,
        "allow_model_factors": False,
        "editable_scenario_fields": [],
    }


def _features() -> dict[str, object]:
    return {
        "RevolvingUtilizationOfUnsecuredLines": 0.73,
        "age": 37,
        "NumberOfTime30-59DaysPastDueNotWorse": 0,
        "DebtRatio": 0.42,
        "MonthlyIncome": 62000,
        "NumberOfOpenCreditLinesAndLoans": 3,
        "NumberOfTimes90DaysLate": 0,
        "NumberRealEstateLoansOrLines": 1,
        "NumberOfTime60-89DaysPastDueNotWorse": 0,
        "NumberOfDependents": 1,
    }


def _features_hash(features: dict[str, object]) -> str:
    parsed = parse_json_preserving_numbers(json.dumps(features, separators=(",", ":")))
    return decision_data_hash(
        schema_version="creditshield.decision-features.v1",
        operation="REGISTER_DECISION",
        body=parsed,
    )


def _recovery(root: Path) -> RestoreQuarantine:
    journal = FileRecoveryJournal(root / "journal.jsonl")
    quarantine = RestoreQuarantine(root / "quarantine.json", journal)
    quarantine.quarantine("E2E_02_SYNTHETIC_ACCEPTANCE")
    journal_id = f"e2e02-{uuid4().hex}"
    journal.append(
        {
            "action": "RECONCILIATION_VERIFIED",
            "journal_id": journal_id,
            "deleted_resurrections": 0,
            "active_revoked_keys": 0,
            "duplicate_metering_operations": 0,
            "verified": True,
        }
    )
    quarantine.open_after_reconciliation(Reconciliation(journal_id, 0, 0, 0, True))
    assert not quarantine.quarantined
    return quarantine


@pytest.mark.postgres
def test_real_postgres_asgi_duplicate_create_explanation_is_one_durable_operation(
    tmp_path: Path,
) -> None:
    """Exercise concurrent duplicate POSTs and authorization-before-replay over ASGI."""
    migration_url = _url("CREDITSHIELD_MIGRATION_DATABASE_URL")
    api_url = _url("CREDITSHIELD_API_TEST_DATABASE_URL")
    key_admin_url = _url("CREDITSHIELD_KEY_ADMIN_DATABASE_URL")
    worker_url = _url("CREDITSHIELD_WORKER_TEST_DATABASE_URL")

    async def scenario() -> None:
        migration_engine = create_async_engine(migration_url, pool_pre_ping=True)
        key_admin_engine = create_async_engine(key_admin_url, pool_pre_ping=True)
        migration_sessions = async_sessionmaker(migration_engine, expire_on_commit=False)
        organization_id, integration_id = uuid4(), uuid4()
        token = f"cs_test_{secrets.token_hex(6)}_{secrets.token_urlsafe(32)}"
        api_pepper = "e2e02-api-pepper-" + secrets.token_hex(24)
        subject_pepper = "e2e02-subject-pepper-" + secrets.token_hex(24)
        idempotency_pepper = "e2e02-idempotency-pepper-" + secrets.token_hex(24)
        try:
            policy_json = json.dumps(_policy(), sort_keys=True, separators=(",", ":"))
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                session.add(
                    Organization(
                        id=organization_id,
                        slug=f"e2e02-{organization_id.hex}",
                        display_name="Synthetic E2E-02 acceptance",
                    )
                )
                await session.flush()
                session.add(
                    Integration(
                        id=integration_id,
                        organization_id=organization_id,
                        name="e2e02-synthetic",
                        environment="test",
                        permissions=PERMISSIONS,
                    )
                )
                await session.flush()
                await session.execute(
                    text(
                        """
                        INSERT INTO creditshield.disclosure_policies (
                            organization_id, integration_id, version, policy_json,
                            policy_sha256, status, effective_at, expires_at, actor_type, actor_id
                        ) VALUES (
                            :organization_id, :integration_id, 'e2e02-policy-v1',
                            CAST(:policy_json AS jsonb),
                            encode(
                                sha256(
                                    convert_to(
                                        CAST(CAST(:policy_json AS jsonb) AS text), 'UTF8'
                                    )
                                ),
                                'hex'
                            ),
                            'ACTIVE', now() - interval '1 minute', NULL, 'ADMIN', 'e2e02-test'
                        )
                        """
                    ),
                    {
                        "organization_id": organization_id,
                        "integration_id": integration_id,
                        "policy_json": policy_json,
                    },
                )

            async with key_admin_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_key_admin"))
                credential_id = await connection.scalar(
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
                        "permissions": json.dumps(PERMISSIONS),
                    },
                )
                assert credential_id is not None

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
            app = create_app(
                settings=settings, recovery_quarantine=_recovery(tmp_path / "recovery")
            )
            transport = httpx.ASGITransport(app=app)
            headers = {"Authorization": f"Bearer {token}"}
            features = _features()
            context_key = f"e2e02-context-{uuid4().hex}"
            decision_key = f"e2e02-decision-{uuid4().hex}"
            explanation_key = f"e2e02-explanation-{uuid4().hex}"

            async def counts(decision_id: str) -> dict[str, object]:
                async with migration_engine.begin() as connection:
                    await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    row = (
                        (
                            await connection.execute(
                                text(
                                    """
                                SELECT
                                  (SELECT count(*) FROM creditshield.explanations
                                   WHERE decision_id = CAST(:decision_id AS uuid)) AS explanations,
                                  (SELECT count(*) FROM creditshield.explanation_jobs job
                                   JOIN creditshield.explanations e
                                     ON e.organization_id=job.organization_id
                                    AND e.id=job.explanation_id AND e.subject_id=job.subject_id
                                   WHERE e.decision_id=CAST(:decision_id AS uuid)) AS jobs,
                                  (SELECT count(*) FROM creditshield.idempotency_records
                                   WHERE operation_id='createExplanation'
                                     AND target_key=:decision_id_text) AS idempotency_records,
                                  (SELECT count(*) FROM creditshield.usage_operations
                                   WHERE decision_id = CAST(:decision_id AS uuid))
                                   AS usage_operations,
                                  (SELECT count(*) FROM creditshield.explanation_jobs job
                                   JOIN creditshield.explanations e
                                     ON e.organization_id=job.organization_id
                                    AND e.id=job.explanation_id AND e.subject_id=job.subject_id
                                   WHERE e.decision_id=CAST(:decision_id AS uuid)
                                     AND job.status='QUEUED' AND job.attempts=0) AS untouched_jobs
                                """
                                ),
                                {
                                    "decision_id": decision_id,
                                    "decision_id_text": str(decision_id),
                                },
                            )
                        )
                        .mappings()
                        .one()
                    )
                return dict(row)

            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(
                    transport=transport, base_url="http://creditshield.test"
                ) as client,
            ):
                context_payload = {
                    "schema_version": "decision-context.v1",
                    "data_hash": _features_hash(features),
                    "subject_ref": f"e2e02-subject-{uuid4().hex}",
                    "subject_binding_ref": f"e2e02-binding-{uuid4().hex}",
                    "product_code": "synthetic-product",
                    "profile_version": "synthetic-profile-v1",
                    "target_operation": "REGISTER_DECISION",
                    "trusted_metadata": {
                        "decision_outcome": "DECLINED",
                        "external_decision_id": f"e2e02-bank-decision-{uuid4().hex}",
                        "decision_at": datetime(2026, 1, 1, tzinfo=UTC).isoformat(),
                        "source_system": "synthetic-e2e02",
                        "official_reason_refs": [],
                        "additional_amounts": [],
                    },
                }
                context_response = await client.post(
                    "/v1/decision-contexts",
                    headers={**headers, "Idempotency-Key": context_key},
                    json=context_payload,
                )
                assert context_response.status_code == 201, context_response.text
                context_id = context_response.json()["id"]

                decision_response = await client.post(
                    "/v1/decisions",
                    headers={
                        **headers,
                        "Decision-Context-Id": context_id,
                        "Idempotency-Key": decision_key,
                    },
                    json=features,
                )
                assert decision_response.status_code == 201, decision_response.text
                decision_id = decision_response.json()["id"]

                endpoint = f"/v1/decisions/{decision_id}/explanations"
                request_headers = {**headers, "Idempotency-Key": explanation_key}
                first, second = await asyncio.gather(
                    client.post(endpoint, headers=request_headers),
                    client.post(endpoint, headers=request_headers),
                )
                assert first.status_code == second.status_code == 202, (first.text, second.text)
                first_body, second_body = first.json(), second.json()
                assert first_body["id"] == second_body["id"]
                assert first_body["decision_id"] == second_body["decision_id"] == decision_id
                assert first_body["revision_id"] == second_body["revision_id"]
                assert first_body["status"] == second_body["status"] == "QUEUED"

                # A later exact retry must return the same stable resource, not enqueue again.
                retry = await client.post(endpoint, headers=request_headers)
                assert retry.status_code == 202, retry.text
                assert retry.json()["id"] == first_body["id"]
                assert retry.json()["revision_id"] == first_body["revision_id"]

                observed = await counts(decision_id)
                assert observed == {
                    "explanations": 1,
                    "jobs": 1,
                    "idempotency_records": 1,
                    "usage_operations": 0,
                    "untouched_jobs": 1,
                }

                # Remove this permission from the integration while keeping the key active.
                # Authentication must derive the new effective grants before replay lookup.
                async with migration_engine.begin() as connection:
                    await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    await connection.execute(
                        text(
                            "UPDATE creditshield.integrations "
                            "SET permissions = CAST(:permissions AS jsonb) "
                            "WHERE id=:integration_id"
                        ),
                        {
                            "permissions": json.dumps(
                                [
                                    permission
                                    for permission in PERMISSIONS
                                    if permission != "explanations:create"
                                ]
                            ),
                            "integration_id": integration_id,
                        },
                    )
                forbidden_replay = await client.post(endpoint, headers=request_headers)
                assert forbidden_replay.status_code == 403, forbidden_replay.text
                assert forbidden_replay.json()["code"] == "PERMISSION_DENIED"
                assert await counts(decision_id) == observed
        finally:
            await key_admin_engine.dispose()
            await migration_engine.dispose()

    asyncio.run(scenario())
    global POSTGRES_SCENARIO_EXECUTED
    POSTGRES_SCENARIO_EXECUTED = True


def test_full_criterion_manifest_is_emitted_only_for_a_clean_tree() -> None:
    status = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=True,
    ).stdout
    if status.strip():
        assert not MANIFEST.exists(), "dirty-tree run must not emit PASS evidence"
        return
    if not POSTGRES_SCENARIO_EXECUTED:
        assert not MANIFEST.exists(), "PASS evidence requires the real PostgreSQL scenario to run"
        return

    tested_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, capture_output=True, check=True
    ).stdout.strip()
    registry_sha256 = hashlib.sha256(
        (ROOT / "docs/production-readiness.md").read_bytes()
    ).hexdigest()
    manifest = {
        "schema": "creditshield-criterion-evidence-v1",
        "criterion_id": "E2E-02",
        "profile": "LOCAL_OPS",
        "tested_sha": tested_sha,
        "registry_sha256": registry_sha256,
        "command": COMMAND,
        "result": "PASS",
        "coverage": "FULL_CRITERION",
        "checks": [
            (
                "Two concurrent identical ASGI createExplanation POSTs using one "
                "Idempotency-Key return the same stable explanation resource."
            ),
            "A subsequent exact retry returns the prior explanation ID and revision ID.",
            (
                "Real PostgreSQL contains exactly one explanation, one durable queued job "
                "and one createExplanation idempotency record."
            ),
            (
                "The job remains queued with zero attempts and no usage operation is "
                "created by duplicate API requests."
            ),
            (
                "Revoking explanations:create at the integration is enforced before "
                "idempotency replay; the retry returns 403 and changes no persisted counts."
            ),
        ],
        "verified_by": "tests/acceptance/test_E2E-02.py",
    }
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
