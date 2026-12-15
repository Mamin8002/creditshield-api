"""Persistence validation and hashing for bank-supplied feature/reason provenance."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from creditshield.adapters.persistence.models import EvidenceRecord
from creditshield.domain.canonical_json import canonical_sha256
from creditshield.domain.features import FEATURE_KEYS

FEATURE_EVIDENCE_SCHEMA = "creditshield.bank-feature-evidence.v1"
REASON_EVIDENCE_SCHEMA = "creditshield.bank-official-reason-evidence.v1"
EVIDENCE_SCHEMA = FEATURE_EVIDENCE_SCHEMA
_FEATURE_REFERENCE_FIELDS = frozenset(
    {
        "field",
        "source_ref",
        "observed_at",
        "resource_version",
        "permission_id",
        "catalog_version",
        "title",
        "explanation",
        "unit",
    }
)
_REASON_REFERENCE_FIELDS = frozenset(
    {
        "code",
        "catalog_version",
        "source_record_ref",
        "title",
        "explanation",
        "observed_at",
        "resource_version",
        "permission_id",
    }
)
_DISCLOSURE_UNITS = frozenset({"percent"})


def _aware_datetime(value: Any, *, name: str) -> datetime:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"{name} must be a timezone-aware timestamp") from exc
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be a timezone-aware timestamp")
    return value.astimezone(UTC)


def _bounded_text(value: Any, *, name: str, maximum: int) -> str:
    if type(value) is not str or not 1 <= len(value) <= maximum or not value.strip():
        raise ValueError(f"{name} must be non-empty and limited to {maximum} characters")
    return value


def _display_catalog_versions(
    feature_references: list[dict[str, Any]], reason_references: list[dict[str, Any]]
) -> set[str]:
    versions: set[str] = set()
    for reference in feature_references:
        catalog_version, title, explanation = (
            reference.get("catalog_version"),
            reference.get("title"),
            reference.get("explanation"),
        )
        supplied = (catalog_version, title, explanation)
        if any(value is not None for value in supplied):
            if any(value is None for value in supplied):
                raise ValueError(
                    "feature disclosure metadata requires catalog_version, title and explanation"
                )
            versions.add(_bounded_text(catalog_version, name="catalog_version", maximum=64))
            _bounded_text(title, name="feature title", maximum=240)
            _bounded_text(explanation, name="feature explanation", maximum=2000)
        unit = reference.get("unit")
        if unit is not None and (type(unit) is not str or unit not in _DISCLOSURE_UNITS):
            raise ValueError("feature unit is not in the supported disclosure whitelist")
        if unit is not None and catalog_version is None:
            raise ValueError("feature unit requires complete disclosure metadata")

    for reference in reason_references:
        disclosure_values = (
            reference.get("title"),
            reference.get("explanation"),
            reference.get("observed_at"),
            reference.get("resource_version"),
            reference.get("permission_id"),
        )
        if any(value is not None for value in disclosure_values):
            if any(value is None for value in disclosure_values):
                raise ValueError("official reason disclosure metadata must be complete")
            versions.add(
                _bounded_text(reference.get("catalog_version"), name="catalog_version", maximum=64)
            )
            _bounded_text(reference["title"], name="official reason title", maximum=240)
            _bounded_text(
                reference["explanation"], name="official reason explanation", maximum=2000
            )
            _bounded_text(reference["resource_version"], name="resource_version", maximum=100)
            _bounded_text(reference["permission_id"], name="permission_id", maximum=80)
            _aware_datetime(reference["observed_at"], name="official reason observed_at")
    if len(versions) > 1:
        raise ValueError("displayable features and official reasons must use one catalog_version")
    return versions


def build_feature_evidence_records(
    *,
    organization_id: UUID,
    subject_id: UUID,
    revision_id: UUID,
    feature_snapshot: dict[str, Any],
    trusted_metadata: dict[str, Any],
) -> list[EvidenceRecord]:
    """Revalidate bank provenance and build immutable rows bound to one revision."""

    feature_references = trusted_metadata.get("feature_evidence", [])
    reason_references = trusted_metadata.get("official_reason_refs", [])
    source_system = trusted_metadata.get("source_system")
    if type(feature_references) is not list or len(feature_references) > 10:
        raise ValueError("feature_evidence must be a list containing at most ten references")
    if type(reason_references) is not list or len(reason_references) > 64:
        raise ValueError("official_reason_refs must be a list containing at most 64 references")
    if not feature_references and not reason_references:
        return []
    if type(source_system) is not str or not 1 <= len(source_system) <= 96:
        raise ValueError("bank evidence requires a valid trusted source_system")
    feature_required_fields = _FEATURE_REFERENCE_FIELDS - {
        "catalog_version",
        "title",
        "explanation",
        "unit",
    }
    for reference in feature_references:
        if (
            type(reference) is not dict
            or not _FEATURE_REFERENCE_FIELDS.issuperset(reference)
            or not feature_required_fields.issubset(reference)
        ):
            raise ValueError("feature evidence reference has an invalid shape")
    for reference in reason_references:
        if (
            type(reference) is not dict
            or not _REASON_REFERENCE_FIELDS.issuperset(reference)
            or not {"code", "catalog_version", "source_record_ref"}.issubset(reference)
        ):
            raise ValueError("official reason reference has an invalid shape")
    _display_catalog_versions(feature_references, reason_references)

    records: list[EvidenceRecord] = []
    seen_fields: set[str] = set()
    for reference in feature_references:
        field = reference["field"]
        if type(field) is not str or field not in FEATURE_KEYS:
            raise ValueError("feature evidence references an unknown feature field")
        if field in seen_fields:
            raise ValueError("feature evidence contains duplicate feature fields")
        seen_fields.add(field)
        if field not in feature_snapshot:
            raise ValueError("feature evidence references a missing feature value")
        if reference.get("unit") is not None and field not in {
            "DebtRatio",
            "RevolvingUtilizationOfUnsecuredLines",
        }:
            raise ValueError("percent is only supported for ratio feature fields")
        source_ref = _bounded_text(reference["source_ref"], name="source_ref", maximum=200)
        resource_version = _bounded_text(
            reference["resource_version"], name="resource_version", maximum=100
        )
        permission_id = _bounded_text(reference["permission_id"], name="permission_id", maximum=80)
        observed_utc = _aware_datetime(reference["observed_at"], name="feature observed_at")
        value_hash = canonical_sha256(feature_snapshot[field])
        hash_payload: dict[str, Any] = {
            "schema": FEATURE_EVIDENCE_SCHEMA,
            "revision_id": str(revision_id),
            "source_system": source_system,
            "field": field,
            "value_hash": value_hash,
            "source_ref": source_ref,
            "observed_at": observed_utc.isoformat(),
            "resource_version": resource_version,
            "permission_id": permission_id,
        }
        if reference.get("catalog_version") is not None:
            hash_payload.update(
                {
                    "catalog_version": reference["catalog_version"],
                    "title": reference["title"],
                    "explanation": reference["explanation"],
                    "unit": reference.get("unit"),
                }
            )
        records.append(
            EvidenceRecord(
                organization_id=organization_id,
                subject_id=subject_id,
                revision_id=revision_id,
                evidence_type="BANK_FEATURE_FIELD",
                source_ref=source_ref,
                field_names=[field],
                observed_at=observed_utc,
                resource_version=resource_version,
                permission_code=permission_id,
                evidence_hash=canonical_sha256(hash_payload),
            )
        )

    seen_reason_codes: set[str] = set()
    seen_reason_refs: set[str] = set()
    for reference in reason_references:
        code = _bounded_text(reference["code"], name="official reason code", maximum=96)
        catalog_version = _bounded_text(
            reference["catalog_version"], name="catalog_version", maximum=64
        )
        source_ref = _bounded_text(
            reference["source_record_ref"], name="source_record_ref", maximum=160
        )
        if code in seen_reason_codes or source_ref in seen_reason_refs:
            raise ValueError("official reason references must not contain duplicate codes or refs")
        seen_reason_codes.add(code)
        seen_reason_refs.add(source_ref)

        # Legacy reason references remain accepted and internal. They lack the
        # source permission/time required for an EvidenceRecord-backed assertion.
        if reference.get("title") is None:
            continue
        observed_utc = _aware_datetime(reference["observed_at"], name="official reason observed_at")
        resource_version = _bounded_text(
            reference["resource_version"], name="resource_version", maximum=100
        )
        permission_id = _bounded_text(reference["permission_id"], name="permission_id", maximum=80)
        title = _bounded_text(reference["title"], name="official reason title", maximum=240)
        explanation = _bounded_text(
            reference["explanation"], name="official reason explanation", maximum=2000
        )
        records.append(
            EvidenceRecord(
                organization_id=organization_id,
                subject_id=subject_id,
                revision_id=revision_id,
                evidence_type="BANK_OFFICIAL_REASON",
                source_ref=source_ref,
                field_names=["official_reason_code"],
                observed_at=observed_utc,
                resource_version=resource_version,
                permission_code=permission_id,
                evidence_hash=canonical_sha256(
                    {
                        "schema": REASON_EVIDENCE_SCHEMA,
                        "revision_id": str(revision_id),
                        "source_system": source_system,
                        "code": code,
                        "catalog_version": catalog_version,
                        "title": title,
                        "explanation": explanation,
                        "source_ref": source_ref,
                        "observed_at": observed_utc.isoformat(),
                        "resource_version": resource_version,
                        "permission_id": permission_id,
                    }
                ),
            )
        )
    return records
