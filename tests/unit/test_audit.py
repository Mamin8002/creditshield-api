"""Audit metadata must stay inside the reviewed, non-sensitive vocabulary."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from creditshield.adapters.persistence.audit import (
    _AUDIT_ACTION,
    _AUDIT_CHECK_RESULTS,
    _AUDIT_IDENTIFIER,
    _AUDIT_RESOURCE_TYPE,
    _validate_safe_metadata,
    append_audit_event,
)


def test_safe_audit_metadata_accepts_known_typed_values() -> None:
    _validate_safe_metadata(
        {
            "operation": "REGISTER_DECISION",
            "data_hash": "a" * 64,
            "context_id": "123e4567-e89b-42d3-a456-426614174000",
            "environment": "test",
            "permissions": ["decisions:write", "explanations:read"],
            "old_key_remains_active": True,
            "category": "decision_revisions",
            "reason_code": "BANK_SOURCE_CORRECTION",
        }
    )


@pytest.mark.parametrize(
    "metadata",
    [
        {"email": "person@example.test"},
        {"borrower_name": "Personal Data"},
        {"reason_code": "PERSON@example.test"},
        {"reason_code": "+43123456789"},
        {"data_hash": "A" * 64},
        {"permissions": ["decision:write", "BearerSecret"]},
        {"old_key_remains_active": "true"},
        {"environment": "staging"},
        {"category": "../../secrets"},
        {"arbitrary_nested": {"token": "never-store"}},
        [],
    ],
)
def test_audit_metadata_rejects_unreviewed_or_sensitive_values(metadata: object) -> None:
    with pytest.raises(ValueError):
        _validate_safe_metadata(metadata)


def test_audit_metadata_rejects_wrongly_typed_empty_container() -> None:
    with pytest.raises(ValueError, match="bounded object"):
        _validate_safe_metadata([])


def test_audit_environment_rejects_unhashable_values_cleanly() -> None:
    with pytest.raises(ValueError, match="environment metadata"):
        _validate_safe_metadata({"environment": []})


@pytest.mark.parametrize(
    "value",
    [
        "person@example.test",
        "+43123456789",
        "1234567890",
        "Bearer secret-value",
        "cs_test_0123456789ab_secret-token",
        "Name Surname",
    ],
)
def test_audit_actor_and_resource_identifiers_reject_personal_or_secret_values(value: str) -> None:
    assert _AUDIT_IDENTIFIER.fullmatch(value) is None


def test_audit_codes_accept_only_stable_machine_identifiers() -> None:
    assert _AUDIT_ACTION.fullmatch("SERVICE_KEY_ROTATED")
    assert _AUDIT_RESOURCE_TYPE.fullmatch("service_api_key")
    assert _AUDIT_ACTION.fullmatch("User requested deletion") is None
    assert _AUDIT_RESOURCE_TYPE.fullmatch("Decision Record") is None


@pytest.mark.parametrize("value", ["ALLOWED", "DENIED", "FAILED"])
def test_audit_result_values_match_the_database_constraint(value: str) -> None:
    assert value in _AUDIT_CHECK_RESULTS


@pytest.mark.parametrize("value", ["BLOCKED", "CONFLICT", "PASS", "failed"])
def test_audit_result_values_reject_unpersistable_states(value: str) -> None:
    assert value not in _AUDIT_CHECK_RESULTS


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("resource_version", "person@example.test"),
        ("resource_version", "1234567890"),
        ("resource_version", "123-456-7890"),
        ("resource_version", "Bearer secret-value"),
        ("evidence_refs", ["person@example.test"]),
        ("evidence_refs", [{"source": "secret"}]),
        ("evidence_refs", ["1234567890"]),
    ],
)
def test_append_audit_event_rejects_untrusted_optional_fields(field: str, value: object) -> None:
    async def scenario() -> None:
        session = AsyncMock()
        session.add = Mock()
        kwargs: dict[str, object] = {
            "organization_id": uuid4(),
            "subject_id": None,
            "actor_type": "SERVICE",
            "actor_id": str(uuid4()),
            "action": "TEST_EVENT",
            "resource_type": "test_resource",
            "resource_id": str(uuid4()),
            "check_result": "ALLOWED",
            field: value,
        }
        with pytest.raises(ValueError):
            await append_audit_event(session, **kwargs)  # type: ignore[arg-type]
        session.add.assert_not_called()
        session.flush.assert_not_awaited()

    asyncio.run(scenario())
