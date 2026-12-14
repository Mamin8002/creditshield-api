"""Service API-key issuance, rotation, revocation and verification."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from creditshield.adapters.persistence.audit import append_audit_event
from creditshield.adapters.persistence.models import (
    Integration,
    Organization,
    ServiceAPIKey,
)
from creditshield.adapters.persistence.scope import ServiceIdentity

_TOKEN_PATTERN = re.compile(r"^(cs_(?:test|production)_[0-9a-f]{12})_([A-Za-z0-9_-]{43})$")


class InvalidServiceCredential(PermissionError):
    """Credential is unknown, revoked, expired or invalid for this environment."""


@dataclass(frozen=True, slots=True)
class IssuedAPIKey:
    credential_id: UUID
    token: str
    prefix: str
    expires_at: datetime | None


async def _require_migrator(session: AsyncSession) -> None:
    current_role = await session.scalar(text("SELECT current_user"))
    if current_role != "creditshield_migrator":
        raise PermissionError(
            "service API-key lifecycle is restricted to the protected operator role"
        )


async def _require_active_organization(session: AsyncSession, organization_id: UUID) -> None:
    organization = await session.scalar(
        select(Organization)
        .where(Organization.id == organization_id, Organization.status == "ACTIVE")
        .with_for_update()
    )
    if organization is None:
        raise InvalidServiceCredential("organization is unavailable")


def _digest(token: str, pepper: str) -> bytes:
    return hmac.new(pepper.encode("utf-8"), token.encode("ascii"), hashlib.sha256).digest()


async def issue_api_key(
    session: AsyncSession,
    *,
    organization_id: UUID,
    integration_id: UUID,
    permissions: set[str],
    environment: str,
    pepper: str,
    expires_at: datetime | None = None,
    rotated_from_id: UUID | None = None,
) -> IssuedAPIKey:
    """Issue a one-time token; only an HMAC verification digest is persisted."""

    await _require_migrator(session)
    if environment not in {"test", "production"} or len(pepper) < 32:
        raise ValueError("invalid credential environment or key pepper")
    await _require_active_organization(session, organization_id)
    if rotated_from_id is not None:
        parent = await session.scalar(
            select(ServiceAPIKey)
            .where(
                ServiceAPIKey.id == rotated_from_id,
                ServiceAPIKey.organization_id == organization_id,
                ServiceAPIKey.integration_id == integration_id,
                ServiceAPIKey.environment == environment,
                ServiceAPIKey.revoked_at.is_(None),
            )
            .with_for_update()
        )
        if parent is None or (
            parent.expires_at is not None and parent.expires_at <= datetime.now(UTC)
        ):
            raise InvalidServiceCredential("rotation source is unavailable")
        existing_replacement = await session.scalar(
            select(ServiceAPIKey.id)
            .where(ServiceAPIKey.rotated_from_id == rotated_from_id)
            .limit(1)
        )
        if existing_replacement is not None:
            raise InvalidServiceCredential("credential already has a replacement")
    integration = await session.scalar(
        select(Integration)
        .where(
            Integration.organization_id == organization_id,
            Integration.id == integration_id,
            Integration.status == "ACTIVE",
            Integration.environment == environment,
        )
        .with_for_update()
    )
    if integration is None:
        raise InvalidServiceCredential("integration is unavailable")
    allowed = set(integration.permissions)
    if not permissions or not permissions.issubset(allowed):
        raise PermissionError("requested permissions exceed integration grants")
    if expires_at is not None and expires_at <= datetime.now(UTC):
        raise ValueError("credential expiry must be in the future")

    prefix = f"cs_{environment}_{secrets.token_hex(6)}"
    token = f"{prefix}_{secrets.token_urlsafe(32)}"
    credential = ServiceAPIKey(
        organization_id=organization_id,
        integration_id=integration_id,
        key_prefix=prefix,
        verification_hash=_digest(token, pepper),
        token_digest=hashlib.sha256(token.encode("ascii")).digest(),
        environment=environment,
        permissions=sorted(permissions),
        expires_at=expires_at,
        rotated_from_id=rotated_from_id,
    )
    session.add(credential)
    await session.flush()
    await append_audit_event(
        session,
        organization_id=organization_id,
        subject_id=None,
        actor_type="ADMIN",
        actor_id=str(integration_id),
        action="SERVICE_KEY_ISSUED",
        resource_type="service_api_key",
        resource_id=str(credential.id),
        check_result="ALLOWED",
        metadata_safe={"environment": environment, "permissions": sorted(permissions)},
    )
    return IssuedAPIKey(credential.id, token, prefix, expires_at)


async def rotate_api_key(
    session: AsyncSession,
    *,
    identity: ServiceIdentity,
    credential_id: UUID,
    pepper: str,
    expires_at: datetime | None = None,
) -> IssuedAPIKey:
    """Stage a replacement while keeping the old key valid until explicit revocation."""

    await _require_migrator(session)
    await _require_active_organization(session, identity.organization_id)
    old = await session.scalar(
        select(ServiceAPIKey)
        .where(
            ServiceAPIKey.id == credential_id,
            ServiceAPIKey.organization_id == identity.organization_id,
            ServiceAPIKey.integration_id == identity.integration_id,
            ServiceAPIKey.revoked_at.is_(None),
        )
        .with_for_update()
    )
    if old is None:
        raise InvalidServiceCredential("credential is unavailable")
    now = datetime.now(UTC)
    if old.expires_at is not None and old.expires_at <= now:
        raise InvalidServiceCredential("expired credential cannot be rotated")
    integration = await session.scalar(
        select(Integration)
        .where(
            Integration.organization_id == identity.organization_id,
            Integration.id == identity.integration_id,
            Integration.status == "ACTIVE",
            Integration.environment == old.environment,
        )
        .with_for_update()
    )
    if integration is None:
        raise InvalidServiceCredential("integration is unavailable")
    replacement_permissions = set(old.permissions).intersection(integration.permissions)
    if not replacement_permissions:
        raise PermissionError("integration no longer grants any permission on this key")
    replacement = await issue_api_key(
        session,
        organization_id=identity.organization_id,
        integration_id=identity.integration_id,
        permissions=replacement_permissions,
        environment=old.environment,
        pepper=pepper,
        expires_at=expires_at if expires_at is not None else old.expires_at,
        rotated_from_id=old.id,
    )
    await append_audit_event(
        session,
        organization_id=identity.organization_id,
        subject_id=None,
        actor_type="SERVICE",
        actor_id=str(identity.credential_id),
        action="SERVICE_KEY_ROTATED",
        resource_type="service_api_key",
        resource_id=str(old.id),
        check_result="ALLOWED",
        metadata_safe={
            "replacement_id": str(replacement.credential_id),
            "old_key_remains_active": True,
        },
    )
    return replacement


async def revoke_api_key(
    session: AsyncSession, *, identity: ServiceIdentity, credential_id: UUID
) -> bool:
    """Revoke a credential within the caller's organization/integration scope."""

    await _require_migrator(session)
    credential = await session.scalar(
        select(ServiceAPIKey)
        .where(
            ServiceAPIKey.id == credential_id,
            ServiceAPIKey.organization_id == identity.organization_id,
            ServiceAPIKey.integration_id == identity.integration_id,
        )
        .with_for_update()
    )
    if credential is None:
        return False
    if credential.revoked_at is None:
        credential.revoked_at = datetime.now(UTC)
        await append_audit_event(
            session,
            organization_id=identity.organization_id,
            subject_id=None,
            actor_type="SERVICE",
            actor_id=str(identity.credential_id),
            action="SERVICE_KEY_REVOKED",
            resource_type="service_api_key",
            resource_id=str(credential.id),
            check_result="ALLOWED",
            metadata_safe={"integration_id": str(identity.integration_id)},
        )
    return True


async def verify_api_key(
    session: AsyncSession, *, token: str, pepper: str, expected_environment: str
) -> ServiceIdentity:
    """Verify through a narrow SECURITY DEFINER lookup, then compare HMAC in constant time."""

    match = _TOKEN_PATTERN.fullmatch(token)
    if match is None or len(pepper) < 32:
        raise InvalidServiceCredential("invalid service credential")
    _prefix, _secret = match.groups()
    await session.execute(text("SET LOCAL ROLE creditshield_api"))
    row = (
        (
            await session.execute(
                text("SELECT * FROM creditshield.authenticate_service_key(:token)"),
                {"token": token},
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise InvalidServiceCredential("invalid service credential")
    valid_digest = hmac.compare_digest(bytes(row["verification_hash"]), _digest(token, pepper))
    now = datetime.now(UTC)
    if (
        not valid_digest
        or row["revoked_at"] is not None
        or (row["expires_at"] is not None and row["expires_at"] <= now)
        or row["environment"] != expected_environment
        or row["integration_status"] != "ACTIVE"
        or row["integration_environment"] != expected_environment
    ):
        raise InvalidServiceCredential("invalid service credential")
    integration_permissions = row.get("integration_permissions")
    key_permissions = row.get("permissions")
    if (
        not isinstance(integration_permissions, (list, tuple))
        or not isinstance(key_permissions, (list, tuple))
        or any(not isinstance(item, str) for item in (*integration_permissions, *key_permissions))
    ):
        raise InvalidServiceCredential("current service permissions are unavailable")
    effective_permissions = frozenset(key_permissions) & frozenset(integration_permissions)
    if not effective_permissions:
        raise InvalidServiceCredential("service credential has no active permissions")
    await session.execute(text("SELECT creditshield.touch_service_key(:token)"), {"token": token})
    return ServiceIdentity(
        organization_id=row["organization_id"],
        integration_id=row["integration_id"],
        credential_id=row["credential_id"],
        environment=row["environment"],
        permissions=effective_permissions,
    )
