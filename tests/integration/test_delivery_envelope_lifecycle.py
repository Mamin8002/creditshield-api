"""Synthetic PostgreSQL coverage for persistent delivery-token issuance and receipts."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from creditshield.adapters.config import Settings
from creditshield.adapters.database import SQLAlchemyDatabase
from creditshield.adapters.persistence import delivery_workflows
from creditshield.adapters.persistence.credentials import (
    issue_api_key,
    revoke_api_key,
    rotate_api_key,
)
from creditshield.adapters.persistence.delivery_workflows import (
    DELIVERY_TOKEN_TTL,
    SQLAlchemyDeliveryWorkflowGateway,
)
from creditshield.adapters.persistence.models import (
    Decision,
    DecisionContext,
    DecisionRevision,
    DeliveryReceipt,
    DeliveryToken,
    DisclosurePolicy,
    Explanation,
    Integration,
    Organization,
    Projection,
    ServiceAPIKey,
    Subject,
    UsageOperation,
)
from creditshield.adapters.persistence.scope import ServiceIdentity
from creditshield.application.decisions import AuthenticationFailure, IdempotencyMismatch
from creditshield.application.delivery import DeliveryConflict, IssuedDeliveryEnvelope
from creditshield.domain.canonical_json import canonical_sha256


def _url(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.skip(f"{name} is required for delivery-envelope PostgreSQL tests")
    return value


def _policy() -> dict[str, object]:
    return {
        "version": "synthetic-delivery-policy-v1",
        "allowed_permission_ids": ["synthetic-display-permission"],
        "allowed_source_ids": ["synthetic-display-source"],
        "allowed_fact_fields": ["MonthlyIncome"],
        "allowed_reason_codes": [],
        "allowed_risk_codes": [],
        "allowed_model_versions": [],
        "allowed_profile_versions": ["synthetic-display-profile-v1"],
        "allowed_catalog_versions": ["synthetic-display-catalog-v1"],
        "allowed_recommendation_codes": [],
        "max_raw_ratio_by_field": {},
        "allow_official_reasons": False,
        "allow_model_factors": False,
        "editable_scenario_fields": [],
    }


def _projection(
    *, decision_id: object, revision_id: object, snapshot_hash: str, decision_at: datetime
) -> dict[str, object]:
    decision_id_str, revision_id_str = str(decision_id), str(revision_id)
    fact = {
        "type": "fact",
        "assertion_id": "synthetic-income-fact",
        "field": "MonthlyIncome",
        "value": "synthetic-confirmed-value",
        "unit": None,
        "title": "Synthetic income fact",
        "explanation": "A synthetic value supplied for this integration test.",
        "evidence_refs": ["synthetic-income-evidence"],
    }
    snapshot = {
        "decision_id": decision_id_str,
        "revision_id": revision_id_str,
        "revision_version": 1,
        "decision_at": decision_at.isoformat().replace("+00:00", "Z"),
        "snapshot_hash": snapshot_hash,
        "facts": [fact],
        "official_reasons": [],
        "risk_factors": [],
        "recommendations": [],
        "model_availability": "NOT_EXPECTED",
        "model_version": None,
        "profile_version": "synthetic-display-profile-v1",
        "policy_version": "synthetic-delivery-policy-v1",
        "catalog_version": "synthetic-display-catalog-v1",
    }
    return {
        "schema": "creditshield.typed-explanation-material",
        "schema_version": 1,
        "identity": {
            "decision_id": decision_id_str,
            "revision_id": revision_id_str,
            "revision_version": 1,
            "profile_version": "synthetic-display-profile-v1",
            "snapshot_hash": snapshot_hash,
        },
        "snapshot": snapshot,
        "evidence": [
            {
                "evidence_id": "synthetic-income-evidence",
                "decision_id": decision_id_str,
                "source_id": "synthetic-display-source",
                "field_refs": ["MonthlyIncome"],
                "observed_at": decision_at.isoformat().replace("+00:00", "Z"),
                "rule_or_formula": "synthetic-display-rule",
                "version": "synthetic-source-v1",
                "permission_id": "synthetic-display-permission",
                "status": "VERIFIED",
            }
        ],
        "catalog": {
            "version": "synthetic-display-catalog-v1",
            "entries": [
                {
                    "entry_id": "fact:MonthlyIncome",
                    "title": "Synthetic income fact",
                    "explanation": "A synthetic value supplied for this integration test.",
                }
            ],
        },
        "model_compatibility": [],
    }


@pytest.mark.postgres
def test_delivery_envelope_is_persistent_digest_only_and_receipt_is_atomic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration_url = _url("CREDITSHIELD_MIGRATION_DATABASE_URL")
    api_url = _url("CREDITSHIELD_API_TEST_DATABASE_URL")
    key_admin_url = _url("CREDITSHIELD_KEY_ADMIN_DATABASE_URL")

    async def scenario() -> None:
        migration_engine = create_async_engine(migration_url, pool_pre_ping=True)
        api_engine = create_async_engine(api_url, pool_size=8, max_overflow=0)
        key_admin_engine = create_async_engine(key_admin_url, pool_pre_ping=True)
        migration_sessions = async_sessionmaker(migration_engine, expire_on_commit=False)
        settings = Settings(_env_file=None, environment="test")
        api_key_pepper = settings.api_key_pepper.get_secret_value()
        idempotency_pepper = "synthetic-delivery-envelope-idempotency-pepper-v1"

        organization_id, integration_id, subject_id = uuid4(), uuid4(), uuid4()
        context_id, decision_id, revision_id = uuid4(), uuid4(), uuid4()
        explanation_id, projection_id = uuid4(), uuid4()
        raw_service_token = f"cs_test_{uuid4().hex[:12]}_{secrets.token_urlsafe(32)}"
        permissions = ["explanations:read", "delivery:confirm"]
        policy_json = _policy()
        decision_at = datetime.now(UTC) - timedelta(seconds=2)
        snapshot_hash = hashlib.sha256(f"synthetic-snapshot:{revision_id}".encode()).hexdigest()
        projection_payload = _projection(
            decision_id=decision_id,
            revision_id=revision_id,
            snapshot_hash=snapshot_hash,
            decision_at=decision_at,
        )

        try:
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                policy_sha256 = await session.scalar(
                    text(
                        "SELECT encode(sha256(convert_to(CAST(:policy_json AS jsonb)::text, "
                        "'UTF8')), 'hex')"
                    ),
                    {"policy_json": json.dumps(policy_json, separators=(",", ":"))},
                )
                session.add(
                    Organization(
                        id=organization_id,
                        slug=f"delivery-envelope-{organization_id.hex}",
                        display_name="Synthetic delivery envelope integration test",
                    )
                )
                await session.flush()
                session.add(
                    Integration(
                        id=integration_id,
                        organization_id=organization_id,
                        name="synthetic-delivery-envelope",
                        environment="test",
                        permissions=permissions,
                    )
                )
                session.add(
                    Subject(
                        organization_id=organization_id,
                        id=subject_id,
                        external_ref_hash=hashlib.sha256(
                            f"synthetic-subject:{subject_id}".encode()
                        ).digest(),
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
                        subject_binding_ref_hash=hashlib.sha256(
                            f"synthetic-binding:{subject_id}".encode()
                        ).digest(),
                        product_code="SYNTHETIC_PRODUCT",
                        profile_version="synthetic-display-profile-v1",
                        trusted_metadata={"fixture": "synthetic-only"},
                        data_hash=hashlib.sha256(
                            f"synthetic-context:{context_id}".encode()
                        ).hexdigest(),
                    )
                )
                session.add(
                    Decision(
                        id=decision_id,
                        organization_id=organization_id,
                        integration_id=integration_id,
                        subject_id=subject_id,
                        external_decision_ref_hash=hashlib.sha256(
                            f"synthetic-decision:{decision_id}".encode()
                        ).digest(),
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
                        feature_snapshot={"fixture": "synthetic-only"},
                        trusted_snapshot={"profile_version": "synthetic-display-profile-v1"},
                        data_hash=snapshot_hash,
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
                        status="COMPLETED",
                        result_version=1,
                        current=True,
                    )
                )
                await session.flush()
                session.add(
                    Projection(
                        id=projection_id,
                        organization_id=organization_id,
                        subject_id=subject_id,
                        explanation_id=explanation_id,
                        result_version=1,
                        rule_version="synthetic-delivery-rule-v1",
                        mode="FACTS_ONLY",
                        projection=projection_payload,
                        projection_hash=canonical_sha256(projection_payload),
                    )
                )
                session.add(
                    DisclosurePolicy(
                        organization_id=organization_id,
                        integration_id=integration_id,
                        version="synthetic-delivery-policy-v1",
                        policy_json=policy_json,
                        policy_sha256=policy_sha256,
                        status="ACTIVE",
                        effective_at=datetime.now(UTC) - timedelta(minutes=1),
                        expires_at=datetime.now(UTC) + timedelta(hours=1),
                        actor_type="SYSTEM",
                        actor_id="synthetic-delivery-envelope-test",
                    )
                )

            async with key_admin_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_key_admin"))
                token_parts = raw_service_token.split("_", 3)
                prefix = "_".join(token_parts[:3])
                await connection.execute(
                    text(
                        """SELECT creditshield.key_admin_issue(
                            :organization_id, :integration_id, :prefix,
                            :verification_hash, :token_digest, 'test',
                            CAST(:permissions AS jsonb), NULL, NULL)"""
                    ),
                    {
                        "organization_id": organization_id,
                        "integration_id": integration_id,
                        "prefix": prefix,
                        "verification_hash": hmac.new(
                            api_key_pepper.encode(),
                            raw_service_token.encode("ascii"),
                            hashlib.sha256,
                        ).digest(),
                        "token_digest": hashlib.sha256(raw_service_token.encode("ascii")).digest(),
                        "permissions": json.dumps(permissions, separators=(",", ":")),
                    },
                )

            database = SQLAlchemyDatabase(
                api_engine,
                api_key_pepper=api_key_pepper,
                expected_environment="test",
            )
            gateway = SQLAlchemyDeliveryWorkflowGateway(
                database, idempotency_pepper=idempotency_pepper
            )
            envelope = await gateway.issue_delivery_envelope(
                service_token=raw_service_token,
                explanation_id=explanation_id,
                decision_id=decision_id,
                revision_id=revision_id,
                revision_version=1,
                result_version=1,
                projection_id=projection_id,
            )
            assert envelope is not None
            assert envelope.expires_at - envelope.issued_at == DELIVERY_TOKEN_TTL
            assert len(envelope.delivery_token) >= 40

            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                token_row = await session.scalar(
                    select(DeliveryToken).where(
                        DeliveryToken.organization_id == organization_id,
                        DeliveryToken.explanation_id == explanation_id,
                    )
                )
                assert token_row is not None
                assert (
                    token_row.token_hash
                    == hashlib.sha256(envelope.delivery_token.encode("ascii")).digest()
                )
                assert envelope.delivery_token.encode("ascii") not in token_row.token_hash

            receipt_payload: dict[str, object] = {
                "delivery_id": envelope.delivery_id,
                "delivery_token": envelope.delivery_token,
                "revision_id": envelope.revision_id,
                "result_version": envelope.result_version,
                "projection_id": envelope.projection_id,
                "rule_version": envelope.rule_version,
                "issued_at": envelope.issued_at.isoformat(),
                "expires_at": envelope.expires_at.isoformat(),
                "event": "CLIENT_DISPLAYED",
                "displayed_at": envelope.issued_at.isoformat(),
            }

            def payload_for(issued: IssuedDeliveryEnvelope) -> dict[str, object]:
                return {
                    "delivery_id": issued.delivery_id,
                    "delivery_token": issued.delivery_token,
                    "revision_id": issued.revision_id,
                    "result_version": issued.result_version,
                    "projection_id": issued.projection_id,
                    "rule_version": issued.rule_version,
                    "issued_at": issued.issued_at.isoformat(),
                    "expires_at": issued.expires_at.isoformat(),
                    "event": "CLIENT_DISPLAYED",
                    "displayed_at": issued.issued_at.isoformat(),
                }

            # Two transport keys race for one business delivery ID. The advisory
            # transaction lock plus uniqueness constraint produce one receipt.
            first, second = await asyncio.gather(
                gateway.accept_delivery_receipt(
                    service_token=raw_service_token,
                    explanation_id=explanation_id,
                    idempotency_key="synthetic-delivery-race-a",
                    payload=receipt_payload,
                ),
                gateway.accept_delivery_receipt(
                    service_token=raw_service_token,
                    explanation_id=explanation_id,
                    idempotency_key="synthetic-delivery-race-b",
                    payload=receipt_payload,
                ),
            )
            assert first.receipt_id == second.receipt_id
            assert sorted((first.duplicate, second.duplicate)) == [False, True]
            assert first.metering_status == second.metering_status == "DISABLED"
            assert first.usage_operation_id is second.usage_operation_id is None

            # Rotate and revoke the original service key. The integration identity
            # remains the same, so the exact accepted business receipt is still
            # available under the replacement key after the delivery TTL.
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                old_key = await session.scalar(
                    select(ServiceAPIKey).where(
                        ServiceAPIKey.organization_id == organization_id,
                        ServiceAPIKey.integration_id == integration_id,
                        ServiceAPIKey.token_digest
                        == hashlib.sha256(raw_service_token.encode("ascii")).digest(),
                    )
                )
                assert old_key is not None
                service_identity = ServiceIdentity(
                    organization_id=organization_id,
                    integration_id=integration_id,
                    credential_id=old_key.id,
                    environment="test",
                    permissions=frozenset(permissions),
                )
                replacement = await rotate_api_key(
                    session,
                    identity=service_identity,
                    credential_id=old_key.id,
                    pepper=api_key_pepper,
                )
                assert await revoke_api_key(
                    session, identity=service_identity, credential_id=old_key.id
                )
                rotated_service_token = replacement.token
                read_only_key = await issue_api_key(
                    session,
                    organization_id=organization_id,
                    integration_id=integration_id,
                    permissions={"explanations:read"},
                    environment="test",
                    pepper=api_key_pepper,
                )

            unauthorized_envelope = await gateway.issue_delivery_envelope(
                service_token=read_only_key.token,
                explanation_id=explanation_id,
                decision_id=decision_id,
                revision_id=revision_id,
                revision_version=1,
                result_version=1,
                projection_id=projection_id,
            )
            assert unauthorized_envelope is None
            with pytest.raises(AuthenticationFailure):
                await gateway.issue_delivery_envelope(
                    service_token=raw_service_token,
                    explanation_id=explanation_id,
                    decision_id=decision_id,
                    revision_id=revision_id,
                    revision_version=1,
                    result_version=1,
                    projection_id=projection_id,
                )

            # Reuse of a transport key with a changed fingerprint wins over the
            # already-existing business delivery ID, exactly as D-008 specifies.
            with pytest.raises(IdempotencyMismatch):
                await gateway.accept_delivery_receipt(
                    service_token=rotated_service_token,
                    explanation_id=explanation_id,
                    idempotency_key="synthetic-delivery-race-a",
                    payload={
                        **receipt_payload,
                        "displayed_at": (envelope.issued_at + timedelta(seconds=1)).isoformat(),
                    },
                )
            with pytest.raises(IdempotencyMismatch):
                await gateway.accept_delivery_receipt(
                    service_token=rotated_service_token,
                    explanation_id=explanation_id,
                    idempotency_key="synthetic-delivery-race-a",
                    payload={**receipt_payload, "delivery_token": "changed-bearer-token"},
                )

            # Simulate the server clock beyond the TTL. Exact accepted business
            # repeats are resolved before the first-receipt expiry check.
            monkeypatch.setattr(delivery_workflows, "_delivery_expired", lambda *_args: True)
            expired_business_retry = await gateway.accept_delivery_receipt(
                service_token=rotated_service_token,
                explanation_id=explanation_id,
                idempotency_key="synthetic-delivery-after-expiry",
                payload=receipt_payload,
            )
            assert expired_business_retry.receipt_id == first.receipt_id
            assert expired_business_retry.duplicate is True

            changed_business = {
                **receipt_payload,
                "displayed_at": (envelope.issued_at + timedelta(seconds=2)).isoformat(),
            }
            with pytest.raises(DeliveryConflict):
                await gateway.accept_delivery_receipt(
                    service_token=rotated_service_token,
                    explanation_id=explanation_id,
                    idempotency_key="synthetic-delivery-changed-business",
                    payload=changed_business,
                )

            # A new first receipt is rejected at the same simulated time boundary.
            expired_envelope = await gateway.issue_delivery_envelope(
                service_token=rotated_service_token,
                explanation_id=explanation_id,
                decision_id=decision_id,
                revision_id=revision_id,
                revision_version=1,
                result_version=1,
                projection_id=projection_id,
            )
            assert expired_envelope is not None
            with pytest.raises(DeliveryConflict):
                await gateway.accept_delivery_receipt(
                    service_token=rotated_service_token,
                    explanation_id=explanation_id,
                    idempotency_key="synthetic-delivery-first-after-expiry",
                    payload=payload_for(expired_envelope),
                )

            # A token revoked before its first receipt cannot authorize a display.
            revoked_envelope = await gateway.issue_delivery_envelope(
                service_token=rotated_service_token,
                explanation_id=explanation_id,
                decision_id=decision_id,
                revision_id=revision_id,
                revision_version=1,
                result_version=1,
                projection_id=projection_id,
            )
            assert revoked_envelope is not None
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                await session.execute(
                    text(
                        "UPDATE creditshield.delivery_tokens SET revoked_at=now() "
                        "WHERE organization_id=:organization_id AND id=:token_id"
                    ),
                    {
                        "organization_id": organization_id,
                        "token_id": UUID(revoked_envelope.delivery_id.removeprefix("dl_")),
                    },
                )
            with pytest.raises(DeliveryConflict):
                await gateway.accept_delivery_receipt(
                    service_token=rotated_service_token,
                    explanation_id=explanation_id,
                    idempotency_key="synthetic-delivery-revoked-token",
                    payload=payload_for(revoked_envelope),
                )

            # An issued token is invalidated as soon as its explanation ceases
            # to be the current result.
            stale_envelope = await gateway.issue_delivery_envelope(
                service_token=rotated_service_token,
                explanation_id=explanation_id,
                decision_id=decision_id,
                revision_id=revision_id,
                revision_version=1,
                result_version=1,
                projection_id=projection_id,
            )
            assert stale_envelope is not None
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                await session.execute(
                    text(
                        "UPDATE creditshield.explanations SET current=false "
                        "WHERE organization_id=:organization_id AND id=:explanation_id"
                    ),
                    {"organization_id": organization_id, "explanation_id": explanation_id},
                )
            with pytest.raises(DeliveryConflict):
                await gateway.accept_delivery_receipt(
                    service_token=rotated_service_token,
                    explanation_id=explanation_id,
                    idempotency_key="synthetic-delivery-stale-explanation",
                    payload=payload_for(stale_envelope),
                )

            superseded_business_retry = await gateway.accept_delivery_receipt(
                service_token=rotated_service_token,
                explanation_id=explanation_id,
                idempotency_key="synthetic-delivery-after-supersede",
                payload=receipt_payload,
            )
            assert superseded_business_retry.receipt_id == first.receipt_id
            assert superseded_business_retry.duplicate is True

            # Explicit revocation blocks a duplicate replay of an already accepted
            # receipt, while TTL and superseding alone do not.
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                await session.execute(
                    text(
                        "UPDATE creditshield.delivery_tokens SET revoked_at=now() "
                        "WHERE organization_id=:organization_id AND id=:token_id"
                    ),
                    {
                        "organization_id": organization_id,
                        "token_id": UUID(envelope.delivery_id.removeprefix("dl_")),
                    },
                )
            with pytest.raises(DeliveryConflict):
                await gateway.accept_delivery_receipt(
                    service_token=rotated_service_token,
                    explanation_id=explanation_id,
                    idempotency_key="synthetic-delivery-after-token-revocation",
                    payload=receipt_payload,
                )

            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                receipts = await session.scalar(
                    select(func.count())
                    .select_from(DeliveryReceipt)
                    .where(
                        DeliveryReceipt.organization_id == organization_id,
                        DeliveryReceipt.explanation_id == explanation_id,
                    )
                )
                usage = await session.scalar(
                    select(func.count())
                    .select_from(UsageOperation)
                    .where(
                        UsageOperation.organization_id == organization_id,
                        UsageOperation.decision_id == decision_id,
                    )
                )
                outbox = await session.scalar(
                    text(
                        "SELECT count(*) FROM creditshield.outbox_events "
                        "WHERE organization_id=:organization_id AND subject_id=:subject_id "
                        "AND event_type='delivery.receipt.accepted'"
                    ),
                    {"organization_id": organization_id, "subject_id": subject_id},
                )
                assert receipts == 1
                assert usage == 0
                assert outbox == 0

            await database.close()
        finally:
            await migration_engine.dispose()
            await api_engine.dispose()
            await key_admin_engine.dispose()

    asyncio.run(scenario())
