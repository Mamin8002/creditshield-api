from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
from fastapi import FastAPI

from creditshield.api.delivery import router as delivery_router
from creditshield.api.dialogs import router as dialogs_router
from creditshield.api.errors import register_exception_handlers
from creditshield.api.questions import router as questions_router
from creditshield.api.reviews import router as reviews_router
from creditshield.application.delivery import DeliveryReceiptResult
from creditshield.application.questions import (
    QuestionDialogExpired,
    QuestionQuotaExceeded,
    QuestionResult,
    QuestionRevisionSuperseded,
)
from creditshield.application.resource_ports import ReviewCreated, ReviewRecord
from creditshield.application.resources import DialogExpired
from creditshield.application.reviews import ReviewAuthorityUnavailable


class WorkflowGateway:
    def __init__(self) -> None:
        now = datetime.now(UTC)
        self.receipt_id = uuid4()
        self.dialog_id = uuid4()
        self.message_id = uuid4()
        self.review_id = uuid4()
        self.decision_id = uuid4()
        self.revision_id = uuid4()
        self.created_dialog = False
        self.question_error: Exception | None = None
        self.now = now
        self.review = ReviewRecord(
            self.review_id,
            self.decision_id,
            self.revision_id,
            "CREATED",
            1,
            now,
            now,
            (("CREATED", 1, now, "CREDITSHIELD"),),
        )

    async def accept_delivery_receipt(self, **kwargs):
        assert kwargs["idempotency_key"] == "receipt-retry-1"
        return DeliveryReceiptResult(
            self.receipt_id, "delivery-1", self.now, True, "DISABLED", None
        )

    async def get_dialog(self, **_kwargs):
        raise DialogExpired("dialog expired")

    async def ask_question(self, **kwargs):
        if self.question_error is not None:
            raise self.question_error
        assert kwargs["payload"]["message"] == "Поясните показатель"
        return QuestionResult(
            self.dialog_id,
            self.message_id,
            2,
            self.decision_id,
            self.revision_id,
            self.now,
            answer_status="TOPICS_SUGGESTED" if self.created_dialog else "UNAVAILABLE",
            available_topics=("REASON", "CALCULATION") if self.created_dialog else (),
            created_dialog=self.created_dialog,
        )

    async def create_review(self, **_kwargs):
        return ReviewCreated(
            self.review_id,
            self.decision_id,
            self.revision_id,
            self.now,
            False,
        )

    async def get_review(self, **_kwargs):
        return self.review

    async def accept_review_event(self, **_kwargs):
        raise ReviewAuthorityUnavailable("not approved")


def _app(gateway: WorkflowGateway) -> FastAPI:
    app = FastAPI()
    app.include_router(dialogs_router)
    app.include_router(delivery_router)
    app.include_router(questions_router)
    app.include_router(reviews_router)
    register_exception_handlers(app)
    app.state.delivery_workflow_gateway = gateway
    app.state.resource_gateway = gateway
    app.state.question_workflow_gateway = gateway
    app.state.review_workflow_gateway = gateway
    return app


def _request(app: FastAPI, method: str, path: str, **kwargs) -> httpx.Response:
    async def scenario() -> httpx.Response:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.request(method, path, **kwargs)

    return asyncio.run(scenario())


def test_delivery_receipt_route_returns_only_confirmed_fact_and_disabled_metering() -> None:
    gateway = WorkflowGateway()
    app = _app(gateway)
    issued = datetime.now(UTC)
    response = _request(
        app,
        "POST",
        f"/v1/explanations/{uuid4()}/delivery-receipts",
        headers={"Authorization": "Bearer token", "Idempotency-Key": "receipt-retry-1"},
        json={
            "delivery_id": "delivery-1",
            "delivery_token": "t" * 43,
            "revision_id": str(uuid4()),
            "result_version": 1,
            "projection_id": str(uuid4()),
            "rule_version": "rule-v1",
            "issued_at": issued.isoformat(),
            "expires_at": (issued + timedelta(minutes=15)).isoformat(),
            "event": "CLIENT_DISPLAYED",
            "displayed_at": issued.isoformat(),
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["receipt_id"] == str(gateway.receipt_id)
    assert response.json()["duplicate"] is True
    assert response.json()["metering_status"] == "DISABLED"
    assert response.json()["usage_operation_id"] is None
    assert response.headers["API-Version"] == "1"


def test_question_route_records_request_without_fabricating_answer() -> None:
    gateway = WorkflowGateway()
    app = _app(gateway)
    response = _request(
        app,
        "POST",
        f"/v1/explanations/{uuid4()}/questions",
        headers={"Authorization": "Bearer token", "Idempotency-Key": "question-1"},
        json={
            "message": "Поясните показатель",
            "dialog_id": str(gateway.dialog_id),
            "expected_dialog_version": 1,
        },
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "dialog_id": str(gateway.dialog_id),
        "message_id": str(gateway.message_id),
        "dialog_version": 2,
        "decision_id": str(gateway.decision_id),
        "revision_id": str(gateway.revision_id),
        "answer_status": "UNAVAILABLE",
        "intent_source": "template",
        "answer": None,
        "available_topics": [],
    }


def test_first_question_creates_dialog_and_returns_created_status() -> None:
    gateway = WorkflowGateway()
    gateway.created_dialog = True
    app = _app(gateway)
    response = _request(
        app,
        "POST",
        f"/v1/explanations/{uuid4()}/questions",
        headers={"Authorization": "Bearer token", "Idempotency-Key": "question-first"},
        json={"message": "Поясните показатель"},
    )
    assert response.status_code == 201, response.text
    assert response.json()["dialog_id"] == str(gateway.dialog_id)
    assert response.json()["answer_status"] == "TOPICS_SUGGESTED"
    assert response.json()["available_topics"] == ["REASON", "CALCULATION"]


def test_expired_dialog_read_returns_explicit_gone_status() -> None:
    app = _app(WorkflowGateway())
    response = _request(
        app,
        "GET",
        f"/v1/dialogs/{uuid4()}",
        headers={"Authorization": "Bearer token"},
    )
    assert response.status_code == 410, response.text
    assert response.json()["code"] == "DIALOG_EXPIRED"


def test_expired_dialog_question_returns_explicit_gone_status() -> None:
    gateway = WorkflowGateway()
    gateway.question_error = QuestionDialogExpired("dialog expired")
    app = _app(gateway)
    response = _request(
        app,
        "POST",
        f"/v1/explanations/{uuid4()}/questions",
        headers={"Authorization": "Bearer token", "Idempotency-Key": "question-expired"},
        json={
            "message": "Поясните показатель",
            "dialog_id": str(gateway.dialog_id),
            "expected_dialog_version": 1,
        },
    )
    assert response.status_code == 410, response.text
    assert response.json()["code"] == "DIALOG_EXPIRED"


def test_dialog_message_limit_returns_stable_conflict_code() -> None:
    gateway = WorkflowGateway()
    gateway.question_error = QuestionQuotaExceeded("dialog is at message limit")
    app = _app(gateway)
    response = _request(
        app,
        "POST",
        f"/v1/explanations/{uuid4()}/questions",
        headers={"Authorization": "Bearer token", "Idempotency-Key": "question-quota"},
        json={
            "message": "Поясните показатель",
            "dialog_id": str(gateway.dialog_id),
            "expected_dialog_version": 1,
        },
    )
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "DIALOG_QUOTA_EXCEEDED"


def test_new_question_on_superseded_revision_returns_revision_superseded() -> None:
    gateway = WorkflowGateway()
    gateway.question_error = QuestionRevisionSuperseded("revision superseded")
    app = _app(gateway)
    response = _request(
        app,
        "POST",
        f"/v1/explanations/{uuid4()}/questions",
        headers={"Authorization": "Bearer token", "Idempotency-Key": "question-new-on-old"},
        json={"message": "Поясните показатель"},
    )
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "REVISION_SUPERSEDED"


def test_review_create_and_read_routes_keep_created_state_authoritative() -> None:
    gateway = WorkflowGateway()
    app = _app(gateway)
    headers = {"Authorization": "Bearer token", "Idempotency-Key": "review-1"}
    created = _request(
        app,
        "POST",
        f"/v1/explanations/{uuid4()}/reviews",
        headers=headers,
        json={"category": "DATA_INCORRECT", "reason_code": "INCOME_DISPUTED"},
    )
    assert created.status_code == 201, created.text
    assert created.json()["state"] == "CREATED"
    assert created.json()["state_version"] == 1

    read = _request(
        app,
        "GET",
        f"/v1/reviews/{gateway.review_id}",
        headers={"Authorization": "Bearer token"},
    )
    assert read.status_code == 200, read.text
    assert read.json()["state"] == "CREATED"
    assert read.json()["history"][0]["source"] == "CREDITSHIELD"


def test_review_event_route_returns_dependency_unavailable_until_authority_is_approved() -> None:
    gateway = WorkflowGateway()
    app = _app(gateway)
    response = _request(
        app,
        "POST",
        f"/v1/reviews/{gateway.review_id}/events",
        headers={"Authorization": "Bearer token", "Idempotency-Key": "transport-1"},
        json={
            "event_id": "bank-event-1",
            "event_version": 1,
            "expected_state_version": 1,
            "occurred_at": datetime.now(UTC).isoformat(),
            "event_type": "STATE_CHANGED",
            "target_state": "IN_REVIEW",
        },
    )
    assert response.status_code == 503
    assert response.json()["code"] == "DEPENDENCY_UNAVAILABLE"


def test_workflow_routes_require_authentication_and_idempotency() -> None:
    app = _app(WorkflowGateway())
    no_auth = _request(
        app,
        "GET",
        f"/v1/reviews/{uuid4()}",
    )
    assert no_auth.status_code == 401
    no_key = _request(
        app,
        "POST",
        f"/v1/explanations/{uuid4()}/reviews",
        headers={"Authorization": "Bearer token"},
        json={"category": "DATA_INCORRECT", "reason_code": "INCOME_DISPUTED"},
    )
    assert no_key.status_code == 422


def test_workflow_route_openapi_ids_and_permissions_are_stable() -> None:
    app = _app(WorkflowGateway())
    schema = _request(app, "GET", "/openapi.json").json()
    expected = {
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
        ("/v1/reviews/{review_id}/events", "post", "acceptReviewEvent", "reviews:events:write"),
    }
    for path, method, operation_id, permission in expected:
        operation = schema["paths"][path][method]
        assert operation["operationId"] == operation_id
        assert operation["security"] == [{"ServiceBearer": []}]
        assert operation["x-required-permission"] == permission
