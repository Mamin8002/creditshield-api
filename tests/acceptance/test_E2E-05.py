"""Normative E2E-05: active v1 disclosure policy yields a neutral empty result."""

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
from alembic.config import Config
from alembic.script import ScriptDirectory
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
MANIFEST = ROOT / "artifacts/evidence/full-criterion/E2E-05-LOCAL_OPS.json"
COMMAND = "make acceptance ID=E2E-05 PROFILE=LOCAL_OPS"
PERMISSIONS = ["contexts:write", "decisions:write", "explanations:create", "explanations:read"]
POSTGRES_SCENARIO_EXECUTED = False


def _database_url(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.skip(f"{name} is required for real-PostgreSQL E2E-05")
    return value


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


def _empty_policy() -> dict[str, object]:
    return {
        "version": "e2e05-policy-v1",
        "allowed_permission_ids": [],
        "allowed_source_ids": [],
        "allowed_fact_fields": [],
        "allowed_reason_codes": [],
        "allowed_risk_codes": [],
        "allowed_model_versions": [],
        "allowed_profile_versions": [],
        "allowed_catalog_versions": [],
        "allowed_recommendation_codes": [],
        "max_raw_ratio_by_field": {},
        "allow_official_reasons": False,
        "allow_model_factors": False,
        "editable_scenario_fields": [],
    }


def _recovery(root: Path) -> RestoreQuarantine:
    journal = FileRecoveryJournal(root / "journal.jsonl")
    quarantine = RestoreQuarantine(root / "quarantine.json", journal)
    quarantine.quarantine("E2E_05_SYNTHETIC_ACCEPTANCE")
    journal_id = f"e2e05-{uuid4().hex}"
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
def test_real_postgres_asgi_get_is_neutral_under_empty_v1_policy(tmp_path: Path) -> None:
    migration_url = _database_url("CREDITSHIELD_MIGRATION_DATABASE_URL")
    api_url = _database_url("CREDITSHIELD_API_TEST_DATABASE_URL")
    key_admin_url = _database_url("CREDITSHIELD_KEY_ADMIN_DATABASE_URL")
    worker_url = _database_url("CREDITSHIELD_WORKER_TEST_DATABASE_URL")

    async def scenario() -> None:
        migration_engine = create_async_engine(migration_url, pool_pre_ping=True)
        key_admin_engine = create_async_engine(key_admin_url, pool_pre_ping=True)
        migration_sessions = async_sessionmaker(migration_engine, expire_on_commit=False)
        organization_id, integration_id = uuid4(), uuid4()
        token = f"cs_test_{secrets.token_hex(6)}_{secrets.token_urlsafe(32)}"
        api_pepper = "e2e05-api-pepper-" + secrets.token_hex(24)
        subject_pepper = "e2e05-subject-pepper-" + secrets.token_hex(24)
        idempotency_pepper = "e2e05-idempotency-pepper-" + secrets.token_hex(24)
        try:
            # The runner must point at a database that has the complete current schema.
            config = Config(str(ROOT / "alembic.ini"))
            config.set_main_option("script_location", str(ROOT / "alembic"))
            expected_revision = ScriptDirectory.from_config(config).get_current_head()
            async with migration_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
                actual_revision = await connection.scalar(
                    text("SELECT version_num FROM alembic_version")
                )
                assert actual_revision == expected_revision, (
                    "E2E-05 requires a freshly migrated PostgreSQL database at Alembic head"
                )

            policy_json = json.dumps(_empty_policy(), sort_keys=True, separators=(",", ":"))
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                session.add(
                    Organization(
                        id=organization_id,
                        slug=f"e2e05-{organization_id.hex}",
                        display_name="Synthetic E2E-05 acceptance",
                    )
                )
                await session.flush()
                session.add(
                    Integration(
                        id=integration_id,
                        organization_id=organization_id,
                        name="e2e05-synthetic",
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
                            :organization_id, :integration_id, 'e2e05-policy-v1',
                            CAST(:policy_json AS jsonb),
                            encode(
                                sha256(
                                    convert_to(
                                        CAST(CAST(:policy_json AS jsonb) AS text), 'UTF8'
                                    )
                                ),
                                'hex'
                            ),
                            'ACTIVE', now() - interval '1 minute', NULL, 'ADMIN', 'e2e05-test'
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
            subject_ref = f"e2e05-subject-{uuid4().hex}"
            context_response: httpx.Response
            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(
                    transport=transport, base_url="http://creditshield.test"
                ) as client,
            ):
                context_response = await client.post(
                    "/v1/decision-contexts",
                    headers={**headers, "Idempotency-Key": f"e2e05-context-{uuid4().hex}"},
                    json={
                        "schema_version": "decision-context.v1",
                        "data_hash": _features_hash(features),
                        "subject_ref": subject_ref,
                        "subject_binding_ref": f"e2e05-binding-{uuid4().hex}",
                        "product_code": "synthetic-product",
                        "profile_version": "synthetic-profile-v1",
                        "target_operation": "REGISTER_DECISION",
                        "trusted_metadata": {
                            "decision_outcome": "DECLINED",
                            "external_decision_id": f"e2e05-bank-decision-{uuid4().hex}",
                            "decision_at": datetime(2026, 1, 1, tzinfo=UTC).isoformat(),
                            "source_system": "synthetic-e2e05",
                            "official_reason_refs": [],
                            "additional_amounts": [],
                        },
                    },
                )
                assert context_response.status_code == 201, context_response.text
                context_id = context_response.json()["id"]
                decision_response = await client.post(
                    "/v1/decisions",
                    headers={
                        **headers,
                        "Decision-Context-Id": context_id,
                        "Idempotency-Key": f"e2e05-decision-{uuid4().hex}",
                    },
                    json=features,
                )
                assert decision_response.status_code == 201, decision_response.text
                decision_id = decision_response.json()["id"]
                explanation_response = await client.post(
                    f"/v1/decisions/{decision_id}/explanations",
                    headers={**headers, "Idempotency-Key": f"e2e05-explanation-{uuid4().hex}"},
                )
                assert explanation_response.status_code == 202, explanation_response.text
                explanation_id = explanation_response.json()["id"]
                revision_id = explanation_response.json()["revision_id"]

                # Synthetic candidate is deliberately validly bound to the same current
                # revision, but GET must not serialize opaque projection JSON.
                candidate_id = uuid4()
                candidate = {
                    "official_reasons": [{"code": "SYNTHETIC_HIDDEN", "status": "CONFIRMED"}],
                    "risk_factors": [{"code": "SYNTHETIC_HIDDEN_RISK"}],
                    "facts": [{"field": "DebtRatio", "value": "0.42"}],
                    "recommendations": [{"code": "SYNTHETIC_ACTION"}],
                }
                async with migration_engine.begin() as connection:
                    await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
                    await connection.execute(
                        text(
                            """
                            UPDATE creditshield.explanations
                            SET status='COMPLETED', result_version=1
                            WHERE id=CAST(:explanation_id AS uuid)
                            """
                        ),
                        {"explanation_id": explanation_id},
                    )
                    await connection.execute(
                        text(
                            """
                            INSERT INTO creditshield.projections (
                                id, organization_id, subject_id, explanation_id,
                                result_version, rule_version, mode, projection, projection_hash
                            )
                            SELECT :projection_id, e.organization_id, e.subject_id, e.id,
                                   1, 'synthetic-candidate-v1', 'FACTS_ONLY',
                                   CAST(:projection AS jsonb), :projection_hash
                            FROM creditshield.explanations e
                            WHERE e.id=CAST(:explanation_id AS uuid)
                            """
                        ),
                        {
                            "projection_id": candidate_id,
                            "projection": json.dumps(candidate, sort_keys=True),
                            "projection_hash": hashlib.sha256(
                                json.dumps(
                                    candidate, sort_keys=True, separators=(",", ":")
                                ).encode()
                            ).hexdigest(),
                            "explanation_id": explanation_id,
                        },
                    )

                async def persisted_state() -> dict[str, object]:
                    async with migration_engine.begin() as connection:
                        await connection.execute(text("SET LOCAL ROLE creditshield_migrator"))
                        row = (
                            (
                                await connection.execute(
                                    text(
                                        """
                                    SELECT d.current_revision_id, r.id AS revision_id,
                                           r.data_hash, r.feature_snapshot,
                                           (SELECT count(*) FROM creditshield.delivery_tokens t
                                            WHERE t.explanation_id=e.id) AS delivery_tokens,
                                           (SELECT count(*) FROM creditshield.delivery_receipts dr
                                            WHERE dr.explanation_id=e.id) AS delivery_receipts,
                                           (SELECT count(*) FROM creditshield.usage_operations u
                                            WHERE u.decision_id=d.id) AS usage_operations,
                                           (SELECT count(*) FROM creditshield.outbox_events o
                                            WHERE o.event_type='explanation.ready'
                                              AND o.payload->>'explanation_id'=e.id::text)
                                             AS ready_events
                                    FROM creditshield.decisions d
                                    JOIN creditshield.decision_revisions r
                                      ON r.id=d.current_revision_id AND r.decision_id=d.id
                                    JOIN creditshield.explanations e
                                      ON e.decision_id=d.id AND e.revision_id=r.id
                                    WHERE d.id=CAST(:decision_id AS uuid)
                                      AND e.id=CAST(:explanation_id AS uuid)
                                    """
                                    ),
                                    {"decision_id": decision_id, "explanation_id": explanation_id},
                                )
                            )
                            .mappings()
                            .one()
                        )
                        return dict(row)

                before = await persisted_state()
                assert str(before["current_revision_id"]) == revision_id
                assert str(before["revision_id"]) == revision_id
                assert before["delivery_tokens"] == 0
                assert before["delivery_receipts"] == 0
                assert before["usage_operations"] == 0
                assert before["ready_events"] == 0

                response = await client.get(f"/v1/explanations/{explanation_id}", headers=headers)
                assert response.status_code == 200, (
                    "explanations:read must remain granted; LIMITED is not an authorization error: "
                    f"{response.status_code} {response.text}"
                )
                body = response.json()
                assert body["status"] == "LIMITED"
                assert body["terminal"] is True
                projection = body["projection"]
                assert projection["id"] == str(candidate_id)
                assert projection["status"] == "LIMITED"
                assert projection["mode"] is None
                assert projection["official_reasons"] == []
                assert projection["official_reason_status"] == "UNAVAILABLE"
                assert projection["facts"] == []
                assert projection["risk_factors"] == []
                assert projection["recommendations"] == []
                assert "delivery" not in projection
                assert "delivery" not in body

                after = await persisted_state()
                assert after["current_revision_id"] == before["current_revision_id"]
                assert after["revision_id"] == before["revision_id"]
                assert after["data_hash"] == before["data_hash"]
                assert after["feature_snapshot"] == before["feature_snapshot"]
                assert after["delivery_tokens"] == before["delivery_tokens"] == 0
                assert after["delivery_receipts"] == before["delivery_receipts"] == 0
                assert after["usage_operations"] == before["usage_operations"] == 0
                assert after["ready_events"] == before["ready_events"] == 0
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
    if status.strip() or not POSTGRES_SCENARIO_EXECUTED:
        assert not MANIFEST.exists(), (
            "dirty-tree, skipped-PostgreSQL or failed runs must not emit criterion evidence"
        )
        return

    tested_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, capture_output=True, check=True
    ).stdout.strip()
    registry_sha256 = hashlib.sha256(
        (ROOT / "docs/production-readiness.md").read_bytes()
    ).hexdigest()
    manifest = {
        "schema": "creditshield-criterion-evidence-v1",
        "criterion_id": "E2E-05",
        "profile": "LOCAL_OPS",
        "tested_sha": tested_sha,
        "registry_sha256": registry_sha256,
        "command": COMMAND,
        "result": "PASS",
        "coverage": "FULL_CRITERION",
        "checks": [
            "Real PostgreSQL schema is at the current Alembic migration head.",
            (
                "The same tenant, subject, decision and current revision have an active v1 "
                "policy with every disclosure allowlist empty."
            ),
            (
                "A synthetic projection candidate is persisted for the exact revision; "
                "GET returns neutral LIMITED without exposing its opaque JSON."
            ),
            "GET /v1/explanations/{id} returns HTTP 200 while explanations:read remains granted.",
            (
                "The response has mode=null, empty official reasons/facts/risk factors/"
                "recommendations, and official_reason_status=UNAVAILABLE; no delivery "
                "envelope is present."
            ),
            (
                "No delivery token, delivery receipt, usage operation or explanation.ready "
                "outbox event is created by GET."
            ),
            (
                "Decision current revision, revision data hash and immutable feature "
                "snapshot are identical before and after GET."
            ),
            (
                "This verifies policy-v1 empty behavior only; it does not verify policy-v2 "
                "filtering or projection rebuilding."
            ),
        ],
        "verified_by": "tests/acceptance/test_E2E-05.py",
    }
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
