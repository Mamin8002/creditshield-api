from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from uuid import UUID, uuid4

from creditshield.application.decisions import register_context, register_decision, revise_decision
from creditshield.application.ports import (
    ContextReservation,
    DecisionContextRecord,
    DecisionWriteResult,
)


class GatewayStub:
    def __init__(self, *, replayed: bool = False) -> None:
        self.context_id = uuid4()
        self.created_at = datetime.now(UTC)
        self.replayed = replayed
        self.calls: list[str] = []
        self.context_version = 2

    async def reserve(self, **kwargs) -> ContextReservation:
        self.calls.append("reserve")
        if not self.replayed:
            self.context_id = kwargs["resource_id"]
        assert kwargs["payload"]["target_operation"] == "REGISTER_DECISION"
        return ContextReservation(self.context_id, self.replayed)

    async def get(self, context_id: UUID) -> DecisionContextRecord:
        self.calls.append("read")
        assert context_id == self.context_id
        return DecisionContextRecord(
            context_id=self.context_id,
            context_version=self.context_version,
            data_hash="a" * 64,
            operation="REGISTER_DECISION",
            created_at=self.created_at,
        )

    async def next_version(self, operation: str) -> int:
        self.calls.append("version")
        assert operation == "REGISTER_DECISION"
        return self.context_version

    async def create(self, **kwargs) -> UUID:
        self.calls.append("create")
        assert kwargs["context_id"] == self.context_id
        assert kwargs["context_version"] == self.context_version
        return self.context_id


def _payload() -> dict[str, object]:
    return {
        "target_operation": "REGISTER_DECISION",
        "product_code": "TEST",
        "profile_version": "profile-1",
        "trusted_metadata": {},
        "data_hash": "a" * 64,
    }


def test_context_registration_reserves_and_creates_in_one_application_workflow() -> None:
    gateway = GatewayStub()
    result = asyncio.run(
        register_context(
            gateway,
            idempotency_key="retry-key",
            payload=_payload(),
            subject_binding_ref_hash=b"b" * 32,
            related_decision_id=None,
        )
    )

    assert gateway.calls == ["reserve", "version", "create", "read"]
    assert result.context_id == gateway.context_id
    assert result.context_version == 2
    assert result.replayed is False


def test_context_exact_replay_reads_original_without_version_or_creation() -> None:
    gateway = GatewayStub(replayed=True)
    result = asyncio.run(
        register_context(
            gateway,
            idempotency_key="retry-key",
            payload=_payload(),
            subject_binding_ref_hash=b"b" * 32,
            related_decision_id=None,
        )
    )

    assert gateway.calls == ["reserve", "read"]
    assert result.context_id == gateway.context_id
    assert result.context_version == 2
    assert result.replayed is True


class DecisionWriteGatewayStub:
    def __init__(self) -> None:
        self.payload: dict[str, object] = {}

    async def create_decision(self, **kwargs):
        self.payload = kwargs
        return DecisionWriteResult(uuid4(), uuid4(), 1, str(kwargs["data_hash"]))

    async def create_revision(self, **kwargs):
        self.payload = kwargs
        return DecisionWriteResult(uuid4(), uuid4(), 2, str(kwargs["data_hash"]))


def test_decision_hash_is_computed_inside_application_layer() -> None:
    from creditshield.domain.canonical_json import decision_data_hash

    gateway = DecisionWriteGatewayStub()
    features = {"age": 31, "MonthlyIncome": 12345}
    result = asyncio.run(
        register_decision(
            gateway,
            service_token="service-token",
            context_id=uuid4(),
            idempotency_key="decision-1",
            feature_snapshot=features,
        )
    )
    expected = decision_data_hash(
        schema_version="creditshield.decision-features.v1",
        operation="REGISTER_DECISION",
        body=features,
    )
    assert gateway.payload["data_hash"] == expected
    assert result.data_hash == expected


def test_revision_hash_binds_revision_preconditions_and_feature_snapshot() -> None:
    from creditshield.domain.canonical_json import decision_data_hash

    gateway = DecisionWriteGatewayStub()
    previous_revision_id = uuid4()
    payload = {
        "previous_revision_id": str(previous_revision_id),
        "expected_version": 3,
        "reason_code": "CORRECTED_DATA",
        "features": {"age": 31, "MonthlyIncome": 12345},
    }
    result = asyncio.run(
        revise_decision(
            gateway,
            service_token="service-token",
            context_id=uuid4(),
            decision_id=uuid4(),
            idempotency_key="revision-1",
            payload=payload,
            feature_snapshot=payload["features"],
            expected_version=3,
            previous_revision_id=previous_revision_id,
            reason_code="CORRECTED_DATA",
        )
    )
    expected = decision_data_hash(
        schema_version="creditshield.decision-revision.v1",
        operation="REVISE_DECISION",
        body=payload,
    )
    assert gateway.payload["data_hash"] == expected
    assert result.data_hash == expected
