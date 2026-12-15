"""Application use cases for explanation and scenario resources."""

from typing import Any
from uuid import UUID

from creditshield.application.ports import (
    ExplanationGatewayPort,
    ExplanationRecord,
    ScenarioRecord,
)


async def enqueue_explanation(
    gateway: ExplanationGatewayPort,
    *,
    service_token: str,
    decision_id: UUID,
    idempotency_key: str,
) -> ExplanationRecord:
    return await gateway.enqueue_explanation(
        service_token=service_token, decision_id=decision_id, idempotency_key=idempotency_key
    )


async def read_explanation(
    gateway: ExplanationGatewayPort, *, service_token: str, explanation_id: UUID
) -> ExplanationRecord:
    return await gateway.read_explanation(
        service_token=service_token, explanation_id=explanation_id
    )


async def create_unsupported_scenario(
    gateway: ExplanationGatewayPort,
    *,
    service_token: str,
    explanation_id: UUID,
    idempotency_key: str,
    payload: dict[str, Any],
    base_revision_id: UUID,
    base_version: int,
    changes: dict[str, Any],
) -> ScenarioRecord:
    return await gateway.create_unsupported_scenario(
        service_token=service_token,
        explanation_id=explanation_id,
        idempotency_key=idempotency_key,
        payload=payload,
        base_revision_id=base_revision_id,
        base_version=base_version,
        changes=changes,
    )
