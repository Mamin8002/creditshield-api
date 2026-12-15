import json
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from creditshield.adapters.persistence.feature_evidence import (
    EVIDENCE_SCHEMA,
    REASON_EVIDENCE_SCHEMA,
    build_feature_evidence_records,
)
from creditshield.adapters.persistence.models import EvidenceRecord
from creditshield.api.schemas import TrustedDecisionMetadata
from creditshield.domain.canonical_json import (
    CanonicalJSONError,
    canonical_sha256,
    parse_decimal_lexeme,
)


def _reference(**overrides: object) -> dict[str, object]:
    value: dict[str, object] = {
        "field": "DebtRatio",
        "source_ref": "bank-record-17",
        "observed_at": datetime(2026, 12, 1, 10, 30, tzinfo=UTC),
        "resource_version": "ledger-v3",
        "permission_id": "feature:read",
        "catalog_version": None,
        "title": None,
        "explanation": None,
        "unit": None,
    }
    value.update(overrides)
    return value


def _build(
    references: list[dict[str, object]],
    *,
    features: dict[str, Any] | None = None,
    revision_id: UUID | None = None,
) -> list[EvidenceRecord]:
    return build_feature_evidence_records(
        organization_id=uuid4(),
        subject_id=uuid4(),
        revision_id=revision_id or uuid4(),
        feature_snapshot=features or {"DebtRatio": parse_decimal_lexeme("0.42")},
        trusted_metadata={
            "source_system": "synthetic-bank",
            "feature_evidence": references,
        },
    )


def _reason_reference(**overrides: object) -> dict[str, object]:
    value: dict[str, object] = {
        "code": "DEBT_RATIO_HIGH",
        "catalog_version": "catalog-v7",
        "source_record_ref": "bank-reason-17",
        "title": "Высокая долговая нагрузка",
        "explanation": "Банк указал высокий уровень долговой нагрузки.",
        "observed_at": datetime(2026, 12, 1, 10, 30, tzinfo=UTC),
        "resource_version": "reason-ledger-v7",
        "permission_id": "reason:read",
    }
    value.update(overrides)
    return value


def _build_reasons(references: list[dict[str, object]]) -> list[EvidenceRecord]:
    return build_feature_evidence_records(
        organization_id=uuid4(),
        subject_id=uuid4(),
        revision_id=uuid4(),
        feature_snapshot={"DebtRatio": parse_decimal_lexeme("0.42")},
        trusted_metadata={"source_system": "synthetic-bank", "official_reason_refs": references},
    )


def test_hash_is_deterministic_and_binds_value_revision_and_source_metadata() -> None:
    revision_id = uuid4()
    features = {"DebtRatio": parse_decimal_lexeme("0.42")}
    reference = _reference()
    first = _build([reference], features=features, revision_id=revision_id)[0]
    second = _build([reference], features=features, revision_id=revision_id)[0]
    assert first.evidence_hash == second.evidence_hash
    assert first.evidence_type == "BANK_FEATURE_FIELD"
    assert first.field_names == ["DebtRatio"]
    assert first.revision_id == revision_id

    changed_value = _build(
        [reference], features={"DebtRatio": parse_decimal_lexeme("0.43")}, revision_id=revision_id
    )[0]
    changed_revision = _build([reference], features=features, revision_id=uuid4())[0]
    changed_source = _build(
        [_reference(source_ref="bank-record-18")], features=features, revision_id=revision_id
    )[0]
    assert (
        len(
            {
                first.evidence_hash,
                changed_value.evidence_hash,
                changed_revision.evidence_hash,
                changed_source.evidence_hash,
            }
        )
        == 4
    )
    with pytest.raises(CanonicalJSONError, match="binary floating-point"):
        canonical_sha256(0.42)


def test_empty_evidence_creates_no_records() -> None:
    assert _build([]) == []


def test_persistence_boundary_rejects_duplicate_fields() -> None:
    with pytest.raises(ValueError, match="duplicate"):
        _build([_reference(), _reference(source_ref="second-record")])


def test_persistence_boundary_rejects_more_than_ten_references() -> None:
    references = [
        _reference(field=field, source_ref=f"source-{index}")
        for index, field in enumerate(
            [
                "DebtRatio",
                "age",
                "MonthlyIncome",
                "NumberOfDependents",
                "NumberOfTime30-59DaysPastDueNotWorse",
                "NumberOfTime60-89DaysPastDueNotWorse",
                "NumberOfTimes90DaysLate",
                "NumberOfOpenCreditLinesAndLoans",
                "NumberRealEstateLoansOrLines",
                "RevolvingUtilizationOfUnsecuredLines",
                "DebtRatio",
            ]
        )
    ]
    with pytest.raises(ValueError, match="at most ten"):
        _build(references)


@pytest.mark.parametrize(
    "reference",
    [
        _reference(field="UnknownFeature"),
        _reference(source_ref="x" * 201),
        _reference(resource_version="x" * 101),
        _reference(permission_id="x" * 81),
        _reference(observed_at=datetime(2026, 12, 1)),
        _reference(field="MonthlyIncome"),
    ],
)
def test_invalid_or_unbound_references_are_rejected(reference: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        _build([reference])


def test_binary_float_value_is_rejected_by_canonical_hashing() -> None:
    with pytest.raises(ValueError, match="binary floating-point"):
        _build([_reference()], features={"DebtRatio": 0.42})


def test_pydantic_contract_rejects_duplicate_and_unknown_fields() -> None:
    common = {
        "decision_outcome": "DECLINED",
        "source_system": "synthetic-bank",
    }
    reference = {
        "field": "DebtRatio",
        "source_ref": "record-1",
        "observed_at": "2026-12-01T10:30:00Z",
        "resource_version": "v1",
        "permission_id": "feature:read",
    }
    with pytest.raises(ValidationError, match="duplicate"):
        TrustedDecisionMetadata.model_validate_json(
            json.dumps({**common, "feature_evidence": [reference, reference]})
        )
    with pytest.raises(ValidationError):
        TrustedDecisionMetadata.model_validate_json(
            json.dumps({**common, "feature_evidence": [{**reference, "field": "NotAFeature"}]})
        )
    with pytest.raises(ValidationError):
        TrustedDecisionMetadata.model_validate_json(
            json.dumps({**common, "feature_evidence": [reference] * 11})
        )
    with pytest.raises(ValidationError):
        TrustedDecisionMetadata.model_validate_json(
            json.dumps(
                {
                    **common,
                    "feature_evidence": [{**reference, "observed_at": "2026-12-01T10:30:00"}],
                }
            )
        )


def test_pydantic_contract_accepts_offset_timestamp_and_preserves_timezone() -> None:
    metadata = TrustedDecisionMetadata.model_validate_json(
        json.dumps(
            {
                "decision_outcome": "DECLINED",
                "source_system": "synthetic-bank",
                "feature_evidence": [
                    {
                        "field": "DebtRatio",
                        "source_ref": "record-1",
                        "observed_at": "2026-12-01T10:30:00+03:00",
                        "resource_version": "v1",
                        "permission_id": "feature:read",
                    }
                ],
            }
        )
    )

    observed_at = metadata.feature_evidence[0].observed_at
    assert observed_at == datetime.fromisoformat("2026-12-01T10:30:00+03:00")
    assert observed_at.utcoffset() == timedelta(hours=3)
    assert observed_at.isoformat() == "2026-12-01T10:30:00+03:00"


def test_hash_envelope_uses_versioned_schema() -> None:
    assert EVIDENCE_SCHEMA == "creditshield.bank-feature-evidence.v1"
    assert REASON_EVIDENCE_SCHEMA == "creditshield.bank-official-reason-evidence.v1"


def test_displayable_feature_metadata_is_bound_into_immutable_evidence_hash() -> None:
    reference = _reference(
        catalog_version="catalog-v7",
        title="Долговая нагрузка",
        explanation="Значение показателя в банковской анкете.",
        unit="percent",
    )
    record = _build([reference])[0]
    changed = _build([_reference(**{**reference, "title": "Другое название"})])[0]
    assert record.evidence_hash != changed.evidence_hash


def test_official_reason_evidence_hash_binds_revision_source_and_all_disclosure_metadata() -> None:
    revision_id = uuid4()
    reference = _reason_reference()
    first = build_feature_evidence_records(
        organization_id=uuid4(),
        subject_id=uuid4(),
        revision_id=revision_id,
        feature_snapshot={},
        trusted_metadata={"source_system": "synthetic-bank", "official_reason_refs": [reference]},
    )[0]
    second = build_feature_evidence_records(
        organization_id=uuid4(),
        subject_id=uuid4(),
        revision_id=revision_id,
        feature_snapshot={},
        trusted_metadata={"source_system": "synthetic-bank", "official_reason_refs": [reference]},
    )[0]
    other_revision = build_feature_evidence_records(
        organization_id=uuid4(),
        subject_id=uuid4(),
        revision_id=uuid4(),
        feature_snapshot={},
        trusted_metadata={"source_system": "synthetic-bank", "official_reason_refs": [reference]},
    )[0]
    assert first.evidence_type == "BANK_OFFICIAL_REASON"
    assert first.field_names == ["official_reason_code"]
    assert first.source_ref == "bank-reason-17"
    assert first.revision_id == revision_id
    assert first.evidence_hash == second.evidence_hash
    assert first.evidence_hash != other_revision.evidence_hash
    for changed in (
        {**reference, "code": "OTHER_CODE"},
        {**reference, "catalog_version": "catalog-v8"},
        {**reference, "title": "Другое название"},
        {**reference, "explanation": "Другое объяснение."},
        {**reference, "source_record_ref": "bank-reason-18"},
        {**reference, "observed_at": datetime(2026, 12, 2, tzinfo=UTC)},
        {**reference, "resource_version": "reason-ledger-v8"},
        {**reference, "permission_id": "reason:read:v2"},
    ):
        changed_record = _build_reasons([changed])[0]
        assert changed_record.evidence_hash != first.evidence_hash


def test_legacy_official_reason_reference_remains_internal_without_fabricated_evidence() -> None:
    legacy = {
        "code": "LEGACY_REASON",
        "catalog_version": "catalog-v7",
        "source_record_ref": "legacy-bank-reason-1",
        "title": None,
        "explanation": None,
        "observed_at": None,
        "resource_version": None,
        "permission_id": None,
    }
    assert _build_reasons([legacy]) == []


@pytest.mark.parametrize(
    "reference",
    [
        _reason_reference(title="  "),
        _reason_reference(explanation=""),
        _reason_reference(title=None),
        _reason_reference(observed_at=None),
        _reason_reference(resource_version="x" * 101),
        _reason_reference(permission_id="x" * 81),
    ],
)
def test_partial_or_unsafe_official_reason_metadata_is_rejected(
    reference: dict[str, object],
) -> None:
    with pytest.raises(ValueError):
        _build_reasons([reference])


def test_duplicate_reason_codes_or_source_refs_are_rejected() -> None:
    with pytest.raises(ValueError, match="duplicate"):
        _build_reasons([_reason_reference(), _reason_reference(source_record_ref="other-ref")])
    with pytest.raises(ValueError, match="duplicate"):
        _build_reasons([_reason_reference(), _reason_reference(code="OTHER_CODE")])


def test_displayable_features_and_reasons_must_share_one_catalog_version() -> None:
    feature = _reference(
        catalog_version="catalog-v7",
        title="Долговая нагрузка",
        explanation="Описание факта.",
    )
    reason = _reason_reference(catalog_version="catalog-v8")
    with pytest.raises(ValueError, match="one catalog_version"):
        build_feature_evidence_records(
            organization_id=uuid4(),
            subject_id=uuid4(),
            revision_id=uuid4(),
            feature_snapshot={"DebtRatio": parse_decimal_lexeme("0.42")},
            trusted_metadata={
                "source_system": "synthetic-bank",
                "feature_evidence": [feature],
                "official_reason_refs": [reason],
            },
        )


def test_feature_unit_whitelist_and_disclosure_metadata_completeness_are_enforced() -> None:
    with pytest.raises(ValueError, match="whitelist"):
        _build(
            [
                _reference(
                    catalog_version="catalog-v7",
                    title="Долговая нагрузка",
                    explanation="Описание факта.",
                    unit="currency",
                )
            ]
        )
    with pytest.raises(ValueError, match="requires complete disclosure metadata"):
        _build([_reference(unit="percent")])
    with pytest.raises(ValueError, match="feature title"):
        _build(
            [
                _reference(
                    catalog_version="catalog-v7",
                    title="   ",
                    explanation="Описание факта.",
                )
            ]
        )
    with pytest.raises(ValueError, match="ratio feature fields"):
        _build(
            [
                _reference(
                    field="MonthlyIncome",
                    catalog_version="catalog-v7",
                    title="Доход",
                    explanation="Подтверждённое значение дохода.",
                    unit="percent",
                )
            ],
            features={"MonthlyIncome": parse_decimal_lexeme("50000")},
        )


def test_trusted_metadata_accepts_legacy_reason_but_rejects_partial_or_duplicate_disclosure() -> (
    None
):
    base = {
        "decision_outcome": "DECLINED",
        "source_system": "synthetic-bank",
    }
    legacy = {
        "code": "LEGACY_REASON",
        "catalog_version": "catalog-v7",
        "source_record_ref": "legacy-ref-1",
    }
    parsed = TrustedDecisionMetadata.model_validate({**base, "official_reason_refs": [legacy]})
    assert parsed.official_reason_refs[0].title is None

    complete = {
        **legacy,
        "title": "Подтверждённая причина",
        "explanation": "Банк указал это основание отказа.",
        "observed_at": "2026-12-01T10:30:00Z",
        "resource_version": "reason-ledger-v1",
        "permission_id": "reason:read",
    }
    TrustedDecisionMetadata.model_validate({**base, "official_reason_refs": [complete]})
    for partial in (
        {**complete, "title": "   "},
        {**complete, "explanation": ""},
        {**complete, "observed_at": "2026-12-01T10:30:00"},
        {**complete, "resource_version": "x" * 101},
        {**complete, "permission_id": "x" * 81},
        {**complete, "permission_id": None},
    ):
        with pytest.raises(ValidationError):
            TrustedDecisionMetadata.model_validate({**base, "official_reason_refs": [partial]})
    with pytest.raises(ValidationError, match="duplicate"):
        TrustedDecisionMetadata.model_validate(
            {**base, "official_reason_refs": [legacy, {**legacy, "source_record_ref": "other"}]}
        )


def test_trusted_metadata_requires_one_catalog_for_all_displayable_evidence() -> None:
    feature = {
        **_reference(),
        "catalog_version": "catalog-v7",
        "title": "Долговая нагрузка",
        "explanation": "Описание банковского факта.",
    }
    reason = {
        **_reason_reference(),
        "catalog_version": "catalog-v8",
    }
    with pytest.raises(ValidationError, match="one catalog_version"):
        TrustedDecisionMetadata.model_validate(
            {
                "decision_outcome": "DECLINED",
                "source_system": "synthetic-bank",
                "feature_evidence": [feature],
                "official_reason_refs": [reason],
            }
        )
