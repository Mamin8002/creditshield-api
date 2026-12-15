"""PostgreSQL integration coverage for delivery, question and review workflows.

All records are synthetic. The test exercises the real tenant-scoped API database
adapter, authenticated service-key lookup, active disclosure policy, idempotency
reservation, row locks, immutable receipt/message rows and review state history.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import secrets
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from creditshield.adapters.config import Settings
from creditshield.adapters.database import SQLAlchemyDatabase
from creditshield.adapters.persistence.delivery_workflows import (
    DeliveryConflict,
    SQLAlchemyDeliveryWorkflowGateway,
)
from creditshield.adapters.persistence.idempotency import operation_fingerprint
from creditshield.adapters.persistence.models import (
    Conversation,
    ConversationMessage,
    Decision,
    DecisionContext,
    DecisionRevision,
    DeliveryReceipt,
    DeliveryToken,
    DisclosurePolicy,
    Explanation,
    IdempotencyRecord,
    Integration,
    Organization,
    Projection,
    Review,
    Subject,
    UsageOperation,
)
from creditshield.adapters.persistence.questions_workflows import (
    QuestionVersionConflict,
    SQLAlchemyQuestionWorkflowGateway,
)
from creditshield.adapters.persistence.review_workflows import (
    ReviewAuthorityUnavailable,
    SQLAlchemyReviewWorkflowGateway,
)
from creditshield.application.decisions import IdempotencyMismatch
from creditshield.domain.canonical_json import canonical_sha256


def _url(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.skip(f"{name} is required for delivery/question/review PostgreSQL tests")
    return value


def _policy(version: str) -> dict[str, object]:
    return {
        "version": version,
        "allowed_permission_ids": [
            "explanation:read",
            "dialogs:write",
            "reviews:create",
            "reviews:read",
            "reviews:events:write",
            "delivery:confirm",
        ],
        "allowed_source_ids": ["synthetic:test"],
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


@pytest.mark.postgres
def test_delivery_question_and_review_workflows_are_tenant_bound_and_fail_closed() -> None:
    migration_url = _url("CREDITSHIELD_MIGRATION_DATABASE_URL")
    api_url = _url("CREDITSHIELD_API_TEST_DATABASE_URL")
    key_admin_url = _url("CREDITSHIELD_KEY_ADMIN_DATABASE_URL")

    async def scenario() -> None:
        migration_engine = create_async_engine(migration_url, pool_pre_ping=True)
        api_engine = create_async_engine(api_url, pool_pre_ping=True)
        key_admin_engine = create_async_engine(key_admin_url, pool_pre_ping=True)
        migration_sessions = async_sessionmaker(migration_engine, expire_on_commit=False)
        settings = Settings(_env_file=None, environment="test")
        api_key_pepper = settings.api_key_pepper.get_secret_value()
        idempotency_pepper = "synthetic-integration-idempotency-pepper-2026"

        organization_id = uuid4()
        integration_id = uuid4()
        subject_id = uuid4()
        context_id = uuid4()
        decision_id = uuid4()
        revision_id = uuid4()
        explanation_id = uuid4()
        projection_id = uuid4()
        delivery_token_id = uuid4()
        conversation_id = uuid4()
        delivery_token_value = f"synthetic-delivery-{uuid4().hex}-{secrets.token_urlsafe(24)}"
        service_token = f"cs_test_{uuid4().hex[:12]}_{secrets.token_urlsafe(32)}"
        issued_at = datetime.now(UTC) - timedelta(minutes=5)
        expires_at = issued_at + timedelta(minutes=15)
        displayed_at = issued_at + timedelta(minutes=4)
        policy_version = "synthetic-workflow-policy-v1"
        permissions = [
            "dialogs:write",
            "reviews:create",
            "reviews:read",
            "reviews:events:write",
            "delivery:confirm",
        ]
        policy_json = _policy(policy_version)

        try:
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                policy_sha256 = await session.scalar(
                    text(
                        "SELECT encode(sha256(convert_to("
                        "CAST(:policy_json AS jsonb)::text, 'UTF8')), 'hex')"
                    ),
                    {"policy_json": json.dumps(policy_json, separators=(",", ":"))},
                )
                assert isinstance(policy_sha256, str)
                session.add(
                    Organization(
                        id=organization_id,
                        slug=f"delivery-workflow-{organization_id.hex}",
                        display_name="Synthetic delivery workflow test",
                    )
                )
                await session.flush()
                session.add(
                    Integration(
                        id=integration_id,
                        organization_id=organization_id,
                        name="synthetic-delivery-workflow",
                        environment="test",
                        permissions=permissions,
                    )
                )
                session.add(
                    Subject(
                        organization_id=organization_id,
                        id=subject_id,
                        external_ref_hash=hashlib.sha256(f"subject:{subject_id}".encode()).digest(),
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
                            f"binding:{subject_id}".encode()
                        ).digest(),
                        product_code="SYNTHETIC_PRODUCT",
                        profile_version="synthetic-profile-v1",
                        trusted_metadata={"fixture": "synthetic"},
                        data_hash=hashlib.sha256(f"context:{context_id}".encode()).hexdigest(),
                    )
                )
                session.add(
                    Decision(
                        id=decision_id,
                        organization_id=organization_id,
                        integration_id=integration_id,
                        subject_id=subject_id,
                        external_decision_ref_hash=hashlib.sha256(
                            f"decision:{decision_id}".encode()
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
                        feature_snapshot={"fixture": "synthetic"},
                        trusted_snapshot={"profile_version": "synthetic-profile-v1"},
                        data_hash=hashlib.sha256(f"revision:{revision_id}".encode()).hexdigest(),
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
                projection = {
                    "status": "COMPLETED",
                    "mode": "FACTS_ONLY",
                    "facts": [
                        {
                            "field": "DebtRatio",
                            "value": "0.3",
                            "title": "Debt ratio",
                            "explanation": "Synthetic verified fact",
                        }
                    ],
                    "official_reasons": [],
                    "risk_factors": [],
                    "recommendations": [],
                    "summary": "Synthetic typed explanation",
                }
                session.add(
                    Projection(
                        id=projection_id,
                        organization_id=organization_id,
                        subject_id=subject_id,
                        explanation_id=explanation_id,
                        result_version=1,
                        rule_version="synthetic-rule-v1",
                        mode="FACTS_ONLY",
                        projection=projection,
                        projection_hash=canonical_sha256(projection),
                    )
                )
                await session.flush()
                session.add(
                    DeliveryToken(
                        id=delivery_token_id,
                        organization_id=organization_id,
                        subject_id=subject_id,
                        explanation_id=explanation_id,
                        decision_id=decision_id,
                        revision_id=revision_id,
                        projection_id=projection_id,
                        token_hash=hashlib.sha256(delivery_token_value.encode()).digest(),
                        rule_version="synthetic-rule-v1",
                        issued_at=issued_at,
                        expires_at=expires_at,
                    )
                )
                session.add(
                    Conversation(
                        id=conversation_id,
                        organization_id=organization_id,
                        subject_id=subject_id,
                        explanation_id=explanation_id,
                        decision_id=decision_id,
                        revision_id=revision_id,
                        version=1,
                        expires_at=datetime.now(UTC) + timedelta(hours=1),
                    )
                )
                session.add(
                    DisclosurePolicy(
                        organization_id=organization_id,
                        integration_id=integration_id,
                        version=policy_version,
                        policy_json=policy_json,
                        policy_sha256=policy_sha256,
                        status="ACTIVE",
                        effective_at=datetime.now(UTC) - timedelta(minutes=1),
                        expires_at=datetime.now(UTC) + timedelta(hours=1),
                        actor_type="SYSTEM",
                        actor_id="synthetic-workflow-test",
                    )
                )

            async with key_admin_engine.begin() as connection:
                await connection.execute(text("SET LOCAL ROLE creditshield_key_admin"))
                token_parts = service_token.split("_", 3)
                assert len(token_parts) == 4
                service_token_prefix = "_".join(token_parts[:3])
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
                        "prefix": service_token_prefix,
                        "verification_hash": hmac.new(
                            api_key_pepper.encode(),
                            service_token.encode("ascii"),
                            hashlib.sha256,
                        ).digest(),
                        "token_digest": hashlib.sha256(service_token.encode("ascii")).digest(),
                        "permissions": json.dumps(permissions, separators=(",", ":")),
                    },
                )

            database = SQLAlchemyDatabase(
                api_engine,
                api_key_pepper=api_key_pepper,
                expected_environment="test",
            )
            delivery_gateway = SQLAlchemyDeliveryWorkflowGateway(
                database, idempotency_pepper=idempotency_pepper
            )
            question_gateway = SQLAlchemyQuestionWorkflowGateway(
                database, idempotency_pepper=idempotency_pepper
            )
            review_gateway = SQLAlchemyReviewWorkflowGateway(
                database, idempotency_pepper=idempotency_pepper
            )

            receipt_payload: dict[str, object] = {
                "delivery_id": f"dl_{delivery_token_id.hex}",
                "delivery_token": delivery_token_value,
                "revision_id": str(revision_id),
                "result_version": 1,
                "projection_id": str(projection_id),
                "rule_version": "synthetic-rule-v1",
                "issued_at": issued_at.isoformat(),
                "expires_at": expires_at.isoformat(),
                "event": "CLIENT_DISPLAYED",
                "displayed_at": displayed_at.isoformat(),
            }
            accepted = await delivery_gateway.accept_delivery_receipt(
                service_token=service_token,
                explanation_id=explanation_id,
                idempotency_key="receipt-first",
                payload=receipt_payload,
            )
            assert accepted.duplicate is False
            assert accepted.metering_status == "DISABLED"
            assert accepted.usage_operation_id is None

            exact_retry = await delivery_gateway.accept_delivery_receipt(
                service_token=service_token,
                explanation_id=explanation_id,
                idempotency_key="receipt-first",
                payload=receipt_payload,
            )
            assert exact_retry.receipt_id == accepted.receipt_id
            assert exact_retry.duplicate is True

            business_duplicate = await delivery_gateway.accept_delivery_receipt(
                service_token=service_token,
                explanation_id=explanation_id,
                idempotency_key="receipt-another-transport-key",
                payload=receipt_payload,
            )
            assert business_duplicate.receipt_id == accepted.receipt_id
            assert business_duplicate.duplicate is True

            changed_receipt = {
                **receipt_payload,
                "displayed_at": (displayed_at + timedelta(seconds=1)).isoformat(),
            }
            with pytest.raises(DeliveryConflict):
                await delivery_gateway.accept_delivery_receipt(
                    service_token=service_token,
                    explanation_id=explanation_id,
                    idempotency_key="receipt-altered-business-event",
                    payload=changed_receipt,
                )

            with pytest.raises(IdempotencyMismatch):
                await delivery_gateway.accept_delivery_receipt(
                    service_token=service_token,
                    explanation_id=explanation_id,
                    idempotency_key="receipt-first",
                    payload={**receipt_payload, "delivery_id": f"different-{uuid4().hex}"},
                )

            question_payload: dict[str, object] = {
                "message": "Synthetic question about DebtRatio",
                "dialog_id": str(conversation_id),
                "expected_dialog_version": 1,
            }
            question = await question_gateway.ask_question(
                service_token=service_token,
                explanation_id=explanation_id,
                idempotency_key="question-first",
                payload=question_payload,
            )
            assert question.dialog_version == 2
            assert question.answer_status == "UNAVAILABLE"
            assert question.answer is None

            question_retry = await question_gateway.ask_question(
                service_token=service_token,
                explanation_id=explanation_id,
                idempotency_key="question-first",
                payload=question_payload,
            )
            assert question_retry.message_id == question.message_id
            assert question_retry.dialog_version == 2

            with pytest.raises(QuestionVersionConflict):
                await question_gateway.ask_question(
                    service_token=service_token,
                    explanation_id=explanation_id,
                    idempotency_key="question-stale-version",
                    payload=question_payload,
                )

            review_payload: dict[str, object] = {
                "category": "DATA_INCORRECT",
                "reason_code": "DEBT_RATIO_DISPUTED",
                "disputed_fields": ["DebtRatio"],
                "message": "Synthetic integration review",
            }
            review = await review_gateway.create_review(
                service_token=service_token,
                explanation_id=explanation_id,
                idempotency_key="review-first",
                payload=review_payload,
            )
            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                idempotency_row = await session.scalar(
                    select(IdempotencyRecord).where(
                        IdempotencyRecord.organization_id == organization_id,
                        IdempotencyRecord.integration_id == integration_id,
                        IdempotencyRecord.operation_id == "createReview",
                        IdempotencyRecord.target_key == str(explanation_id),
                    )
                )
                assert idempotency_row is not None
                assert idempotency_row.fingerprint == operation_fingerprint(
                    operation_id="createReview",
                    target=None,
                    body=review_payload,
                    context_ref=(str(context_id), 1),
                    subject=str(subject_id),
                    profile_version="synthetic-profile-v1",
                    expected_dialog_version=None,
                    semantic_params=None,
                )
            before_event = await review_gateway.get_review(
                service_token=service_token, review_id=review.review_id
            )
            assert before_event.state == "CREATED"
            assert before_event.state_version == 1
            with pytest.raises(ReviewAuthorityUnavailable):
                await review_gateway.accept_review_event(
                    service_token=service_token,
                    review_id=review.review_id,
                    idempotency_key="review-event-transport-key",
                    payload={
                        "event_id": f"bank-event-{uuid4().hex}",
                        "event_version": 1,
                        "expected_state_version": 1,
                        "event_type": "STATE_CHANGED",
                        "target_state": "IN_REVIEW",
                    },
                )
            after_event = await review_gateway.get_review(
                service_token=service_token, review_id=review.review_id
            )
            assert after_event.state == "CREATED"
            assert after_event.state_version == 1

            async with migration_sessions() as session, session.begin():
                await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
                receipt_count = await session.scalar(
                    select(func.count())
                    .select_from(DeliveryReceipt)
                    .where(
                        DeliveryReceipt.organization_id == organization_id,
                        DeliveryReceipt.decision_id == decision_id,
                    )
                )
                operation_count = await session.scalar(
                    select(func.count())
                    .select_from(UsageOperation)
                    .where(
                        UsageOperation.organization_id == organization_id,
                        UsageOperation.decision_id == decision_id,
                    )
                )
                messages = await session.scalars(
                    select(ConversationMessage).where(
                        ConversationMessage.organization_id == organization_id,
                        ConversationMessage.conversation_id == conversation_id,
                    )
                )
                message_rows = messages.all()
                dialog_version = await session.scalar(
                    select(Conversation.version).where(Conversation.id == conversation_id)
                )
                review_state = await session.scalar(
                    select(Review.state).where(Review.id == review.review_id)
                )
                outbox_event = (
                    await session.execute(
                        text(
                            "SELECT event_id, status FROM creditshield.outbox_events "
                            "WHERE organization_id=:organization_id "
                            "AND event_type='review.created' "
                            "AND payload->>'review_id'=:review_id"
                        ),
                        {
                            "organization_id": organization_id,
                            "review_id": str(review.review_id),
                        },
                    )
                ).one()
                assert receipt_count == 1
                assert operation_count == 0
                assert len(message_rows) == 1
                assert message_rows[0].role == "USER"
                assert message_rows[0].content == "Synthetic question about DebtRatio"
                assert dialog_version == 2
                assert review_state == "CREATED"
                assert outbox_event.status == "PENDING"
                # This test verifies atomic outbox publication; the dedicated
                # dispatcher test verifies delivery. Defer this synthetic event
                # so the global worker test starts from its own eligible queue.
                await session.execute(
                    text(
                        "UPDATE creditshield.outbox_events "
                        "SET available_at=now()+interval '1 hour' WHERE event_id=:event_id"
                    ),
                    {"event_id": outbox_event.event_id},
                )

            await database.close()
        finally:
            await migration_engine.dispose()
            await api_engine.dispose()
            await key_admin_engine.dispose()

    asyncio.run(scenario())
