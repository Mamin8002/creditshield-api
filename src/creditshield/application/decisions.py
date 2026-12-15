"""Application workflows for authenticated decision-context registration."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID, uuid4

from creditshield.application.ports import (
    AuthenticatedContextRegistrationPort,
    ContextRegistrationResult,
    DecisionContextGatewayPort,
    DecisionContextRecord,
    DecisionWriteGatewayPort,
    DecisionWriteResult,
)
from creditshield.domain.canonical_json import decision_data_hash

IDEMPOTENCY_TTL = timedelta(hours=24)


class AuthenticationFailure(Exception):
    """The service credential could not be authenticated."""


class IdempotencyMismatch(Exception):
    """An idempotency key was reused with a different request."""


class ContextAlreadyExists(Exception):
    """The subject already owns the immutable context slot."""


class DecisionAlreadyExists(Exception):
    """The trusted external decision reference is already registered."""


class RevisionConflictError(Exception):
    """The decision revision precondition is stale or no longer current."""


@dataclass(frozen=True, slots=True)
class RegisteredContext:
    context_id: UUID
    context_version: int
    data_hash: str
    operation: Literal["REGISTER_DECISION", "REVISE_DECISION"]
    created_at: datetime
    replayed: bool


async def register_context(
    gateway: DecisionContextGatewayPort,
    *,
    idempotency_key: str,
    payload: dict[str, Any],
    subject_binding_ref_hash: bytes,
    related_decision_id: UUID | None,
) -> RegisteredContext:
    """Reserve the stable retry key and persist the context in one DB transaction."""

    operation = payload["target_operation"]
    if operation not in {"REGISTER_DECISION", "REVISE_DECISION"}:
        raise ValueError("unsupported decision context operation")
    resource_id = uuid4()
    now = datetime.now(UTC)
    reservation = await gateway.reserve(
        resource_id=resource_id,
        idempotency_key=idempotency_key,
        payload=payload,
        expires_at=now + IDEMPOTENCY_TTL,
    )
    if reservation.replayed:
        context = await gateway.get(reservation.resource_id)
        return RegisteredContext(
            context_id=context.context_id,
            context_version=context.context_version,
            data_hash=context.data_hash,
            operation=context.operation,
            created_at=context.created_at,
            replayed=True,
        )

    context_version = await gateway.next_version(operation)
    context_id = await gateway.create(
        context_id=reservation.resource_id,
        context_version=context_version,
        operation=operation,
        related_decision_id=related_decision_id,
        subject_binding_ref_hash=subject_binding_ref_hash,
        product_code=payload["product_code"],
        profile_version=payload["profile_version"],
        trusted_metadata=payload["trusted_metadata"],
        data_hash=payload["data_hash"],
    )
    context = await gateway.get(context_id)
    return RegisteredContext(
        context_id=context.context_id,
        context_version=context.context_version,
        data_hash=context.data_hash,
        operation=context.operation,
        created_at=context.created_at,
        replayed=False,
    )


async def register_authenticated_context(
    gateway: AuthenticatedContextRegistrationPort,
    *,
    service_token: str,
    subject_ref: str,
    subject_binding_ref: str,
    idempotency_key: str,
    payload: dict[str, Any],
    related_decision_id: UUID | None,
) -> ContextRegistrationResult:
    """Delegate the complete authenticated transaction to its persistence gateway."""

    return await gateway.register_authenticated_context(
        service_token=service_token,
        subject_ref=subject_ref,
        subject_binding_ref=subject_binding_ref,
        idempotency_key=idempotency_key,
        payload=payload,
        related_decision_id=related_decision_id,
    )


async def register_decision(
    gateway: DecisionWriteGatewayPort,
    *,
    service_token: str,
    context_id: UUID,
    idempotency_key: str,
    feature_snapshot: dict[str, Any],
) -> DecisionWriteResult:
    data_hash = decision_data_hash(
        schema_version="creditshield.decision-features.v1",
        operation="REGISTER_DECISION",
        body=feature_snapshot,
    )
    return await gateway.create_decision(
        service_token=service_token,
        context_id=context_id,
        idempotency_key=idempotency_key,
        feature_snapshot=feature_snapshot,
        data_hash=data_hash,
    )


async def revise_decision(
    gateway: DecisionWriteGatewayPort,
    *,
    service_token: str,
    context_id: UUID,
    decision_id: UUID,
    idempotency_key: str,
    payload: dict[str, Any],
    feature_snapshot: dict[str, Any],
    expected_version: int,
    previous_revision_id: UUID,
    reason_code: str,
) -> DecisionWriteResult:
    data_hash = decision_data_hash(
        schema_version="creditshield.decision-revision.v1",
        operation="REVISE_DECISION",
        body=payload,
    )
    return await gateway.create_revision(
        service_token=service_token,
        context_id=context_id,
        decision_id=decision_id,
        idempotency_key=idempotency_key,
        payload=payload,
        feature_snapshot=feature_snapshot,
        data_hash=data_hash,
        expected_version=expected_version,
        previous_revision_id=previous_revision_id,
        reason_code=reason_code,
    )


def validate_context_binding(
    context: DecisionContextRecord, *, data_hash: str, operation: str
) -> None:
    if context.operation != operation or context.data_hash != data_hash:
        raise ValueError("decision payload does not match its immutable trusted context")
