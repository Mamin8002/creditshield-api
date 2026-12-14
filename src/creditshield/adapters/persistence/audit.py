"""Append-only audit event writer; failures intentionally abort the caller transaction."""

from __future__ import annotations

import re
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from creditshield.adapters.persistence.models import AuditEvent

_METADATA_PATTERNS = {
    "operation": re.compile(r"^[A-Z][A-Z_]{0,39}$"),
    "data_hash": re.compile(r"^[0-9a-f]{64}$"),
    "revision_id": re.compile(
        r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
    ),
    "context_id": re.compile(
        r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
    ),
    "replacement_id": re.compile(
        r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
    ),
    "integration_id": re.compile(
        r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
    ),
    "category": re.compile(r"^[a-z][a-z0-9_]{0,59}$"),
    "reason_code": re.compile(r"^[A-Z][A-Z0-9_.:-]{0,79}$"),
}
_ALLOWED_METADATA_KEYS = frozenset(
    {*_METADATA_PATTERNS, "environment", "permissions", "old_key_remains_active"}
)
_AUDIT_IDENTIFIER = re.compile(
    r"^(?!cs_(?:test|production)_)(?!\d{7,16}$)[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$"
)
_AUDIT_VERSION = re.compile(
    r"^(?!\d{7,16}$)(?!\d{3}[-.]\d{3}[-.]\d{4}$)[A-Za-z0-9][A-Za-z0-9_.:+-]{0,63}$"
)
_AUDIT_ACTION = re.compile(r"^[A-Z][A-Z0-9_]{0,99}$")
_AUDIT_RESOURCE_TYPE = re.compile(r"^[a-z][a-z0-9_]{0,59}$")
_AUDIT_CHECK_RESULTS = frozenset({"ALLOWED", "DENIED", "FAILED"})


def _validate_safe_metadata(value: Any) -> None:
    """Accept only the small, typed metadata vocabulary used by audit writers."""

    if not isinstance(value, dict) or len(value) > len(_ALLOWED_METADATA_KEYS):
        raise ValueError("audit metadata must be a bounded object")
    for key, nested in value.items():
        if not isinstance(key, str) or key not in _ALLOWED_METADATA_KEYS:
            raise ValueError("audit metadata contains an unsupported field")
        if key == "permissions":
            if (
                not isinstance(nested, list)
                or len(nested) > 64
                or any(
                    not isinstance(item, str)
                    or re.fullmatch(r"[a-z][a-z0-9_.:-]{0,79}", item) is None
                    for item in nested
                )
            ):
                raise ValueError("audit permission metadata must contain safe permission codes")
            continue
        if key == "environment":
            if not isinstance(nested, str) or nested not in {"test", "production"}:
                raise ValueError("audit environment metadata is invalid")
            continue
        if key == "old_key_remains_active":
            if not isinstance(nested, bool):
                raise ValueError("audit rotation state metadata must be boolean")
            continue
        pattern = _METADATA_PATTERNS[key]
        if not isinstance(nested, str) or pattern.fullmatch(nested) is None:
            raise ValueError("audit metadata values must be safe typed identifiers or codes")


async def append_audit_event(
    session: AsyncSession,
    *,
    organization_id: UUID,
    subject_id: UUID | None,
    actor_type: str,
    actor_id: str,
    action: str,
    resource_type: str,
    resource_id: str,
    check_result: str,
    resource_version: str | None = None,
    evidence_refs: list[str] | None = None,
    metadata_safe: dict[str, Any] | None = None,
) -> UUID:
    safe_metadata = {} if metadata_safe is None else metadata_safe
    _validate_safe_metadata(safe_metadata)
    if actor_type not in {"SERVICE", "WORKER", "SYSTEM", "ADMIN"}:
        raise ValueError("audit actor type is invalid")
    if not isinstance(actor_id, str) or _AUDIT_IDENTIFIER.fullmatch(actor_id) is None:
        raise ValueError("audit actor identifier must be a non-sensitive technical identifier")
    if not isinstance(action, str) or _AUDIT_ACTION.fullmatch(action) is None:
        raise ValueError("audit action must be a stable uppercase code")
    if not isinstance(resource_type, str) or _AUDIT_RESOURCE_TYPE.fullmatch(resource_type) is None:
        raise ValueError("audit resource type must be a stable lowercase code")
    if not isinstance(resource_id, str) or _AUDIT_IDENTIFIER.fullmatch(resource_id) is None:
        raise ValueError("audit resource identifier must be a technical identifier")
    if resource_version is not None and (
        not isinstance(resource_version, str) or _AUDIT_VERSION.fullmatch(resource_version) is None
    ):
        raise ValueError("audit resource version must be a safe technical version")
    refs = [] if evidence_refs is None else evidence_refs
    if (
        not isinstance(refs, list)
        or len(refs) > 64
        or any(
            not isinstance(reference, str) or _AUDIT_IDENTIFIER.fullmatch(reference) is None
            for reference in refs
        )
    ):
        raise ValueError("audit evidence references must be bounded technical identifiers")
    if check_result not in _AUDIT_CHECK_RESULTS:
        raise ValueError("audit check result is invalid")
    active_role = await session.scalar(text("SELECT current_setting('role', true)"))
    integration_id: UUID | None = None
    if active_role in {"creditshield_api", "creditshield_worker"}:
        integration_id = await session.scalar(text("SELECT creditshield.current_integration_id()"))
    event = AuditEvent(
        organization_id=organization_id,
        integration_id=integration_id,
        subject_id=subject_id,
        actor_type=actor_type,
        actor_id=actor_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        resource_version=resource_version,
        evidence_refs=refs,
        check_result=check_result,
        metadata_safe=safe_metadata,
    )
    session.add(event)
    await session.flush()
    return event.id
