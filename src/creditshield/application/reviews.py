"""Application contracts for client review creation and authoritative bank events."""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

from creditshield.application.resource_ports import ReviewCreated, ReviewRecord


class ReviewAuthorityUnavailable(RuntimeError):
    """Bank callback authority and the owner-approved transition matrix are missing."""


class ReviewGateway(Protocol):
    async def create_review(
        self,
        *,
        service_token: str,
        explanation_id: UUID,
        idempotency_key: str,
        payload: dict[str, object],
    ) -> ReviewCreated: ...

    async def get_review(self, *, service_token: str, review_id: UUID) -> ReviewRecord: ...

    async def accept_review_event(
        self,
        *,
        service_token: str,
        review_id: UUID,
        idempotency_key: str,
        payload: dict[str, object],
    ) -> object: ...


async def create_review(
    gateway: ReviewGateway,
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
    gateway: ReviewGateway, *, service_token: str, review_id: UUID
) -> ReviewRecord:
    return await gateway.get_review(service_token=service_token, review_id=review_id)


async def accept_review_event(
    gateway: ReviewGateway,
    *,
    service_token: str,
    review_id: UUID,
    idempotency_key: str,
    payload: dict[str, object],
) -> object:
    """Submit a bank callback for validation by a separately approved authority."""

    return await gateway.accept_review_event(
        service_token=service_token,
        review_id=review_id,
        idempotency_key=idempotency_key,
        payload=payload,
    )
