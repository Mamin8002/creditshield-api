from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest

from creditshield.adapters.persistence.credentials import InvalidServiceCredential
from creditshield.adapters.persistence.questions_workflows import _assistant_answer_content
from creditshield.adapters.persistence.resource_workflows import (
    SQLAlchemyClientResourceGateway,
    _current_policy,
    _project_dialog_messages,
    _require_current_explanation,
    _review_outbox_payload,
)
from creditshield.application.decisions import AuthenticationFailure, RevisionConflictError
from creditshield.core.questions import render_question


class ScalarSession:
    def __init__(self, values: list[object]) -> None:
        self.values = iter(values)

    async def scalar(self, _statement):
        return next(self.values)


def test_missing_disclosure_policy_fails_closed(monkeypatch) -> None:
    async def missing(_session):
        return None

    monkeypatch.setattr(
        "creditshield.adapters.persistence.resource_workflows.current_disclosure_policy",
        missing,
    )
    with pytest.raises(RuntimeError, match="no active disclosure policy"):
        asyncio.run(_current_policy(ScalarSession([])))


def test_malformed_disclosure_policy_fails_closed(monkeypatch) -> None:
    async def malformed(_session):
        return {"policy_json": {"unexpected": True}}

    monkeypatch.setattr(
        "creditshield.adapters.persistence.resource_workflows.current_disclosure_policy",
        malformed,
    )
    with pytest.raises(RuntimeError, match="active disclosure policy is invalid"):
        asyncio.run(_current_policy(ScalarSession([])))


def test_stale_explanation_is_rejected_before_resource_write() -> None:
    revision_id = uuid4()
    explanation = SimpleNamespace(current=True, revision_id=revision_id, decision_id=uuid4())
    revision = SimpleNamespace(id=revision_id, revision_version=2)
    decision = SimpleNamespace(current_revision_id=uuid4(), current_version=3)
    session = ScalarSession([explanation, revision, decision])
    with pytest.raises(RevisionConflictError):
        asyncio.run(_require_current_explanation(session, uuid4()))


def test_expired_or_invalid_credential_maps_to_application_authentication_failure() -> None:
    class InvalidCredentialDatabase:
        @asynccontextmanager
        async def tenant_transaction(self, **_kwargs):
            raise InvalidServiceCredential("credential invalid")
            yield None

    gateway = SQLAlchemyClientResourceGateway(
        InvalidCredentialDatabase(),
        idempotency_pepper="p" * 32,  # type: ignore[arg-type]
    )

    async def scenario() -> None:
        async with gateway._transaction("token"):
            raise AssertionError("invalid credential must stop before yielding")

    with pytest.raises(AuthenticationFailure):
        asyncio.run(scenario())


def test_dialog_projection_rerenders_stored_assistant_answer_after_policy_changes() -> None:
    now = datetime.now(UTC)
    user = SimpleNamespace(
        id=uuid4(),
        role="USER",
        intent="DISPUTED_DATA",
        content=json.dumps(
            {"intent": "DISPUTED_DATA", "parameters": {"field": "DebtRatio"}},
            sort_keys=True,
        ),
        created_at=now,
    )
    parameters = {"field": "DebtRatio"}
    projection = SimpleNamespace(
        facts=(
            SimpleNamespace(
                field="DebtRatio",
                value="0.3",
                unit="ratio",
                title="Debt ratio",
                explanation="Synthetic permitted fact",
            ),
        ),
        official_reasons=(),
        risk_factors=(),
        recommendations=(),
    )
    answer = render_question("DISPUTED_DATA", parameters, projection)
    assistant = SimpleNamespace(
        id=uuid4(),
        role="ASSISTANT",
        intent="TEMPLATE_RESPONSE",
        content=_assistant_answer_content(
            intent="DISPUTED_DATA",
            parameters=parameters,
            answer=answer,
            policy_version="policy-before-revocation",
        ),
        created_at=now,
    )
    rows = [
        user,
        assistant,
        SimpleNamespace(id=uuid4(), role="SYSTEM", content="internal", created_at=now),
    ]
    result = _project_dialog_messages(rows, projection)
    assert len(result) == 2
    assert result[0].role == "USER"
    assert result[0].content == "Проверьте данные: DebtRatio."
    assert result[1].role == "ASSISTANT"
    assert result[1].content.startswith("Debt ratio: 0.3.")

    revoked = _project_dialog_messages(rows, None)
    assert revoked[1].role == "ASSISTANT"
    assert revoked[1].content == "Объяснение сейчас недоступно."
    assert "Debt ratio: 0.3" not in revoked[1].content


def test_review_outbox_payload_contains_only_stable_resource_metadata() -> None:
    review_id, decision_id, revision_id = uuid4(), uuid4(), uuid4()
    payload = _review_outbox_payload(
        review_id=review_id,
        decision_id=decision_id,
        revision_id=revision_id,
    )

    assert payload == {
        "review_id": str(review_id),
        "decision_id": str(decision_id),
        "revision_id": str(revision_id),
        "state": "CREATED",
    }
    assert (
        not {
            "category",
            "reason_code",
            "disputed_fields",
            "message",
            "features",
            "projection",
            "delivery_token",
        }
        & payload.keys()
    )
