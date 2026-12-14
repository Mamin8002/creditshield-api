"""Permission checks and client-subject binding for authenticated integrations."""

from __future__ import annotations

import hmac
from typing import cast
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from creditshield.adapters.persistence.scope import ServiceIdentity, TenantScope


def subject_reference_hash(external_reference: str, pepper: str, *, organization_id: UUID) -> bytes:
    """Pseudonymize a client reference within its trusted organization namespace."""

    if not external_reference or len(external_reference) > 160 or len(pepper) < 32:
        raise ValueError("invalid client reference or reference-hash pepper")
    message = (
        b"creditshield.subject.v1\x00"
        + organization_id.bytes
        + b"\x00"
        + external_reference.encode("utf-8")
    )
    return hmac.new(pepper.encode("utf-8"), message, "sha256").digest()


def require_permission(identity: ServiceIdentity, permission: str) -> None:
    identity.require(permission)


async def bind_client_subject(
    session: AsyncSession, *, identity: ServiceIdentity, subject_id: UUID
) -> TenantScope:
    """Verify the subject exists in this bank tenant before binding it to a request."""

    if session.info.get("creditshield_service_identity") != identity:
        raise PermissionError(
            "service identity is not bound to the active authenticated transaction"
        )
    active_subject_id = await session.scalar(text("SELECT creditshield.current_subject_id()"))
    if active_subject_id != subject_id:
        raise PermissionError(
            "client subject does not match the bank reference bound to this request"
        )
    return identity.bind_subject(subject_id)


async def resolve_client_subject(session: AsyncSession, *, external_ref_hash: bytes) -> UUID | None:
    """Resolve a client reference inside the verified organization scope only."""

    if len(external_ref_hash) != 32:
        raise ValueError("external client reference hash must be 32 bytes")
    return cast(
        UUID | None,
        await session.scalar(
            text("SELECT creditshield.resolve_client_subject(:external_ref_hash)"),
            {"external_ref_hash": external_ref_hash},
        ),
    )


async def register_client_subject(session: AsyncSession, *, external_ref_hash: bytes) -> UUID:
    """Create or return an active pseudonymous client subject through a definer function."""

    if len(external_ref_hash) != 32:
        raise ValueError("external client reference hash must be 32 bytes")
    subject_id = cast(
        UUID | None,
        await session.scalar(
            text("SELECT creditshield.register_client_subject(:external_ref_hash)"),
            {"external_ref_hash": external_ref_hash},
        ),
    )
    if subject_id is None:
        raise RuntimeError("database did not return a registered client subject")
    return subject_id
