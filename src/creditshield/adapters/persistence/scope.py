"""Verified service identity and tenant scope value objects."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True, slots=True)
class TenantScope:
    organization_id: UUID
    subject_id: UUID | None
    integration_id: UUID


@dataclass(frozen=True, slots=True)
class ServiceIdentity:
    organization_id: UUID
    integration_id: UUID
    credential_id: UUID
    environment: str
    permissions: frozenset[str]

    def require(self, permission: str) -> None:
        if permission not in self.permissions:
            raise PermissionError("service credential lacks the required permission")

    def bind_subject(self, subject_id: UUID) -> TenantScope:
        return TenantScope(
            organization_id=self.organization_id,
            subject_id=subject_id,
            integration_id=self.integration_id,
        )
