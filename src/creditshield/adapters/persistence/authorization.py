"""Permission checks and client-subject binding for authenticated integrations."""

from __future__ import annotations

import hmac
from collections.abc import Mapping
from typing import Any, cast
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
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


def subject_binding_reference_hash(
    binding_reference: str, pepper: str, *, organization_id: UUID
) -> bytes:
    """Pseudonymize a bank-attested binding in a separate organization namespace."""

    if not binding_reference or len(binding_reference) > 160 or len(pepper) < 32:
        raise ValueError("invalid subject binding reference or reference-hash pepper")
    message = (
        b"creditshield.subject-binding.v1\x00"
        + organization_id.bytes
        + b"\x00"
        + binding_reference.encode("utf-8")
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


async def bind_client_reference(
    session: AsyncSession,
    *,
    identity: ServiceIdentity,
    service_token: str,
    external_reference: str,
    pepper: str,
    permission: str,
    create_subject: bool = False,
) -> TenantScope:
    """Resolve a raw bank reference after authentication, namespaced by its organization."""

    if session.info.get("creditshield_service_identity") != identity:
        raise PermissionError(
            "service identity is not bound to the active authenticated transaction"
        )
    identity.require(permission)
    reference_hash = subject_reference_hash(
        external_reference, pepper, organization_id=identity.organization_id
    )
    await session.execute(
        text(
            "SELECT creditshield.set_api_tenant_scope("
            ":service_token, :subject_ref_hash, :create_subject)"
        ),
        {
            "service_token": service_token,
            "subject_ref_hash": reference_hash,
            "create_subject": create_subject,
        },
    )
    subject_id = cast(
        UUID | None,
        await session.scalar(text("SELECT creditshield.current_subject_id()")),
    )
    if subject_id is None:
        raise PermissionError("client subject is unavailable in the active organization scope")
    return identity.bind_subject(subject_id)


async def bind_client_context(
    session: AsyncSession,
    *,
    identity: ServiceIdentity,
    service_token: str,
    context_id: UUID,
    permission: str,
) -> TenantScope:
    """Bind the authenticated request to the subject of an existing context."""

    if session.info.get("creditshield_service_identity") != identity:
        raise PermissionError(
            "service identity is not bound to the active authenticated transaction"
        )
    identity.require(permission)
    try:
        await session.execute(
            text(
                "SELECT creditshield.set_api_tenant_scope_from_context(:service_token, :context_id)"
            ),
            {"service_token": service_token, "context_id": context_id},
        )
    except SQLAlchemyError as exc:
        raise PermissionError("decision context is unavailable") from exc
    subject_id = cast(
        UUID | None,
        await session.scalar(text("SELECT creditshield.current_subject_id()")),
    )
    if subject_id is None:
        raise PermissionError("decision context is unavailable in the authenticated tenant")
    return identity.bind_subject(subject_id)


async def bind_client_resource(
    session: AsyncSession,
    *,
    identity: ServiceIdentity,
    service_token: str,
    resource_type: str,
    resource_id: UUID,
    permission: str,
) -> TenantScope:
    """Bind scope to a tenant-owned resource through the migration's strict whitelist."""

    if session.info.get("creditshield_service_identity") != identity:
        raise PermissionError(
            "service identity is not bound to the active authenticated transaction"
        )
    identity.require(permission)
    if resource_type not in {"DECISION", "EXPLANATION", "REVIEW", "CONVERSATION"}:
        raise ValueError("unsupported resource scope type")
    try:
        await session.execute(
            text(
                "SELECT creditshield.set_api_tenant_scope_from_resource("
                ":service_token, :resource_type, :resource_id)"
            ),
            {
                "service_token": service_token,
                "resource_type": resource_type,
                "resource_id": resource_id,
            },
        )
    except SQLAlchemyError as exc:
        raise PermissionError("resource is unavailable") from exc
    subject_id = cast(
        UUID | None,
        await session.scalar(text("SELECT creditshield.current_subject_id()")),
    )
    if subject_id is None:
        raise PermissionError("resource is unavailable in the authenticated tenant")
    return identity.bind_subject(subject_id)


async def current_disclosure_policy(session: AsyncSession) -> Mapping[str, Any]:
    """Read the effective disclosure policy on every request under active RLS scope."""

    result = await session.execute(text("SELECT * FROM creditshield.current_disclosure_policy()"))
    row = result.mappings().one_or_none()
    if row is None:
        raise RuntimeError("no active disclosure policy is available")
    return cast(Mapping[str, Any], row)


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
