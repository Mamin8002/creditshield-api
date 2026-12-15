"""Application use cases for client-visible resources."""

from uuid import UUID

from creditshield.application.resource_ports import (
    ClientResourceGatewayPort,
    DialogRecord,
    ReceiptAccepted,
    ReviewCreated,
    ReviewRecord,
)


class ResourceConflict(ValueError):
    """The requested resource workflow conflicts with its current version."""


class DialogExpired(RuntimeError):
    """The dialog reached its configured lifetime and can no longer be read or extended."""


async def read_dialog(
    gateway: ClientResourceGatewayPort, *, service_token: str, dialog_id: UUID
) -> DialogRecord:
    return await gateway.get_dialog(service_token=service_token, dialog_id=dialog_id)


async def open_review(
    gateway: ClientResourceGatewayPort,
    *,
    service_token: str,
    explanation_id: UUID,
    idempotency_key: str,
    payload: dict[str, object],
) -> ReviewCreated:
    return await gateway.create_review(
        service_token=service_token,
        explanation_id=explanation_id,
        idempotency_key=idempotency_key,
        payload=payload,
    )


async def read_review(
    gateway: ClientResourceGatewayPort, *, service_token: str, review_id: UUID
) -> ReviewRecord:
    return await gateway.get_review(service_token=service_token, review_id=review_id)


async def record_delivery_receipt(
    gateway: ClientResourceGatewayPort,
    *,
    service_token: str,
    explanation_id: UUID,
    idempotency_key: str,
    payload: dict[str, object],
) -> ReceiptAccepted:
    return await gateway.accept_delivery_receipt(
        service_token=service_token,
        explanation_id=explanation_id,
        idempotency_key=idempotency_key,
        payload=payload,
    )


async def ask_question(
    gateway: ClientResourceGatewayPort,
    *,
    service_token: str,
    explanation_id: UUID,
    payload: dict[str, object],
) -> None:
    await gateway.question_unavailable(
        service_token=service_token, explanation_id=explanation_id, payload=payload
    )


async def accept_review_event(
    gateway: ClientResourceGatewayPort,
    *,
    service_token: str,
    review_id: UUID,
    payload: dict[str, object],
) -> None:
    await gateway.review_event_unavailable(
        service_token=service_token, review_id=review_id, payload=payload
    )
