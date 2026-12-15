"""Pure ports for client resource workflows."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID


@dataclass(frozen=True, slots=True)
class DialogMessageRecord:
    id: UUID
    role: Literal["USER", "ASSISTANT"]
    content: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class DialogRecord:
    id: UUID
    explanation_id: UUID
    decision_id: UUID
    revision_id: UUID
    revision_version: int
    historical: bool
    version: int
    messages: tuple[DialogMessageRecord, ...]


@dataclass(frozen=True, slots=True)
class ReviewRecord:
    id: UUID
    decision_id: UUID
    revision_id: UUID
    state: str
    state_version: int
    created_at: datetime
    updated_at: datetime
    history: tuple[tuple[str, int, datetime, str], ...]


@dataclass(frozen=True, slots=True)
class ReviewCreated:
    review_id: UUID
    decision_id: UUID
    revision_id: UUID
    created_at: datetime
    replayed: bool


@dataclass(frozen=True, slots=True)
class ReceiptAccepted:
    receipt_id: UUID
    delivery_id: str
    accepted_at: datetime
    duplicate: bool


class ClientResourceGatewayPort(Protocol):
    async def get_dialog(self, *, service_token: str, dialog_id: UUID) -> DialogRecord: ...

    async def create_review(
        self,
        *,
        service_token: str,
        explanation_id: UUID,
        idempotency_key: str,
        payload: dict[str, object],
    ) -> ReviewCreated: ...

    async def get_review(self, *, service_token: str, review_id: UUID) -> ReviewRecord: ...

    async def accept_delivery_receipt(
        self,
        *,
        service_token: str,
        explanation_id: UUID,
        idempotency_key: str,
        payload: dict[str, object],
    ) -> ReceiptAccepted: ...

    async def question_unavailable(
        self, *, service_token: str, explanation_id: UUID, payload: dict[str, object]
    ) -> None: ...

    async def review_event_unavailable(
        self, *, service_token: str, review_id: UUID, payload: dict[str, object]
    ) -> None: ...
