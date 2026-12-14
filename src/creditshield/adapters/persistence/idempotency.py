"""Concurrent-safe, tenant-scoped idempotency reservations."""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from creditshield.adapters.persistence.models import IdempotencyRecord
from creditshield.domain.canonical_json import canonical_sha256


class IdempotencyConflict(ValueError):
    """The same idempotency key was reused for a different request fingerprint."""


@dataclass(frozen=True, slots=True)
class IdempotencyReservation:
    resource_id: UUID
    response_status: int
    replayed: bool


def request_fingerprint(payload: object) -> str:
    """Hash a validated request body using the shared exact-decimal canonicalizer."""

    return canonical_sha256(payload)


def operation_fingerprint(
    *,
    operation_id: str,
    target: str | None,
    body: object,
    context_ref: tuple[str, int] | None,
    subject: str | None,
    profile_version: str | None,
    expected_dialog_version: int | None,
    semantic_params: object | None,
) -> str:
    """Build the normative REST v1 operation fingerprint envelope."""

    if not operation_id:
        raise ValueError("operationId is required for an operation fingerprint")
    normalized_context = [context_ref[0], context_ref[1]] if context_ref is not None else None
    return canonical_sha256(
        [
            "op-v1",
            "creditshield.rest.v1",
            operation_id,
            target,
            body,
            normalized_context,
            subject,
            profile_version,
            expected_dialog_version,
            semantic_params,
        ]
    )


def idempotency_key_hash(key: str, pepper: str) -> bytes:
    if not key or len(key) > 200 or len(pepper) < 32:
        raise ValueError("invalid idempotency key or key-hash pepper")
    return hmac.new(pepper.encode("utf-8"), key.encode("utf-8"), hashlib.sha256).digest()


async def reserve_idempotency(
    session: AsyncSession,
    *,
    organization_id: UUID,
    integration_id: UUID,
    subject_id: UUID | None,
    operation_id: str,
    target_key: str,
    idempotency_key: str,
    payload: object,
    resource_type: str,
    resource_id: UUID,
    response_status: int,
    expires_at: datetime,
    pepper: str,
    fingerprint_target: str | None = None,
    context_ref: tuple[str, int] | None = None,
    profile_version: str | None = None,
    expected_dialog_version: int | None = None,
    semantic_params: object | None = None,
    now: datetime | None = None,
) -> IdempotencyReservation:
    """Atomically reserve a request key or return its previous committed result.

    The caller owns the surrounding transaction and must create the business resource
    in that same transaction. The database unique constraint serializes concurrent retries.
    """

    current_time = now or datetime.now(UTC)
    if current_time.tzinfo is None or current_time.utcoffset() is None:
        raise ValueError("idempotency current time must be timezone-aware")
    if expires_at.tzinfo is None or expires_at.utcoffset() is None:
        raise ValueError("idempotency expiry must be timezone-aware")
    if expires_at <= current_time:
        raise ValueError("idempotency expiry must be in the future")
    if not operation_id or not target_key or not resource_type:
        raise ValueError("operation, target and resource type are required")
    current_scope = await session.execute(
        text(
            "SELECT creditshield.current_organization_id() AS organization_id, "
            "creditshield.current_integration_id() AS integration_id, "
            "creditshield.current_subject_id() AS subject_id"
        )
    )
    scope_row = current_scope.mappings().one_or_none()
    if scope_row is None or (
        scope_row["organization_id"] != organization_id
        or scope_row["integration_id"] != integration_id
        or scope_row["subject_id"] != subject_id
    ):
        raise PermissionError("idempotency reservation does not match the active tenant scope")
    fingerprint = operation_fingerprint(
        operation_id=operation_id,
        target=fingerprint_target,
        body=payload,
        context_ref=context_ref,
        subject=str(subject_id) if subject_id is not None else None,
        profile_version=profile_version,
        expected_dialog_version=expected_dialog_version,
        semantic_params=semantic_params,
    )
    key_hash = idempotency_key_hash(idempotency_key, pepper)
    values = {
        "organization_id": organization_id,
        "integration_id": integration_id,
        "subject_id": subject_id,
        "operation_id": operation_id,
        "target_key": target_key,
        "key_hash": key_hash,
        "fingerprint": fingerprint,
        "resource_type": resource_type,
        "resource_id": resource_id,
        "response_status": response_status,
        "expires_at": expires_at,
    }
    inserted = await session.scalar(
        insert(IdempotencyRecord)
        .values(**values)
        .on_conflict_do_nothing(constraint="uq_idempotency_scope_key")
        .returning(IdempotencyRecord.id)
    )
    if inserted is not None:
        return IdempotencyReservation(resource_id, response_status, replayed=False)

    existing = await session.scalar(
        select(IdempotencyRecord)
        .where(
            IdempotencyRecord.organization_id == organization_id,
            IdempotencyRecord.integration_id == integration_id,
            IdempotencyRecord.operation_id == operation_id,
            IdempotencyRecord.target_key == target_key,
            IdempotencyRecord.key_hash == key_hash,
        )
        .with_for_update()
    )
    if existing is None:
        raise RuntimeError("idempotency conflict row disappeared inside the transaction")
    if existing.expires_at <= current_time:
        existing.fingerprint = fingerprint
        existing.resource_type = resource_type
        existing.resource_id = resource_id
        existing.response_status = response_status
        existing.expires_at = expires_at
        existing.subject_id = subject_id
        await session.flush()
        return IdempotencyReservation(resource_id, response_status, replayed=False)
    if not hmac.compare_digest(existing.fingerprint, fingerprint):
        raise IdempotencyConflict("idempotency key was already used with a different request")
    return IdempotencyReservation(
        resource_id=existing.resource_id,
        response_status=existing.response_status,
        replayed=True,
    )
