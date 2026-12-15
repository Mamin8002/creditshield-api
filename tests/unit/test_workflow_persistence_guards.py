from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest

from creditshield.adapters.persistence import review_workflows
from creditshield.adapters.persistence.delivery_workflows import (
    _delivery_business_body,
    _delivery_id_from_token_id,
    _has_typed_assertion,
    _payload_datetime,
    _receipt_result,
)
from creditshield.adapters.persistence.questions_workflows import (
    SQLAlchemyQuestionWorkflowGateway,
    _question_business_body,
    _question_content,
)
from creditshield.adapters.persistence.review_workflows import (
    SQLAlchemyReviewWorkflowGateway,
)
from creditshield.adapters.persistence.scope import ServiceIdentity
from creditshield.application.reviews import ReviewAuthorityUnavailable


def test_delivery_eligibility_requires_nonempty_typed_assertion_and_mode() -> None:
    good = {
        "status": "LIMITED",
        "mode": "FACTS_ONLY",
        "facts": [
            {
                "field": "DebtRatio",
                "value": "0.3",
                "title": "Debt ratio",
                "explanation": "Synthetic fact",
            }
        ],
    }
    assert _has_typed_assertion(good)
    assert not _has_typed_assertion({**good, "mode": None})
    assert not _has_typed_assertion({**good, "facts": []})
    assert not _has_typed_assertion({**good, "facts": ["not-a-typed-assertion"]})
    assert not _has_typed_assertion(
        {
            "status": "COMPLETED",
            "mode": "FACTS_ONLY",
            "facts": [],
            "official_reasons": [],
            "risk_factors": [],
            "recommendations": [{"code": "ACTION", "title": "Action", "explanation": "Synthetic"}],
        }
    )
    assert not _has_typed_assertion(
        {"status": "COMPLETED", "mode": "FACTS_ONLY", "facts": [], "summary": "text"}
    )


def test_delivery_id_is_deterministically_bound_to_the_persisted_token_identity() -> None:
    token_id = uuid4()
    assert _delivery_id_from_token_id(token_id) == f"dl_{token_id.hex}"


def test_delivery_token_is_excluded_from_the_operation_fingerprint_body() -> None:
    payload = {
        "delivery_id": "dl_123",
        "delivery_token": "secret",
        "event": "CLIENT_DISPLAYED",
    }
    assert _delivery_business_body(payload) == {
        "delivery_id": "dl_123",
        "event": "CLIENT_DISPLAYED",
    }


def test_question_version_is_separated_from_body_but_dialog_id_remains() -> None:
    payload = {
        "message": "Why?",
        "dialog_id": str(uuid4()),
        "expected_dialog_version": 3,
    }
    assert _question_business_body(payload) == {
        "message": "Why?",
        "dialog_id": payload["dialog_id"],
    }


def test_receipt_result_never_claims_metering_without_an_approved_rule() -> None:
    now = datetime.now(UTC)
    receipt = SimpleNamespace(id=uuid4(), delivery_id="delivery-42", received_at=now)
    result = _receipt_result(receipt, duplicate=True)
    assert result.duplicate is True
    assert result.accepted_at == now
    assert result.metering_status == "DISABLED"
    assert result.usage_operation_id is None


def test_delivery_timestamp_parser_requires_timezone() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        _payload_datetime({"occurred_at": "2026-12-15T12:00:00"}, "occurred_at")
    valid = datetime.now(UTC)
    assert _payload_datetime({"occurred_at": valid.isoformat()}, "occurred_at") == valid


def test_question_content_keeps_user_text_or_a_typed_intent_representation() -> None:
    assert _question_content({"message": "Why?"}) == ("Why?", "FREE_TEXT")
    content, intent = _question_content(
        {"intent": "DISPUTED_DATA", "parameters": {"field": "DebtRatio"}}
    )
    assert intent == "DISPUTED_DATA"
    assert content == '{"intent":"DISPUTED_DATA","parameters":{"field":"DebtRatio"}}'


def test_question_without_an_existing_dialog_enters_transactional_creation_path() -> None:
    class TransactionStarted(RuntimeError):
        pass

    class Database:
        @asynccontextmanager
        async def tenant_transaction(self, **_kwargs):
            raise TransactionStarted("first-question creation requires a tenant transaction")
            yield None

    gateway = SQLAlchemyQuestionWorkflowGateway(
        Database(),
        idempotency_pepper="p" * 32,  # type: ignore[arg-type]
    )
    with pytest.raises(TransactionStarted, match="tenant transaction"):
        asyncio.run(
            gateway.ask_question(
                service_token="token",
                explanation_id=uuid4(),
                idempotency_key="question-1",
                payload={"message": "Why?", "dialog_id": None},
            )
        )


def test_review_callback_does_not_mutate_state_without_owner_approved_authority(
    monkeypatch,
) -> None:
    review_id = uuid4()
    identity = ServiceIdentity(
        organization_id=uuid4(),
        integration_id=uuid4(),
        credential_id=uuid4(),
        environment="test",
        permissions=frozenset({"reviews:events:write"}),
    )

    class Session:
        info = {"creditshield_service_identity": identity}

        async def scalar(self, _statement):
            return SimpleNamespace(id=review_id, frozen=False)

    class Database:
        @asynccontextmanager
        async def tenant_transaction(self, **_kwargs):
            yield Session()

    async def bind(*_args, **_kwargs):
        return None

    async def active_policy(_session):
        return {"policy_json": {"valid": True}}

    monkeypatch.setattr(review_workflows, "bind_client_resource", bind)
    monkeypatch.setattr(review_workflows, "current_disclosure_policy", active_policy)
    monkeypatch.setattr(
        review_workflows,
        "disclosure_policy_from_json",
        lambda _payload: object(),
    )
    gateway = SQLAlchemyReviewWorkflowGateway(
        Database(),
        idempotency_pepper="p" * 32,  # type: ignore[arg-type]
    )

    with pytest.raises(ReviewAuthorityUnavailable, match="transition matrix"):
        asyncio.run(
            gateway.accept_review_event(
                service_token="token",
                review_id=review_id,
                idempotency_key="transport-1",
                payload={"event_id": "bank-event-1", "target_state": "RESOLVED"},
            )
        )
