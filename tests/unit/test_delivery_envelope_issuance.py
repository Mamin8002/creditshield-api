from __future__ import annotations

import asyncio
import hashlib
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import httpx
from fastapi import FastAPI

from creditshield.adapters.persistence.delivery_workflows import (
    DELIVERY_TOKEN_TTL,
    _delivery_expired,
    _delivery_idempotency_body,
    _has_typed_assertion,
)
from creditshield.api.decisions import router as decisions_router
from creditshield.api.errors import register_exception_handlers
from creditshield.application.delivery import (
    IssuedDeliveryEnvelope,
    issue_delivery_envelope,
)
from creditshield.application.ports import ExplanationRecord
from creditshield.core.explanations import (
    ClientCapabilities,
    ClientProjection,
    ExplanationMode,
    ExplanationStatus,
    FactProjection,
    ModelApplicability,
)


def _client_projection(
    *,
    status: ExplanationStatus = ExplanationStatus.COMPLETED,
    mode: ExplanationMode | None = ExplanationMode.FACTS_ONLY,
    include_fact: bool = True,
) -> ClientProjection:
    facts = (
        (
            FactProjection(
                field="DebtRatio",
                value=Decimal("0.3"),
                unit=None,
                title="Debt ratio",
                explanation="Synthetic verified fact",
            ),
        )
        if include_fact
        else ()
    )
    return ClientProjection(
        status=status,
        mode=mode,
        official_reasons=(),
        official_reason_status="UNAVAILABLE",
        risk_factors=(),
        facts=facts,
        model_status=("UNAVAILABLE" if status is ExplanationStatus.LIMITED else "NOT_APPLICABLE"),
        model_applicability=(
            ModelApplicability.UNAVAILABLE
            if status is ExplanationStatus.LIMITED
            else ModelApplicability.NOT_APPLICABLE
        ),
        summary=("Объяснение сейчас недоступно." if mode is None else "Synthetic typed projection"),
        recommendations=(),
        capabilities=ClientCapabilities(risk_simulation=False, bank_decision_simulation=False),
    )


def test_token_ttl_is_fixed_at_fifteen_minutes() -> None:
    assert timedelta(minutes=15) == DELIVERY_TOKEN_TTL


def test_delivery_expiry_is_inclusive_at_the_server_utc_boundary() -> None:
    expires_at = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    assert _delivery_expired(expires_at - timedelta(microseconds=1), expires_at) is False
    assert _delivery_expired(expires_at, expires_at) is True
    assert _delivery_expired(expires_at + timedelta(microseconds=1), expires_at) is True


def test_transport_fingerprint_includes_only_the_delivery_token_digest() -> None:
    payload = {
        "delivery_id": "dl_123",
        "delivery_token": "synthetic-bearer-value",
        "event": "CLIENT_DISPLAYED",
    }
    token_hash = hashlib.sha256(b"synthetic-bearer-value").digest()
    fingerprint_body = _delivery_idempotency_body(payload, token_hash=token_hash)
    assert fingerprint_body == {
        "delivery_id": "dl_123",
        "event": "CLIENT_DISPLAYED",
        "delivery_token_sha256": token_hash.hex(),
    }
    assert "synthetic-bearer-value" not in repr(fingerprint_body)


def test_typed_persisted_assertion_requires_a_complete_typed_record_and_evidence() -> None:
    assertion = {
        "type": "fact",
        "assertion_id": "fact-1",
        "field": "DebtRatio",
        "value": "0.3",
        "unit": None,
        "title": "Debt ratio",
        "explanation": "Synthetic verified fact",
        "evidence_refs": ["evidence-1"],
    }
    envelope = {
        "schema": "creditshield.typed-explanation-material",
        "snapshot": {"facts": [assertion], "official_reasons": [], "risk_factors": []},
    }
    assert _has_typed_assertion(envelope)
    without_evidence = {
        **envelope,
        "snapshot": {
            **envelope["snapshot"],
            "facts": [{**assertion, "evidence_refs": []}],
        },
    }
    assert not _has_typed_assertion(without_evidence)
    assert not _has_typed_assertion(
        {"snapshot": {"facts": [], "official_reasons": [], "risk_factors": [], "summary": "text"}}
    )


def test_application_issues_envelope_with_the_expected_current_projection_binding() -> None:
    explanation_id, decision_id, revision_id, projection_id = (uuid4(), uuid4(), uuid4(), uuid4())
    issued_at = datetime.now(UTC)
    expected = IssuedDeliveryEnvelope(
        delivery_id="dl_0123456789abcdef0123456789abcdef",
        delivery_token="t" * 43,
        revision_id=str(revision_id),
        result_version=3,
        projection_id=str(projection_id),
        rule_version="rule-v1",
        issued_at=issued_at,
        expires_at=issued_at + DELIVERY_TOKEN_TTL,
    )

    class Gateway:
        async def issue_delivery_envelope(self, **kwargs):
            assert kwargs == {
                "service_token": "service-token",
                "explanation_id": explanation_id,
                "decision_id": decision_id,
                "revision_id": revision_id,
                "revision_version": 2,
                "result_version": 3,
                "projection_id": projection_id,
            }
            return expected

    result = asyncio.run(
        issue_delivery_envelope(
            Gateway(),
            service_token="service-token",
            explanation_id=explanation_id,
            decision_id=decision_id,
            revision_id=revision_id,
            revision_version=2,
            result_version=3,
            projection_id=projection_id,
        )
    )
    assert result is expected
    assert "t" * 43 not in repr(result)


def test_get_explanation_includes_envelope_only_for_visible_typed_assertions(monkeypatch) -> None:
    explanation_id, decision_id, revision_id, projection_id = (uuid4(), uuid4(), uuid4(), uuid4())
    record = ExplanationRecord(
        explanation_id,
        decision_id,
        revision_id,
        2,
        "COMPLETED",
        3,
        projection_id,
        datetime.now(UTC),
        _client_projection(),
    )
    issued_at = datetime.now(UTC)
    issued = IssuedDeliveryEnvelope(
        delivery_id="dl_0123456789abcdef0123456789abcdef",
        delivery_token="opaque-token-value-that-is-not-stored",
        revision_id=str(revision_id),
        result_version=3,
        projection_id=str(projection_id),
        rule_version="rule-v1",
        issued_at=issued_at,
        expires_at=issued_at + DELIVERY_TOKEN_TTL,
    )
    calls: list[dict[str, object]] = []

    async def read(_gateway, **_kwargs):
        return record

    async def issue(gateway, **kwargs):
        assert gateway is app.state.delivery_workflow_gateway
        calls.append(kwargs)
        return issued

    monkeypatch.setattr("creditshield.api.decisions.read_explanation_usecase", read)
    monkeypatch.setattr("creditshield.api.decisions.issue_delivery_envelope_usecase", issue)

    app = FastAPI()
    app.include_router(decisions_router)
    register_exception_handlers(app)
    app.state.explanation_gateway = object()
    app.state.delivery_workflow_gateway = object()

    async def scenario() -> httpx.Response:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.get(
                f"/v1/explanations/{explanation_id}",
                headers={"Authorization": "Bearer service-token"},
            )

    response = asyncio.run(scenario())
    assert response.status_code == 200, response.text
    assert response.json()["delivery"] == {
        "delivery_id": issued.delivery_id,
        "delivery_token": issued.delivery_token,
        "revision_id": str(revision_id),
        "result_version": 3,
        "projection_id": str(projection_id),
        "rule_version": "rule-v1",
        "issued_at": issued_at.isoformat().replace("+00:00", "Z"),
        "expires_at": (issued_at + DELIVERY_TOKEN_TTL).isoformat().replace("+00:00", "Z"),
    }
    assert calls == [
        {
            "service_token": "service-token",
            "explanation_id": explanation_id,
            "decision_id": decision_id,
            "revision_id": revision_id,
            "revision_version": 2,
            "result_version": 3,
            "projection_id": projection_id,
        }
    ]

    record = ExplanationRecord(
        explanation_id,
        decision_id,
        revision_id,
        2,
        "LIMITED",
        3,
        projection_id,
        datetime.now(UTC),
        _client_projection(status=ExplanationStatus.LIMITED, mode=None, include_fact=False),
    )
    second_response = asyncio.run(scenario())
    assert second_response.status_code == 200, second_response.text
    assert "delivery" not in second_response.json()
    assert len(calls) == 1
