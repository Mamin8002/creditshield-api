from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from uuid import uuid4

from creditshield.application.delivery import DeliveryReceiptResult, accept_delivery_receipt
from creditshield.application.questions import QuestionResult, ask_question
from creditshield.application.resource_ports import ReviewCreated, ReviewRecord
from creditshield.application.reviews import accept_review_event, create_review, read_review


def test_delivery_application_forwards_the_validated_receipt_and_scope() -> None:
    explanation_id = uuid4()
    now = datetime.now(UTC)
    expected = DeliveryReceiptResult(uuid4(), "delivery-1", now, False, "DISABLED")

    class Gateway:
        async def accept_delivery_receipt(self, **kwargs):
            assert kwargs == {
                "service_token": "service-token",
                "explanation_id": explanation_id,
                "idempotency_key": "receipt-1",
                "payload": {"event": "CLIENT_DISPLAYED"},
            }
            return expected

    result = asyncio.run(
        accept_delivery_receipt(
            Gateway(),
            service_token="service-token",
            explanation_id=explanation_id,
            idempotency_key="receipt-1",
            payload={"event": "CLIENT_DISPLAYED"},
        )
    )
    assert result is expected


def test_question_application_forwards_payload_without_generating_an_answer() -> None:
    explanation_id = uuid4()
    now = datetime.now(UTC)
    expected = QuestionResult(uuid4(), uuid4(), 3, uuid4(), uuid4(), now)

    class Gateway:
        async def ask_question(self, **kwargs):
            assert kwargs["explanation_id"] == explanation_id
            assert kwargs["payload"] == {"message": "Поясните показатель"}
            return expected

    result = asyncio.run(
        ask_question(
            Gateway(),
            service_token="service-token",
            explanation_id=explanation_id,
            idempotency_key="question-1",
            payload={"message": "Поясните показатель"},
        )
    )
    assert result is expected
    assert result.answer_status == "UNAVAILABLE"
    assert result.answer is None
    assert result.available_topics == ()


def test_review_application_delegates_create_read_and_event_operations() -> None:
    now = datetime.now(UTC)
    review_id, explanation_id = uuid4(), uuid4()
    created = ReviewCreated(uuid4(), uuid4(), uuid4(), now, False)
    read = ReviewRecord(
        review_id,
        uuid4(),
        uuid4(),
        "CREATED",
        1,
        now,
        now,
        (("CREATED", 1, now, "CREDITSHIELD"),),
    )
    calls: list[str] = []

    class Gateway:
        async def create_review(self, **_kwargs):
            calls.append("create")
            return created

        async def get_review(self, **_kwargs):
            calls.append("read")
            return read

        async def accept_review_event(self, **kwargs):
            calls.append("event")
            assert kwargs["idempotency_key"] == "transport-retry-1"
            return None

    async def scenario() -> None:
        gateway = Gateway()
        assert (
            await create_review(
                gateway,
                service_token="service-token",
                explanation_id=explanation_id,
                idempotency_key="review-1",
                payload={"category": "DATA_INCORRECT"},
            )
        ) is created
        assert (
            await read_review(gateway, service_token="service-token", review_id=review_id) is read
        )
        await accept_review_event(
            gateway,
            service_token="service-token",
            review_id=review_id,
            idempotency_key="transport-retry-1",
            payload={"event_id": "bank-event-1"},
        )

    asyncio.run(scenario())
    assert calls == ["create", "read", "event"]
