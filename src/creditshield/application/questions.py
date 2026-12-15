"""Application contract for questions tied to a specific explanation revision."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID


class QuestionVersionConflict(ValueError):
    """The active dialog version no longer matches the caller's precondition."""


class QuestionSessionUnavailable(RuntimeError):
    """No approved active dialog is available for this question."""


@dataclass(frozen=True, slots=True)
class QuestionResult:
    dialog_id: UUID
    message_id: UUID
    dialog_version: int
    decision_id: UUID
    revision_id: UUID
    created_at: datetime
    answer_status: str = "UNAVAILABLE"
    intent_source: str = "template"
    answer: str | None = None
    available_topics: tuple[str, ...] = ()


class QuestionGateway(Protocol):
    async def ask_question(
        self,
        *,
        service_token: str,
        explanation_id: UUID,
        idempotency_key: str,
        payload: dict[str, object],
    ) -> QuestionResult: ...


async def ask_question(
    gateway: QuestionGateway,
    *,
    service_token: str,
    explanation_id: UUID,
    idempotency_key: str,
    payload: dict[str, object],
) -> QuestionResult:
    """Append a question to its existing dialog and return only a safe result."""

    return await gateway.ask_question(
        service_token=service_token,
        explanation_id=explanation_id,
        idempotency_key=idempotency_key,
        payload=payload,
    )
