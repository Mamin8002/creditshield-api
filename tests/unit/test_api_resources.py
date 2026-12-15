from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import httpx
from fastapi import FastAPI

from creditshield.adapters.config import Settings
from creditshield.api.main import create_app
from creditshield.application.resource_ports import (
    DialogMessageRecord,
    DialogRecord,
    ReviewCreated,
    ReviewRecord,
)


class GatewayStub:
    def __init__(self) -> None:
        now = datetime.now(UTC)
        self.dialog_id = uuid4()
        self.review_id = uuid4()
        self.dialog = DialogRecord(
            self.dialog_id,
            uuid4(),
            uuid4(),
            uuid4(),
            1,
            False,
            2,
            (DialogMessageRecord(uuid4(), "USER", "Поясните показатель", now),),
        )
        self.review = ReviewRecord(
            self.review_id,
            uuid4(),
            uuid4(),
            "CREATED",
            1,
            now,
            now,
            (("CREATED", 1, now, "CREDITSHIELD"),),
        )

    async def get_dialog(self, **_kwargs):
        return self.dialog

    async def create_review(self, **_kwargs):
        return ReviewCreated(
            self.review_id,
            self.review.decision_id,
            self.review.revision_id,
            self.review.created_at,
            False,
        )

    async def get_review(self, **_kwargs):
        return self.review

    async def accept_delivery_receipt(self, **_kwargs):
        raise ValueError("delivery token unavailable")

    async def ask_question(self, **_kwargs):
        raise RuntimeError("Qwen unavailable")

    async def accept_review_event(self, **_kwargs):
        raise RuntimeError("bank transition contract unavailable")


def _app(gateway: GatewayStub) -> FastAPI:
    app = create_app(
        Settings(_env_file=None, environment="test"),
        database_health=SimpleNamespace(check=lambda: None),
        recovery_quarantine=SimpleNamespace(quarantined=False),
    )
    app.state.test_gateway = gateway
    return app


def _request(app: FastAPI, method: str, path: str, **kwargs) -> httpx.Response:
    async def scenario() -> httpx.Response:
        async with app.router.lifespan_context(app):
            gateway = app.state.test_gateway
            app.state.resource_gateway = gateway
            app.state.delivery_workflow_gateway = gateway
            app.state.question_workflow_gateway = gateway
            app.state.review_workflow_gateway = gateway
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                return await client.request(method, path, **kwargs)

    return asyncio.run(scenario())


def test_dialog_read_returns_only_user_authored_messages() -> None:
    gateway = GatewayStub()
    app = _app(gateway)
    response = _request(
        app,
        "GET",
        f"/v1/dialogs/{gateway.dialog_id}",
        headers={"Authorization": "Bearer test-token"},
    )
    assert response.status_code == 200
    assert response.json()["messages"][0]["role"] == "USER"
    assert response.json()["version"] == 2


def test_review_create_requires_idempotency_and_returns_created_state() -> None:
    gateway = GatewayStub()
    app = _app(gateway)
    headers = {"Authorization": "Bearer test-token"}
    body = {"category": "DATA_INCORRECT", "reason_code": "INCOME_VALUE_DISPUTED"}
    missing = _request(
        app, "POST", f"/v1/explanations/{uuid4()}/reviews", headers=headers, json=body
    )
    assert missing.status_code == 422
    created = _request(
        app,
        "POST",
        f"/v1/explanations/{uuid4()}/reviews",
        headers={**headers, "Idempotency-Key": "review-1"},
        json=body,
    )
    assert created.status_code == 201
    assert created.json()["state"] == "CREATED"
    assert created.json()["state_version"] == 1


def test_review_read_returns_append_only_history_projection() -> None:
    gateway = GatewayStub()
    app = _app(gateway)
    response = _request(
        app,
        "GET",
        f"/v1/reviews/{gateway.review_id}",
        headers={"Authorization": "Bearer test-token"},
    )
    assert response.status_code == 200
    assert response.json()["history"][0]["source"] == "CREDITSHIELD"


def test_unsupported_operations_fail_closed_without_success_body() -> None:
    gateway = GatewayStub()
    app = _app(gateway)
    headers = {"Authorization": "Bearer test-token", "Idempotency-Key": "op-1"}
    question = _request(
        app,
        "POST",
        f"/v1/explanations/{uuid4()}/questions",
        headers=headers,
        json={"intent": "REASON"},
    )
    assert question.status_code == 503
    assert question.json()["code"] == "DEPENDENCY_UNAVAILABLE"
    event = _request(
        app,
        "POST",
        f"/v1/reviews/{gateway.review_id}/events",
        headers=headers,
        json={
            "event_id": "bank-event-1",
            "event_version": 1,
            "expected_state_version": 1,
            "occurred_at": datetime.now(UTC).isoformat(),
            "event_type": "STATE_CHANGED",
            "target_state": "IN_REVIEW",
        },
    )
    assert event.status_code == 503, event.text
    receipt = _request(
        app,
        "POST",
        f"/v1/explanations/{uuid4()}/delivery-receipts",
        headers=headers,
        json={
            "delivery_id": "d1",
            "delivery_token": "x" * 32,
            "revision_id": str(uuid4()),
            "result_version": 1,
            "projection_id": str(uuid4()),
            "rule_version": "v1",
            "issued_at": datetime.now(UTC).isoformat(),
            "expires_at": (datetime.now(UTC).replace(year=datetime.now(UTC).year + 1)).isoformat(),
            "event": "CLIENT_DISPLAYED",
            "displayed_at": datetime.now(UTC).isoformat(),
        },
    )
    assert receipt.status_code == 409


def test_runtime_openapi_exposes_all_resource_operations_and_security() -> None:
    app = _app(GatewayStub())
    response = _request(app, "GET", "/openapi.json")
    assert response.status_code == 200
    document = response.json()
    expected = {
        ("/v1/decision-contexts", "post", "registerDecisionContext", "contexts:write"),
        ("/v1/decisions", "post", "createDecision", "decisions:write"),
        (
            "/v1/decisions/{decision_id}/revisions",
            "post",
            "createDecisionRevision",
            "decisions:revise",
        ),
        (
            "/v1/decisions/{decision_id}/explanations",
            "post",
            "createExplanation",
            "explanations:create",
        ),
        ("/v1/explanations/{explanation_id}", "get", "getExplanation", "explanations:read"),
        (
            "/v1/explanations/{explanation_id}/scenarios",
            "post",
            "createScenario",
            "scenarios:write",
        ),
        ("/v1/dialogs/{dialog_id}", "get", "getDialog", "dialogs:read"),
        (
            "/v1/explanations/{explanation_id}/delivery-receipts",
            "post",
            "createDeliveryReceipt",
            "delivery:confirm",
        ),
        (
            "/v1/explanations/{explanation_id}/questions",
            "post",
            "askExplanationQuestion",
            "dialogs:write",
        ),
        (
            "/v1/explanations/{explanation_id}/reviews",
            "post",
            "createReview",
            "reviews:create",
        ),
        ("/v1/reviews/{review_id}", "get", "getReview", "reviews:read"),
        (
            "/v1/reviews/{review_id}/events",
            "post",
            "acceptReviewEvent",
            "reviews:events:write",
        ),
    }
    for path, method, operation_id, permission in expected:
        operation = document["paths"][path][method]
        assert operation["operationId"] == operation_id
        assert operation["security"] == [{"ServiceBearer": []}]
        assert operation["x-required-permission"] == permission
    assert document["components"]["securitySchemes"]["ServiceBearer"]["scheme"] == "bearer"
