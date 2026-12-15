"""Application contract for bank-confirmed client display receipts."""

from __future__ import annotations

from dataclasses import dataclass, field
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


@dataclass(frozen=True, slots=True)
class IssuedDeliveryEnvelope:
    """One short-lived, opaque server token for a current client projection."""

    delivery_id: str
    delivery_token: str = field(repr=False)
    revision_id: str
    result_version: int
    projection_id: str
    rule_version: str
    issued_at: datetime
    expires_at: datetime


class DeliveryEnvelopeGateway(Protocol):
    async def issue_delivery_envelope(
        self,
        *,
        service_token: str,
        explanation_id: UUID,
        decision_id: UUID,
        revision_id: UUID,
        revision_version: int,
        result_version: int,
        projection_id: UUID,
    ) -> IssuedDeliveryEnvelope | None: ...


class DeliveryReceiptGateway(Protocol):
    async def accept_delivery_receipt(
        self,
        *,
        service_token: str,
        explanation_id: UUID,
        idempotency_key: str,
        payload: dict[str, object],
    ) -> DeliveryReceiptResult: ...


async def issue_delivery_envelope(
    gateway: DeliveryEnvelopeGateway,
    *,
    service_token: str,
    explanation_id: UUID,
    decision_id: UUID,
    revision_id: UUID,
    revision_version: int,
    result_version: int,
    projection_id: UUID,
) -> IssuedDeliveryEnvelope | None:
    """Issue an envelope only after persistence revalidates the current disclosure."""

    return await gateway.issue_delivery_envelope(
        service_token=service_token,
        explanation_id=explanation_id,
        decision_id=decision_id,
        revision_id=revision_id,
        revision_version=revision_version,
        result_version=result_version,
        projection_id=projection_id,
    )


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
