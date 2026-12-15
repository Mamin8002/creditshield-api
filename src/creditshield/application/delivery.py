"""Application contract for bank-confirmed client display receipts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID


class DeliveryConflict(ValueError):
    """The receipt does not match an issued delivery or conflicts with prior use."""


@dataclass(frozen=True, slots=True)
class DeliveryReceiptResult:
    receipt_id: UUID
    delivery_id: str
    accepted_at: datetime
    duplicate: bool
    metering_status: str
    usage_operation_id: UUID | None = None


class DeliveryReceiptGateway(Protocol):
    async def accept_delivery_receipt(
        self,
        *,
        service_token: str,
        explanation_id: UUID,
        idempotency_key: str,
        payload: dict[str, object],
    ) -> DeliveryReceiptResult: ...


async def accept_delivery_receipt(
    gateway: DeliveryReceiptGateway,
    *,
    service_token: str,
    explanation_id: UUID,
    idempotency_key: str,
    payload: dict[str, object],
) -> DeliveryReceiptResult:
    """Record an authenticated CLIENT_DISPLAYED event through one atomic gateway call."""

    return await gateway.accept_delivery_receipt(
        service_token=service_token,
        explanation_id=explanation_id,
        idempotency_key=idempotency_key,
        payload=payload,
    )
