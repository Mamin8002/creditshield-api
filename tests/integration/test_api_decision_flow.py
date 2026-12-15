"""Real-PostgreSQL ASGI tests for the decision-context, decision and revision API flow."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import secrets
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from creditshield.adapters.config import Settings
from creditshield.adapters.database import SQLAlchemyDatabase
from creditshield.adapters.ops.recovery import (
    FileRecoveryJournal,
    Reconciliation,
    RestoreQuarantine,
)
from creditshield.adapters.persistence.jobs import (
    claim_next_explanation_job,
    complete_explanation_job,
)
from creditshield.adapters.persistence.models import Integration, Organization
from creditshield.api.main import create_app
from creditshield.domain.canonical_json import (
    canonical_sha256,
    decision_data_hash,
    parse_json_preserving_numbers,
)
from creditshield.worker.core_executor import CoreJobExecutor

_PERMISSIONS = [
    "contexts:write",
    "decisions:write",
    "decisions:revise",
    "explanations:read",
]


def _required_url(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.skip(f"{name} is required for API decision-flow PostgreSQL tests")
    return value


def _policy(version: str) -> dict[str, object]:
    return {
        "version": version,
        "allowed_permission_ids": ["explanation:read", "feature:read", "reason:read"],
        "allowed_source_ids": ["synthetic-bank-test"],
        "allowed_fact_fields": [
            "DebtRatio",
            "MonthlyIncome",
            "RevolvingUtilizationOfUnsecuredLines",
        ],
        "allowed_reason_codes": ["SYNTHETIC_DEBT_POLICY"],
        "allowed_risk_codes": [],
        "allowed_model_versions": [],
        "allowed_profile_versions": ["synthetic-profile-v1"],
        "allowed_catalog_versions": ["synthetic-catalog-v1"],
        "allowed_recommendation_codes": [],
        "max_raw_ratio_by_field": {"DebtRatio": "1.25"},
        "allow_official_reasons": True,
        "allow_model_factors": False,
        "editable_scenario_fields": [],
    }


def _features(*, income: int, debt_ratio: float, revolving: float) -> dict[str, object]:
    return {
        "RevolvingUtilizationOfUnsecuredLines": revolving,
        "age": 37,
        "NumberOfTime30-59DaysPastDueNotWorse": 0,
        "DebtRatio": debt_ratio,
        "MonthlyIncome": income,
        "NumberOfOpenCreditLinesAndLoans": 3,
        "NumberOfTimes90DaysLate": 0,
        "NumberRealEstateLoansOrLines": 1,
        "NumberOfTime60-89DaysPastDueNotWorse": 0,
        "NumberOfDependents": 1,
    }


def _canonical_features_hash(features: dict[str, object]) -> str:
    parsed = parse_json_preserving_numbers(json.dumps(features, separators=(",", ":")))
    return decision_data_hash(
        schema_version="creditshield.decision-features.v1",
        operation="REGISTER_DECISION",
        body=parsed,
    )


def _revision_body(
    *,
    previous_revision_id: str,
    expected_version: int,
    reason_code: str,
    features: dict[str, object],
) -> dict[str, object]:
    return {
        "previous_revision_id": previous_revision_id,
        "expected_version": expected_version,
        "reason_code": reason_code,
        "features": features,
    }


def _revision_context_hash(payload: dict[str, object]) -> str:
    parsed = parse_json_preserving_numbers(json.dumps(payload, separators=(",", ":")))
    return decision_data_hash(
        schema_version="creditshield.decision-revision.v1",
        operation="REVISE_DECISION",
        body=parsed,
    )


def _initialize_recovery_state(root: Path) -> RestoreQuarantine:
    journal = FileRecoveryJournal(root / "journal.jsonl")
    quarantine = RestoreQuarantine(root / "quarantine.json", journal)
    quarantine.quarantine("ASGI_POSTGRES_INTEGRATION_TEST")
    journal_id = f"api-flow-{uuid4().hex}"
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
def test_real_postgres_asgi_context_decision_revision_flow(tmp_path: Path) -> None:
    migration_url = _required_url("CREDITSHIELD_MIGRATION_DATABASE_URL")
    api_url = _required_url("CREDITSHIELD_API_TEST_DATABASE_URL")
    key_admin_url = _required_url("CREDITSHIELD_KEY_ADMIN_DATABASE_URL")
    worker_url = _required_url("CREDITSHIELD_WORKER_TEST_DATABASE_URL")

    async def scenario() -> None:
        migration_engine = create_async_engine(migration_url, pool_pre_ping=True)
        key_admin_engine = create_async_engine(key_admin_url, pool_pre_ping=True)
        worker_engine = create_async_engine(worker_url, pool_pre_ping=True)
        migration_sessions = async_sessionmaker(migration_engine, expire_on_commit=False)
        worker_sessions = async_sessionmaker(worker_engine, expire_on_commit=False)

        organization_id, foreign_organization_id = uuid4(), uuid4()
        integration_a, integration_b, integration_c = uuid4(), uuid4(), uuid4()
        token_a = f"cs_test_{secrets.token_hex(6)}_{secrets.token_urlsafe(32)}"
        token_b = f"cs_test_{secrets.token_hex(6)}_{secrets.token_urlsafe(32)}"
        token_c = f"cs_test_{secrets.token_hex(6)}_{secrets.token_urlsafe(32)}"
        api_pepper = "api-flow-test-pepper-" + secrets.token_hex(24)
        subject_pepper = "api-flow-subject-pepper-" + secrets.token_hex(24)
        idempotency_pepper = "api-flow-idempotency-pepper-" + secrets.token_hex(24)

        try:
            policy = _policy("synthetic-policy-v1")
            policy_json = json.dumps(policy, sort_keys=True, separators=(",", ":"))
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                session.add(
                    Organization(
                        id=organization_id,
                        slug=f"api-flow-{organization_id.hex}",
                        display_name="Synthetic API flow integration",
                    )
                )
                session.add(
                    Organization(
                        id=foreign_organization_id,
                        slug=f"api-flow-foreign-{foreign_organization_id.hex}",
                        display_name="Synthetic foreign API flow integration",
                    )
                )
                await session.flush()
                session.add_all(
                    [
                        Integration(
                            id=integration_a,
                            organization_id=organization_id,
                            name="api-flow-A",
                            environment="test",
                            permissions=_PERMISSIONS,
                        ),
                        Integration(
                            id=integration_b,
                            organization_id=organization_id,
                            name="api-flow-B",
                            environment="test",
                            permissions=_PERMISSIONS,
                        ),
                        Integration(
                            id=integration_c,
                            organization_id=foreign_organization_id,
                            name="api-flow-C",
                            environment="test",
                            permissions=_PERMISSIONS,
                        ),
                    ]
                )
                await session.flush()
                await session.execute(
                    text(
                        """
                        INSERT INTO creditshield.disclosure_policies (
                            organization_id, integration_id, version, policy_json,
                            policy_sha256, status, effective_at, expires_at,
                            actor_type, actor_id
                        )
                        SELECT :organization_id, :integration_id, :version,
                               CAST(:policy_json AS jsonb),
                               encode(
                                   sha256(
                                       convert_to(
                                           CAST(CAST(:policy_json AS jsonb) AS text),
                                           'UTF8'
                                       )
                                   ),
                                   'hex'
                               ),
                               'ACTIVE', now() - interval '1 minute', NULL,
                               'ADMIN', 'synthetic-asgi-integration-test'
                        """
                    ),
                    {
                        "organization_id": organization_id,
                        "integration_id": integration_a,
                        "version": "synthetic-policy-v1",
                        "policy_json": policy_json,
                    },
                )
                await session.execute(
                    text(
                        """
                        INSERT INTO creditshield.disclosure_policies (
                            organization_id, integration_id, version, policy_json,
                            policy_sha256, status, effective_at, expires_at,
                            actor_type, actor_id
                        )
                        SELECT :organization_id, :integration_id, :version,
                               CAST(:policy_json AS jsonb),
                               encode(
                                   sha256(
                                       convert_to(
                                           CAST(CAST(:policy_json AS jsonb) AS text),
                                           'UTF8'
                                       )
                                   ),
                                   'hex'
                               ),
                               'ACTIVE', now() - interval '1 minute', NULL,
                               'ADMIN', 'synthetic-asgi-integration-test'
                        """
                    ),
                    {
                        "organization_id": foreign_organization_id,
                        "integration_id": integration_c,
                        "version": "synthetic-policy-v1",
                        "policy_json": policy_json,
                    },
                )

            async with key_admin_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_key_admin"))
                for integration_id, token in (
                    (integration_a, token_a),
                    (integration_b, token_b),
                    (integration_c, token_c),
                ):
                    token_organization_id = (
                        foreign_organization_id
                        if integration_id == integration_c
                        else organization_id
                    )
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
                            "organization_id": token_organization_id,
                            "integration_id": integration_id,
                            "key_prefix": "_".join(token.split("_")[:3]),
                            "verification_hash": hmac.new(
                                api_pepper.encode(), token.encode("ascii"), hashlib.sha256
                            ).digest(),
                            "token_digest": hashlib.sha256(token.encode("ascii")).digest(),
                            "permissions": json.dumps(_PERMISSIONS),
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
            app = create_app(
                settings=settings,
                recovery_quarantine=_initialize_recovery_state(tmp_path / "recovery"),
            )
            transport = httpx.ASGITransport(app=app)
            features_v1 = _features(income=62_000, debt_ratio=0.42, revolving=0.73)
            features_v2 = _features(income=64_000, debt_ratio=0.39, revolving=0.70)
            features_v3 = _features(income=66_000, debt_ratio=0.36, revolving=0.68)
            headers_a = {"Authorization": f"Bearer {token_a}"}
            headers_b = {"Authorization": f"Bearer {token_b}"}
            headers_c = {"Authorization": f"Bearer {token_c}"}

            async def resources_for_revision(revision_id: str) -> tuple[str, str]:
                async with migration_engine.begin() as connection:
                    await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    row = (
                        await connection.execute(
                            text(
                                """
                                SELECT explanation.id AS explanation_id, job.id AS job_id
                                FROM creditshield.explanations AS explanation
                                JOIN creditshield.explanation_jobs AS job
                                  ON job.organization_id = explanation.organization_id
                                 AND job.explanation_id = explanation.id
                                 AND job.subject_id = explanation.subject_id
                                WHERE explanation.revision_id = :revision_id
                                """
                            ),
                            {"revision_id": revision_id},
                        )
                    ).one()
                return str(row.explanation_id), str(row.job_id)

            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(
                    transport=transport, base_url="http://creditshield.test"
                ) as client,
            ):

                async def register_context(
                    *,
                    features: dict[str, object],
                    operation: str,
                    idempotency_key: str,
                    decision_id: str | None = None,
                    revision_payload: dict[str, object] | None = None,
                    feature_evidence: list[dict[str, object]] | None = None,
                    official_reason_refs: list[dict[str, object]] | None = None,
                    headers: dict[str, str] = headers_a,
                ) -> str:
                    if operation == "REGISTER_DECISION":
                        body_hash = _canonical_features_hash(features)
                    else:
                        assert revision_payload is not None
                        body_hash = _revision_context_hash(revision_payload)
                    payload: dict[str, object] = {
                        "schema_version": "decision-context.v1",
                        "data_hash": body_hash,
                        "subject_ref": "synthetic-bank-subject-001",
                        "subject_binding_ref": "synthetic-bank-binding-001",
                        "product_code": "synthetic-product",
                        "profile_version": "synthetic-profile-v1",
                        "target_operation": operation,
                        "trusted_metadata": {
                            "decision_outcome": "DECLINED",
                            "external_decision_id": (
                                f"bank-decision-{idempotency_key}"
                                if operation == "REGISTER_DECISION"
                                else None
                            ),
                            "decision_at": datetime(2026, 12, 15, tzinfo=UTC).isoformat(),
                            "source_system": "synthetic-bank-test",
                            "official_reason_refs": official_reason_refs or [],
                            "additional_amounts": [],
                            "feature_evidence": feature_evidence or [],
                        },
                    }
                    if operation == "REVISE_DECISION":
                        payload["related_decision_id"] = decision_id
                    response = await client.post(
                        "/v1/decision-contexts",
                        headers={
                            **headers,
                            "Idempotency-Key": idempotency_key,
                        },
                        json=payload,
                    )
                    assert response.status_code == 201, response.text
                    context_id = response.json()["id"]
                    assert isinstance(context_id, str)
                    return context_id

                async def create_decision(
                    context_id: str,
                    features: dict[str, object],
                    idempotency_key: str,
                    *,
                    headers: dict[str, str] = headers_a,
                ) -> httpx.Response:
                    return await client.post(
                        "/v1/decisions",
                        headers={
                            **headers,
                            "Decision-Context-Id": context_id,
                            "Idempotency-Key": idempotency_key,
                        },
                        json=features,
                    )

                initial_feature_evidence = [
                    {
                        "field": field,
                        "source_ref": f"synthetic-source-{field}",
                        "observed_at": "2026-12-01T10:30:00+03:00",
                        "resource_version": "bank-ledger-v1",
                        "permission_id": "feature:read",
                        "catalog_version": "synthetic-catalog-v1",
                        "title": f"Банковский факт {field}",
                        "explanation": "Значение подтверждено банковской записью.",
                        "unit": "percent"
                        if field in {"DebtRatio", "RevolvingUtilizationOfUnsecuredLines"}
                        else None,
                    }
                    for field in (
                        "DebtRatio",
                        "MonthlyIncome",
                        "RevolvingUtilizationOfUnsecuredLines",
                    )
                ]
                initial_official_reason_refs = [
                    {
                        "code": "SYNTHETIC_DEBT_POLICY",
                        "catalog_version": "synthetic-catalog-v1",
                        "source_record_ref": "synthetic-bank-reason-001",
                        "title": "Банковское основание",
                        "explanation": "Банк указал это основание в своём решении.",
                        "observed_at": "2026-12-01T10:30:00+03:00",
                        "resource_version": "bank-reason-ledger-v1",
                        "permission_id": "reason:read",
                    }
                ]
                initial_context = await register_context(
                    features=features_v1,
                    operation="REGISTER_DECISION",
                    idempotency_key="context-register-001",
                    feature_evidence=initial_feature_evidence,
                    official_reason_refs=initial_official_reason_refs,
                )
                context_replay = await register_context(
                    features=features_v1,
                    operation="REGISTER_DECISION",
                    idempotency_key="context-register-001",
                    feature_evidence=initial_feature_evidence,
                    official_reason_refs=initial_official_reason_refs,
                )
                assert context_replay == initial_context

                # A different feature vector cannot be registered against
                # the immutable context hash, even though its schema is valid.
                mismatch = await create_decision(
                    initial_context, features_v2, "decision-register-001"
                )
                assert mismatch.status_code == 422

                created = await create_decision(
                    initial_context, features_v1, "decision-register-001"
                )
                assert created.status_code == 201, created.text
                first = created.json()
                assert first["revision_version"] == 1
                first_explanation_id, first_job_id = await resources_for_revision(
                    first["revision_id"]
                )

                async def evidence_for_revision(revision_id: str) -> list[object]:
                    async with migration_engine.begin() as connection:
                        await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
                        rows = await connection.execute(
                            text(
                                """SELECT evidence_type, source_ref, field_names, observed_at,
                                          resource_version, permission_code, evidence_hash
                                   FROM creditshield.evidence_records
                                   WHERE revision_id = :revision_id
                                   ORDER BY source_ref"""
                            ),
                            {"revision_id": revision_id},
                        )
                    return list(rows.mappings().all())

                initial_evidence = await evidence_for_revision(first["revision_id"])
                assert len(initial_evidence) == 4
                feature_evidence_rows = [
                    row for row in initial_evidence if row["evidence_type"] == "BANK_FEATURE_FIELD"
                ]
                official_reason_rows = [
                    row
                    for row in initial_evidence
                    if row["evidence_type"] == "BANK_OFFICIAL_REASON"
                ]
                assert len(feature_evidence_rows) == 3
                assert {row["field_names"][0] for row in feature_evidence_rows} == {
                    "DebtRatio",
                    "MonthlyIncome",
                    "RevolvingUtilizationOfUnsecuredLines",
                }
                assert len(official_reason_rows) == 1
                assert official_reason_rows[0]["field_names"] == ["official_reason_code"]
                for row in initial_evidence:
                    if row["evidence_type"] == "BANK_FEATURE_FIELD":
                        assert row["resource_version"] == "bank-ledger-v1"
                        assert row["permission_code"] == "feature:read"
                        assert row["observed_at"].isoformat() == "2026-12-01T07:30:00+00:00"
                        field = row["field_names"][0]
                        parsed_value = parse_json_preserving_numbers(
                            json.dumps({"value": features_v1[field]}, separators=(",", ":"))
                        )["value"]
                        expected_hash = canonical_sha256(
                            {
                                "schema": "creditshield.bank-feature-evidence.v1",
                                "revision_id": first["revision_id"],
                                "source_system": "synthetic-bank-test",
                                "field": field,
                                "value_hash": canonical_sha256(parsed_value),
                                "source_ref": f"synthetic-source-{field}",
                                "observed_at": "2026-12-01T07:30:00+00:00",
                                "resource_version": "bank-ledger-v1",
                                "permission_id": "feature:read",
                                "catalog_version": "synthetic-catalog-v1",
                                "title": f"Банковский факт {field}",
                                "explanation": "Значение подтверждено банковской записью.",
                                "unit": "percent"
                                if field in {"DebtRatio", "RevolvingUtilizationOfUnsecuredLines"}
                                else None,
                            }
                        )
                        assert row["evidence_hash"] == expected_hash
                    else:
                        assert row["evidence_type"] == "BANK_OFFICIAL_REASON"
                        assert row["field_names"] == ["official_reason_code"]
                        assert row["source_ref"] == "synthetic-bank-reason-001"
                        assert row["resource_version"] == "bank-reason-ledger-v1"
                        assert row["permission_code"] == "reason:read"
                        assert row["observed_at"].isoformat() == "2026-12-01T07:30:00+00:00"
                        assert row["evidence_hash"] == canonical_sha256(
                            {
                                "schema": "creditshield.bank-official-reason-evidence.v1",
                                "revision_id": first["revision_id"],
                                "source_system": "synthetic-bank-test",
                                "code": "SYNTHETIC_DEBT_POLICY",
                                "catalog_version": "synthetic-catalog-v1",
                                "title": "Банковское основание",
                                "explanation": "Банк указал это основание в своём решении.",
                                "source_ref": "synthetic-bank-reason-001",
                                "observed_at": "2026-12-01T07:30:00+00:00",
                                "resource_version": "bank-reason-ledger-v1",
                                "permission_id": "reason:read",
                            }
                        )

                # Execute the first queued job through the same deterministic
                # Core worker adapter used by the local worker process. This
                # exercises trusted provenance, current policy, typed persistence,
                # fenced completion and the authenticated HTTP read in one flow.
                async with migration_engine.begin() as connection:
                    await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    await connection.execute(
                        text(
                            "UPDATE creditshield.explanation_jobs "
                            "SET available_at=TIMESTAMPTZ '1800-01-01 00:00:00+00' "
                            "WHERE id=:job_id AND status='QUEUED'"
                        ),
                        {"job_id": first_job_id},
                    )
                core_worker = SQLAlchemyDatabase(worker_engine, role="worker")
                core_worker_id = f"api-flow-core-{uuid4().hex}"
                async with worker_sessions() as session, session.begin():
                    first_claim = await claim_next_explanation_job(
                        session, worker_id=core_worker_id, lease_seconds=60
                    )
                assert first_claim is not None
                assert str(first_claim.job_id) == first_job_id
                async with core_worker.worker_transaction(
                    job_id=first_claim.job_id, worker_id=core_worker_id
                ) as session:
                    receipt = await CoreJobExecutor().execute(session, first_claim)
                    assert receipt.result_kind == "client_projection"
                    assert receipt.source == "deterministic_core"
                    assert receipt.projection_verified is True
                    await complete_explanation_job(
                        session,
                        job=first_claim,
                        worker_id=core_worker_id,
                        final_status="DONE",
                    )

                first_read = await client.get(
                    f"/v1/explanations/{first_explanation_id}", headers=headers_a
                )
                assert first_read.status_code == 200, first_read.text
                first_projection = first_read.json()["projection"]
                assert first_read.json()["status"] == "COMPLETED"
                assert first_projection["mode"] == "VERIFIED"
                assert [item["code"] for item in first_projection["official_reasons"]] == [
                    "SYNTHETIC_DEBT_POLICY"
                ]
                assert {item["field"] for item in first_projection["facts"]} == {
                    "DebtRatio",
                    "MonthlyIncome",
                    "RevolvingUtilizationOfUnsecuredLines",
                }
                assert first_projection["risk_factors"] == []
                assert first_projection["capabilities"] == {
                    "risk_simulation": False,
                    "bank_decision_simulation": False,
                }
                assert "evidence_hash" not in first_read.text
                assert "source_ref" not in first_read.text
                assert "Банк указал это основание в своём решении." in first_projection["summary"]

                replay = await create_decision(
                    initial_context, features_v1, "decision-register-001"
                )
                assert replay.status_code == 201
                assert replay.json()["id"] == first["id"]
                assert replay.json()["revision_id"] == first["revision_id"]

                alternate_context = await register_context(
                    features=features_v2,
                    operation="REGISTER_DECISION",
                    idempotency_key="context-register-002",
                )
                changed_body = await create_decision(
                    alternate_context, features_v2, "decision-register-001"
                )
                assert changed_body.status_code == 409

                async def create_revision(
                    *,
                    features: dict[str, object],
                    expected_version: int,
                    previous_revision_id: str,
                    context_key: str,
                    revision_key: str,
                    feature_evidence: list[dict[str, object]] | None = None,
                    official_reason_refs: list[dict[str, object]] | None = None,
                ) -> tuple[httpx.Response, str]:
                    payload = _revision_body(
                        previous_revision_id=previous_revision_id,
                        expected_version=expected_version,
                        reason_code="BANK_DATA_CORRECTION",
                        features=features,
                    )
                    context_id = await register_context(
                        features=features,
                        operation="REVISE_DECISION",
                        idempotency_key=context_key,
                        decision_id=first["id"],
                        revision_payload=payload,
                        feature_evidence=feature_evidence,
                        official_reason_refs=official_reason_refs,
                    )
                    response = await client.post(
                        f"/v1/decisions/{first['id']}/revisions",
                        headers={
                            **headers_a,
                            "Decision-Context-Id": context_id,
                            "Idempotency-Key": revision_key,
                        },
                        json=payload,
                    )
                    return response, context_id

                revision_one, revision_one_context = await create_revision(
                    features=features_v2,
                    expected_version=1,
                    previous_revision_id=first["revision_id"],
                    context_key="context-revise-001",
                    revision_key="revision-001",
                    feature_evidence=[
                        {
                            "field": "DebtRatio",
                            "source_ref": "synthetic-correction-debt-ratio",
                            "observed_at": "2026-12-02T11:45:00Z",
                            "resource_version": "bank-ledger-v2",
                            "permission_id": "feature:read:corrected",
                        }
                    ],
                    official_reason_refs=[
                        {
                            "code": "SYNTHETIC_DEBT_POLICY_CORRECTED",
                            "catalog_version": "synthetic-catalog-v1",
                            "source_record_ref": "synthetic-bank-reason-correction-001",
                            "title": "Исправленное банковское основание",
                            "explanation": "Банк подтвердил исправленное основание решения.",
                            "observed_at": "2026-12-02T11:45:00Z",
                            "resource_version": "bank-reason-ledger-v2",
                            "permission_id": "reason:read:corrected",
                        }
                    ],
                )
                assert revision_one.status_code == 201, revision_one.text
                revision_one_body = revision_one.json()
                assert revision_one_body["revision_version"] == 2
                revision_one_evidence = await evidence_for_revision(
                    revision_one_body["revision_id"]
                )
                assert len(revision_one_evidence) == 2
                corrected_evidence = next(
                    row
                    for row in revision_one_evidence
                    if row["evidence_type"] == "BANK_FEATURE_FIELD"
                )
                assert corrected_evidence["field_names"] == ["DebtRatio"]
                assert corrected_evidence["source_ref"] == "synthetic-correction-debt-ratio"
                assert corrected_evidence["permission_code"] == "feature:read:corrected"
                assert corrected_evidence["resource_version"] == "bank-ledger-v2"
                assert corrected_evidence["observed_at"].isoformat() == "2026-12-02T11:45:00+00:00"
                corrected_value = parse_json_preserving_numbers(
                    json.dumps({"value": features_v2["DebtRatio"]}, separators=(",", ":"))
                )["value"]
                assert corrected_evidence["evidence_hash"] == canonical_sha256(
                    {
                        "schema": "creditshield.bank-feature-evidence.v1",
                        "revision_id": revision_one_body["revision_id"],
                        "source_system": "synthetic-bank-test",
                        "field": "DebtRatio",
                        "value_hash": canonical_sha256(corrected_value),
                        "source_ref": "synthetic-correction-debt-ratio",
                        "observed_at": "2026-12-02T11:45:00+00:00",
                        "resource_version": "bank-ledger-v2",
                        "permission_id": "feature:read:corrected",
                    }
                )
                corrected_reason = next(
                    row
                    for row in revision_one_evidence
                    if row["evidence_type"] == "BANK_OFFICIAL_REASON"
                )
                assert corrected_reason["field_names"] == ["official_reason_code"]
                assert corrected_reason["source_ref"] == "synthetic-bank-reason-correction-001"
                assert corrected_reason["permission_code"] == "reason:read:corrected"
                assert corrected_reason["resource_version"] == "bank-reason-ledger-v2"
                assert corrected_reason["observed_at"].isoformat() == "2026-12-02T11:45:00+00:00"
                assert corrected_reason["evidence_hash"] == canonical_sha256(
                    {
                        "schema": "creditshield.bank-official-reason-evidence.v1",
                        "revision_id": revision_one_body["revision_id"],
                        "source_system": "synthetic-bank-test",
                        "code": "SYNTHETIC_DEBT_POLICY_CORRECTED",
                        "catalog_version": "synthetic-catalog-v1",
                        "title": "Исправленное банковское основание",
                        "explanation": "Банк подтвердил исправленное основание решения.",
                        "source_ref": "synthetic-bank-reason-correction-001",
                        "observed_at": "2026-12-02T11:45:00+00:00",
                        "resource_version": "bank-reason-ledger-v2",
                        "permission_id": "reason:read:corrected",
                    }
                )

                revision_two, _revision_two_context = await create_revision(
                    features=features_v3,
                    expected_version=2,
                    previous_revision_id=revision_one_body["revision_id"],
                    context_key="context-revise-002",
                    revision_key="revision-002",
                )
                assert revision_two.status_code == 201, revision_two.text
                assert revision_two.json()["revision_version"] == 3
                assert await evidence_for_revision(revision_two.json()["revision_id"]) == []
                assert await evidence_for_revision(first["revision_id"]) == initial_evidence
                assert (
                    await evidence_for_revision(revision_one_body["revision_id"])
                    == revision_one_evidence
                )

                # Both corrections observe the same version-3 precondition and
                # race through independent authenticated PostgreSQL transactions.
                features_v4 = _features(income=68_000, debt_ratio=0.34, revolving=0.65)
                features_v5 = _features(income=70_000, debt_ratio=0.32, revolving=0.63)
                competing_payloads = [
                    _revision_body(
                        previous_revision_id=revision_two.json()["revision_id"],
                        expected_version=3,
                        reason_code="BANK_DATA_CORRECTION",
                        features=features_v4,
                    ),
                    _revision_body(
                        previous_revision_id=revision_two.json()["revision_id"],
                        expected_version=3,
                        reason_code="BANK_DATA_CORRECTION",
                        features=features_v5,
                    ),
                ]
                competing_contexts = [
                    await register_context(
                        features=features_v4,
                        operation="REVISE_DECISION",
                        idempotency_key="context-revise-race-001",
                        decision_id=first["id"],
                        revision_payload=competing_payloads[0],
                    ),
                    await register_context(
                        features=features_v5,
                        operation="REVISE_DECISION",
                        idempotency_key="context-revise-race-002",
                        decision_id=first["id"],
                        revision_payload=competing_payloads[1],
                    ),
                ]

                async def submit_competing_revision(
                    payload: dict[str, object], context_id: str, key: str
                ) -> httpx.Response:
                    return await client.post(
                        f"/v1/decisions/{first['id']}/revisions",
                        headers={
                            **headers_a,
                            "Decision-Context-Id": context_id,
                            "Idempotency-Key": key,
                        },
                        json=payload,
                    )

                competing_results = await asyncio.gather(
                    submit_competing_revision(
                        competing_payloads[0], competing_contexts[0], "revision-race-001"
                    ),
                    submit_competing_revision(
                        competing_payloads[1], competing_contexts[1], "revision-race-002"
                    ),
                )
                assert sorted(result.status_code for result in competing_results) == [201, 409]
                conflict = next(result for result in competing_results if result.status_code == 409)
                assert conflict.json()["code"] == "REVISION_CONFLICT"
                winning_revision = next(
                    result.json() for result in competing_results if result.status_code == 201
                )
                assert winning_revision["revision_version"] == 4

                # Replaying the first correction after a later correction
                # must return its original immutable revision, not the latest.
                # The idempotency record is keyed to the original context.
                # Reuse that immutable context after the later correction.
                replay_original = await client.post(
                    f"/v1/decisions/{first['id']}/revisions",
                    headers={
                        **headers_a,
                        "Decision-Context-Id": revision_one_context,
                        "Idempotency-Key": "revision-001",
                    },
                    json=_revision_body(
                        previous_revision_id=first["revision_id"],
                        expected_version=1,
                        reason_code="BANK_DATA_CORRECTION",
                        features=features_v2,
                    ),
                )
                assert replay_original.status_code == 201, replay_original.text
                assert replay_original.json()["revision_id"] == revision_one_body["revision_id"]
                assert replay_original.json()["revision_version"] == 2

                # Historical reads remain available but explicitly report that
                # the original explanation has been superseded.
                stale_read = await client.get(
                    f"/v1/explanations/{first_explanation_id}", headers=headers_a
                )
                assert stale_read.status_code == 200, stale_read.text
                assert stale_read.json()["status"] == "SUPERSEDED"
                assert stale_read.json()["revision_id"] == first["revision_id"]

                # Claiming work performs the database stale-revision sweep before
                # selecting a job. Superseded jobs must never be returned.
                _latest_explanation_id, latest_job_id = await resources_for_revision(
                    winning_revision["revision_id"]
                )
                # This runner shares one disposable database across integration
                # tests. Give this fixture's current job a deterministic priority
                # so the global worker queue claims this row even when another
                # unrelated test left a pending job behind.
                async with migration_engine.begin() as connection:
                    await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    updated = await connection.execute(
                        text(
                            """UPDATE creditshield.explanation_jobs
                               SET available_at = TIMESTAMPTZ '1800-01-01 00:00:00+00'
                               WHERE id = :job_id AND status = 'QUEUED'"""
                        ),
                        {"job_id": latest_job_id},
                    )
                    assert updated.rowcount == 1
                worker_id = f"api-flow-test-{uuid4().hex}"
                async with worker_sessions() as session, session.begin():
                    claimed = await claim_next_explanation_job(
                        session, worker_id=worker_id, lease_seconds=30
                    )
                assert claimed is not None
                assert str(claimed.job_id) == latest_job_id
                async with migration_engine.begin() as connection:
                    await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    stale_jobs = (
                        await connection.execute(
                            text(
                                """
                                SELECT job.id, job.status, job.last_error_code
                                FROM creditshield.explanation_jobs AS job
                                JOIN creditshield.explanations AS explanation
                                  ON explanation.organization_id = job.organization_id
                                 AND explanation.id = job.explanation_id
                                 AND explanation.subject_id = job.subject_id
                                WHERE explanation.decision_id = :decision_id
                                  AND explanation.revision_id <> :current_revision_id
                                ORDER BY explanation.created_at
                                """
                            ),
                            {
                                "decision_id": first["id"],
                                "current_revision_id": winning_revision["revision_id"],
                            },
                        )
                    ).all()
                assert stale_jobs
                assert first_job_id in {str(job_id) for job_id, _status, _error in stale_jobs}
                # The first revision was already completed by the Core worker
                # above. Its historical result remains immutable/DONE, while
                # work that had not completed is fenced as superseded.
                assert next(
                    (status, error_code)
                    for job_id, status, error_code in stale_jobs
                    if str(job_id) == first_job_id
                ) == ("DONE", None)
                assert all(
                    status == "SUPERSEDED" and error_code == "REVISION_SUPERSEDED"
                    for job_id, status, error_code in stale_jobs
                    if str(job_id) != first_job_id
                )
                # The queue rows belong only to this synthetic flow. Delete them
                # after asserting fencing so later PostgreSQL tests start clean.
                async with migration_engine.begin() as connection:
                    await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    await connection.execute(
                        text(
                            """DELETE FROM creditshield.explanation_jobs AS job
                               USING creditshield.explanations AS explanation
                               WHERE job.organization_id = explanation.organization_id
                                 AND job.explanation_id = explanation.id
                                 AND job.subject_id = explanation.subject_id
                                 AND explanation.decision_id = :decision_id"""
                        ),
                        {"decision_id": first["id"]},
                    )

                # A second integration in the same organization cannot use
                # another integration's decision context.
                foreign = await create_decision(
                    initial_context,
                    features_v1,
                    "foreign-context-attempt",
                    headers=headers_b,
                )
                assert foreign.status_code in {403, 404}, foreign.text

                # The same resource-binding rules also hide a decision created
                # by an integration belonging to a different organization.
                foreign_context = await register_context(
                    features=features_v1,
                    operation="REGISTER_DECISION",
                    idempotency_key="context-foreign-organization",
                    headers=headers_c,
                )
                foreign_decision = await create_decision(
                    foreign_context,
                    features_v1,
                    "decision-foreign-organization",
                    headers=headers_c,
                )
                assert foreign_decision.status_code == 201, foreign_decision.text
                foreign_explanation_id, foreign_job_id = await resources_for_revision(
                    foreign_decision.json()["revision_id"]
                )
                cross_organization_read = await client.get(
                    f"/v1/explanations/{foreign_explanation_id}", headers=headers_a
                )
                assert cross_organization_read.status_code in {403, 404}
                assert foreign_decision.json()["id"] not in cross_organization_read.text
                async with migration_engine.begin() as connection:
                    await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    deleted = await connection.execute(
                        text("DELETE FROM creditshield.explanation_jobs WHERE id=:job_id"),
                        {"job_id": foreign_job_id},
                    )
                    assert deleted.rowcount == 1

            # The test deliberately inserts no Qwen output and expects no
            # delivery/outbox event: API acceptance is independent of model work.
        finally:
            await worker_engine.dispose()
            await key_admin_engine.dispose()
            await migration_engine.dispose()

    asyncio.run(scenario())
