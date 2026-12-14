import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from creditshield.adapters.persistence.authorization import subject_reference_hash
from creditshield.adapters.persistence.idempotency import (
    idempotency_key_hash,
    operation_fingerprint,
    request_fingerprint,
)
from creditshield.domain.canonical_json import parse_decimal_lexeme


def test_request_fingerprint_uses_exact_decimal_canonicalization() -> None:
    assert request_fingerprint({"ratio": parse_decimal_lexeme("0.940")}) == request_fingerprint(
        {"ratio": parse_decimal_lexeme("9.4e-1")}
    )


def test_operation_fingerprint_binds_context_subject_and_profile() -> None:
    common = {
        "operation_id": "createDecision",
        "target": None,
        "body": {"decision_outcome": "DECLINED"},
        "context_ref": ("context-1", 1),
        "subject": "subject-1",
        "profile_version": "profile-1",
        "expected_dialog_version": None,
        "semantic_params": None,
    }
    baseline = operation_fingerprint(**common)
    assert baseline != operation_fingerprint(**{**common, "context_ref": ("context-2", 1)})
    assert baseline != operation_fingerprint(**{**common, "subject": "subject-2"})
    assert baseline != operation_fingerprint(**{**common, "profile_version": "profile-2"})


def test_operation_fingerprint_binds_expected_dialog_version_and_semantic_params() -> None:
    common = {
        "operation_id": "askExplanationQuestion",
        "target": "explanation-1",
        "body": {"question": "why?", "dialog_id": "dialog-1"},
        "context_ref": ("context-1", 2),
        "subject": "subject-1",
        "profile_version": "profile-1",
        "expected_dialog_version": 3,
        "semantic_params": None,
    }
    baseline = operation_fingerprint(**common)
    assert baseline != operation_fingerprint(**{**common, "expected_dialog_version": 4})
    assert baseline != operation_fingerprint(
        **{**common, "semantic_params": {"mode": "FACTS_ONLY"}}
    )


def test_idempotency_key_is_hmac_hashed_and_validated() -> None:
    digest = idempotency_key_hash("client-key", "i" * 32)
    assert len(digest) == 32
    assert digest == idempotency_key_hash("client-key", "i" * 32)
    assert digest != idempotency_key_hash("client-key", "j" * 32)
    with pytest.raises(ValueError):
        idempotency_key_hash("", "i" * 32)
    with pytest.raises(ValueError):
        idempotency_key_hash("client-key", "short")


def test_subject_reference_is_pseudonymized_with_domain_separated_hmac() -> None:
    organization_id = uuid4()
    digest = subject_reference_hash("bank-client-42", "s" * 32, organization_id=organization_id)
    assert len(digest) == 32
    assert digest == subject_reference_hash(
        "bank-client-42", "s" * 32, organization_id=organization_id
    )
    assert digest != subject_reference_hash("bank-client-42", "s" * 32, organization_id=uuid4())
    assert digest != subject_reference_hash(
        "bank-client-43", "s" * 32, organization_id=organization_id
    )
    assert digest != subject_reference_hash(
        "bank-client-42", "t" * 32, organization_id=organization_id
    )
    with pytest.raises(ValueError):
        subject_reference_hash("", "s" * 32, organization_id=organization_id)
    with pytest.raises(ValueError):
        subject_reference_hash("bank-client-42", "short", organization_id=organization_id)


@pytest.mark.parametrize(
    ("expires_at", "now"),
    [
        (datetime(2030, 1, 1), None),
        (datetime.now(UTC) + timedelta(hours=1), datetime(2029, 1, 1)),
    ],
)
def test_idempotency_rejects_naive_timestamps(expires_at: datetime, now: datetime | None) -> None:
    # Timestamp validation is performed before any database access.
    from creditshield.adapters.persistence.idempotency import reserve_idempotency

    class NoDatabaseAccess:
        async def execute(self, *_args: object, **_kwargs: object) -> None:
            raise AssertionError("database must not be accessed for invalid timestamps")

    async def run() -> None:
        with pytest.raises(ValueError, match="timezone-aware"):
            await reserve_idempotency(
                NoDatabaseAccess(),  # type: ignore[arg-type]
                organization_id=uuid4(),
                integration_id=uuid4(),
                subject_id=None,
                operation_id="createDecision",
                target_key="target",
                idempotency_key="key",
                payload={},
                resource_type="decision",
                resource_id=uuid4(),
                response_status=201,
                expires_at=expires_at,
                pepper="p" * 32,
                now=now,
            )

    asyncio.run(run())
