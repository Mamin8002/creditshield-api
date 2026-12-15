"""Synthetic codec tests only; envelope content is not provenance or authorization."""

from __future__ import annotations

import json
from collections.abc import Callable
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, cast

import pytest

from creditshield.adapters.persistence.typed_projection_codec import (
    SCHEMA,
    TypedExplanationMaterial,
    deserialize_typed_material,
    serialize_typed_material,
)
from creditshield.domain.explanations import (
    CatalogEntry,
    DecisionSnapshot,
    EvidenceRecord,
    EvidenceStatus,
    ExplanationCatalog,
    ModelAvailability,
    ModelCompatibility,
    ModelCompatibilityState,
    ModelRiskFactor,
    OfficialBankReason,
    Recommendation,
    RiskDirection,
    VerifiedFact,
)

DECISION = "decision-1"
REVISION = "revision-2"
HASH = "a" * 64
NOW = datetime(2026, 12, 15, 10, 30, tzinfo=UTC)


def material() -> TypedExplanationMaterial:
    evidence = tuple(
        EvidenceRecord(
            f"ev-{i}",
            DECISION,
            f"source-{i}",
            (f"field-{i}",),
            NOW,
            "synthetic-test-rule",
            "v1",
            f"permission-{i}",
            EvidenceStatus.VERIFIED,
        )
        for i in range(1, 5)
    )
    facts = (
        VerifiedFact(
            "fact-1",
            "income",
            Decimal("12345678901234567890.123400"),
            "percent",
            "Income",
            "Synthetic income fact",
            ("ev-1",),
        ),
    )
    reasons = (
        OfficialBankReason("reason-1", "R1", "Reason", "Synthetic reason", "cat-v1", ("ev-2",)),
    )
    risks = (
        ModelRiskFactor(
            "risk-1",
            "risk-code",
            RiskDirection.INCREASES_RISK,
            "Risk",
            "Synthetic risk",
            "model-v1",
            "raw_score",
            Decimal("-0.000000000000000000123"),
            ("fact-1",),
            ("ev-3",),
            True,
        ),
    )
    recs = (
        Recommendation(
            "rec-1",
            "rec-code",
            "Recommendation",
            "Synthetic recommendation",
            "cat-v1",
            "risk-1",
            None,
            ("ev-4",),
        ),
    )
    snapshot = DecisionSnapshot(
        DECISION,
        REVISION,
        2,
        NOW,
        HASH,
        facts,
        reasons,
        risks,
        recs,
        ModelAvailability.AVAILABLE,
        "model-v1",
        "profile-v1",
        "policy-v1",
        "cat-v1",
    )
    catalog = ExplanationCatalog(
        "cat-v1",
        (
            CatalogEntry("fact:income", "Income", "Synthetic income fact"),
            CatalogEntry("reason:R1", "Reason", "Synthetic reason"),
            CatalogEntry("risk:risk-code", "Risk", "Synthetic risk"),
            CatalogEntry("recommendation:rec-code", "Recommendation", "Synthetic recommendation"),
        ),
    )
    registry = (
        ModelCompatibility(
            "model-v1", "profile-v1", "cat-v1", "registry-v1", ModelCompatibilityState.ACTIVE
        ),
    )
    return TypedExplanationMaterial(snapshot, evidence, catalog, registry)


def encode(value: TypedExplanationMaterial | None = None) -> dict[str, Any]:
    item = value or material()
    return cast(
        dict[str, Any],
        serialize_typed_material(
            item.snapshot, item.evidence, item.catalog, item.model_compatibility
        ),
    )


def decode(payload: object) -> TypedExplanationMaterial:
    return deserialize_typed_material(
        payload,
        expected_decision_id=DECISION,
        expected_revision_id=REVISION,
        expected_revision_version=2,
        expected_profile_version="profile-v1",
        expected_snapshot_hash=HASH,
    )


def test_roundtrip_every_assertion_enum_datetime_and_exact_decimal() -> None:
    original = material()
    restored = decode(encode(original))
    assert restored == original
    assert type(restored.snapshot.facts[0].value) is Decimal
    assert (
        restored.snapshot.facts[0].value.as_tuple()
        == Decimal("12345678901234567890.123400").as_tuple()
    )
    assert (
        restored.snapshot.risk_factors[0].contribution.as_tuple()
        == Decimal("-0.000000000000000000123").as_tuple()
    )
    assert restored.snapshot.model_availability is ModelAvailability.AVAILABLE
    assert restored.snapshot.risk_factors[0].direction is RiskDirection.INCREASES_RISK
    assert restored.evidence[0].status is EvidenceStatus.VERIFIED
    assert restored.model_compatibility[0].state is ModelCompatibilityState.ACTIVE
    assert restored.snapshot.decision_at == NOW


def test_missing_decision_time_roundtrips_without_synthesizing_a_timestamp() -> None:
    original = material()
    timeless = TypedExplanationMaterial(
        replace(original.snapshot, decision_at=None),
        original.evidence,
        original.catalog,
        original.model_compatibility,
    )

    restored = decode(
        serialize_typed_material(
            timeless.snapshot, timeless.evidence, timeless.catalog, timeless.model_compatibility
        )
    )

    assert restored.snapshot.decision_at is None


def test_empty_and_null_collections_and_values_roundtrip() -> None:
    base = material()
    snapshot = DecisionSnapshot(
        DECISION,
        REVISION,
        2,
        NOW,
        HASH,
        (VerifiedFact("f", "field", None, None, "Title", "Explanation", ("ev-1",)),),
        profile_version="profile-v1",
        policy_version="policy-v1",
        catalog_version="cat-v1",
    )
    empty = TypedExplanationMaterial(
        snapshot,
        base.evidence[:1],
        ExplanationCatalog("cat-v1", (CatalogEntry("fact:field", "Title", "Explanation"),)),
        (),
    )
    restored = decode(encode(empty))
    assert restored.snapshot.facts[0].value is None
    assert restored.snapshot.official_reasons == ()
    assert restored.snapshot.risk_factors == ()
    assert restored.snapshot.recommendations == ()
    assert restored.model_compatibility == ()
    no_assertions = DecisionSnapshot(
        DECISION,
        REVISION,
        2,
        NOW,
        HASH,
        (),
        profile_version="profile-v1",
        policy_version="policy-v1",
        catalog_version="cat-v1",
    )
    empty_catalog = TypedExplanationMaterial(
        no_assertions, (), ExplanationCatalog("cat-v1", ()), ()
    )
    assert decode(encode(empty_catalog)).catalog.entries == ()


def test_integer_stays_integer_and_timestamps_are_canonical_utc_json() -> None:
    base = material()
    offset_time = datetime(2026, 12, 15, 15, 30, tzinfo=timezone(timedelta(hours=5)))
    snapshot = DecisionSnapshot(
        DECISION,
        REVISION,
        2,
        offset_time,
        HASH,
        (VerifiedFact("integer-fact", "count", 17, None, "Count", "Integer", ("ev-1",)),),
        profile_version="profile-v1",
        policy_version="policy-v1",
        catalog_version="cat-v1",
    )
    catalog = ExplanationCatalog("cat-v1", (CatalogEntry("fact:count", "Count", "Integer"),))
    payload = cast(dict[str, Any], serialize_typed_material(snapshot, base.evidence[:1], catalog))
    assert payload["snapshot"]["decision_at"] == "2026-12-15T10:30:00.000000Z"
    json.dumps(payload, allow_nan=False)
    restored = deserialize_typed_material(
        payload,
        expected_decision_id=DECISION,
        expected_revision_id=REVISION,
        expected_revision_version=2,
        expected_profile_version="profile-v1",
        expected_snapshot_hash=HASH,
    )
    assert type(restored.snapshot.facts[0].value) is int
    assert restored.snapshot.facts[0].value == 17
    assert restored.snapshot.decision_at.tzinfo is UTC


@pytest.mark.parametrize(
    "mutation",
    [
        lambda p: p.pop("schema"),
        lambda p: p.update(extra=True),
        lambda p: p.update(schema="other"),
        lambda p: p.update(schema_version=2),
        lambda p: p["snapshot"].pop("facts"),
        lambda p: p["snapshot"].update(unknown=1),
    ],
)
def test_rejects_missing_extra_and_wrong_schema_fields(
    mutation: Callable[[dict[str, Any]], None],
) -> None:
    payload: dict[str, Any] = encode()
    mutation(payload)
    with pytest.raises(ValueError):
        decode(payload)


def test_rejects_duplicate_evidence_ids_and_reference_mismatch() -> None:
    payload: dict[str, Any] = encode()
    payload["evidence"].append(deepcopy(payload["evidence"][0]))
    with pytest.raises(ValueError, match="duplicate"):
        decode(payload)
    payload2: dict[str, Any] = encode()
    payload2["snapshot"]["facts"][0]["evidence_refs"] = ["missing"]
    with pytest.raises(ValueError, match="evidence reference"):
        decode(payload2)


def test_rejects_cross_tenant_evidence_even_when_envelope_identity_matches() -> None:
    payload: dict[str, Any] = encode()
    payload["evidence"][0]["decision_id"] = "another-tenant-decision"
    with pytest.raises(ValueError, match="decision/tenant identity"):
        decode(payload)


@pytest.mark.parametrize(
    "field,value",
    [
        ("decision_id", "other-tenant"),
        ("revision_id", "old-revision"),
        ("revision_version", 1),
        ("profile_version", "old-profile"),
        ("snapshot_hash", "b" * 64),
    ],
)
def test_rejects_identity_staleness_and_scope_mismatch(field: str, value: object) -> None:
    payload: dict[str, Any] = encode()
    payload["identity"][field] = value
    with pytest.raises(ValueError, match="identity"):
        decode(payload)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), 1.25])
def test_rejects_non_finite_and_all_json_floats(value: float) -> None:
    payload: dict[str, Any] = encode()
    payload["snapshot"]["facts"][0]["value"] = value
    with pytest.raises(ValueError, match="float"):
        decode(payload)


def test_rejects_malformed_decimal_and_naive_datetime() -> None:
    payload: dict[str, Any] = encode()
    payload["snapshot"]["facts"][0]["value"]["value"] = "1.2.3"
    with pytest.raises(ValueError, match="decimal"):
        decode(payload)
    payload2: dict[str, Any] = encode()
    payload2["snapshot"]["facts"][0]["value"]["value"] = "1e10001"
    with pytest.raises(ValueError, match="overflow"):
        decode(payload2)
    payload3: dict[str, Any] = encode()
    payload3["snapshot"]["decision_at"] = "2026-12-15T10:30:00"
    with pytest.raises(ValueError, match="naive"):
        decode(payload3)


def test_rejects_invalid_enum_and_catalog_or_registry_version_mismatch() -> None:
    payload: dict[str, Any] = encode()
    payload["snapshot"]["model_availability"] = "MAGIC"
    with pytest.raises(ValueError, match="enum"):
        decode(payload)
    payload_enum: dict[str, Any] = encode()
    payload_enum["snapshot"]["risk_factors"][0]["direction"] = "SIDEWAYS"
    with pytest.raises(ValueError, match="enum"):
        decode(payload_enum)
    payload2: dict[str, Any] = encode()
    payload2["catalog"]["version"] = "cat-v2"
    with pytest.raises(ValueError, match="catalog version"):
        decode(payload2)
    payload3: dict[str, Any] = encode()
    payload3["model_compatibility"][0]["profile_version"] = "profile-old"
    with pytest.raises(ValueError, match="profile/catalog"):
        decode(payload3)


def test_serializer_rejects_naive_datetime_and_unsupported_assertion() -> None:
    base = material()
    naive = deepcopy(base.snapshot)
    object.__setattr__(naive, "decision_at", datetime(2026, 12, 15, 10, 30))
    with pytest.raises(ValueError, match="naive"):
        serialize_typed_material(naive, base.evidence, base.catalog, base.model_compatibility)
    unsupported = deepcopy(base.snapshot)
    object.__setattr__(unsupported, "facts", (object(),))
    with pytest.raises(ValueError, match="declared typed assertions"):
        serialize_typed_material(unsupported, base.evidence, base.catalog, base.model_compatibility)
    assert SCHEMA


def test_envelope_is_not_authorization_or_provenance() -> None:
    import creditshield.adapters.persistence.typed_projection_codec as codec

    assert codec.__doc__ is not None
    assert "does not establish provenance or" in codec.__doc__
