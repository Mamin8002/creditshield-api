"""Typed, immutable evidence and assertion values used by CreditShield Core."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum


class EvidenceStatus(StrEnum):
    VERIFIED = "VERIFIED"
    INSUFFICIENT = "INSUFFICIENT"
    CONFLICT = "CONFLICT"
    STALE = "STALE"


class RiskDirection(StrEnum):
    INCREASES_RISK = "INCREASES_RISK"
    DECREASES_RISK = "DECREASES_RISK"
    NEUTRAL = "NEUTRAL"


class ModelAvailability(StrEnum):
    NOT_EXPECTED = "NOT_EXPECTED"
    AVAILABLE = "AVAILABLE"
    UNAVAILABLE = "UNAVAILABLE"
    REVOKED = "REVOKED"


class ModelCompatibilityState(StrEnum):
    ACTIVE = "ACTIVE"
    SHADOW = "SHADOW"
    REVOKED = "REVOKED"


@dataclass(frozen=True, slots=True)
class ModelCompatibility:
    """Trusted registry entry binding a model to one exact profile and catalog."""

    model_version: str
    profile_version: str
    catalog_version: str
    registry_version: str
    state: ModelCompatibilityState

    def __post_init__(self) -> None:
        for name in (
            "model_version",
            "profile_version",
            "catalog_version",
            "registry_version",
        ):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"model compatibility {name} must be non-empty")
        if not isinstance(self.state, ModelCompatibilityState):
            raise ValueError("model compatibility state must use a supported enum")


@dataclass(frozen=True, slots=True)
class CatalogEntry:
    entry_id: str
    title: str
    explanation: str

    def __post_init__(self) -> None:
        if any(
            not isinstance(value, str) or not value.strip()
            for value in (self.entry_id, self.title, self.explanation)
        ):
            raise ValueError("catalog entry ID and approved text must be non-empty")


@dataclass(frozen=True, slots=True)
class ExplanationCatalog:
    version: str
    entries: tuple[CatalogEntry, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.version, str) or not self.version.strip():
            raise ValueError("catalog version must be non-empty")
        if not isinstance(self.entries, tuple) or any(
            not isinstance(item, CatalogEntry) for item in self.entries
        ):
            raise ValueError("catalog entries must be an immutable tuple of typed entries")
        if len({item.entry_id for item in self.entries}) != len(self.entries):
            raise ValueError("catalog entry IDs must be unique")


@dataclass(frozen=True, slots=True)
class EvidenceRecord:
    """One source-backed evidence item; permissions are re-evaluated per projection."""

    evidence_id: str
    decision_id: str
    source_id: str
    field_refs: tuple[str, ...]
    observed_at: datetime
    rule_or_formula: str
    version: str
    permission_id: str
    status: EvidenceStatus = EvidenceStatus.VERIFIED

    def __post_init__(self) -> None:
        for name in (
            "evidence_id",
            "decision_id",
            "source_id",
            "rule_or_formula",
            "version",
            "permission_id",
        ):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be non-empty")
        if (
            not isinstance(self.field_refs, tuple)
            or not self.field_refs
            or any(not isinstance(item, str) or not item.strip() for item in self.field_refs)
        ):
            raise ValueError("evidence must reference at least one source field")
        if len(set(self.field_refs)) != len(self.field_refs):
            raise ValueError("evidence field references must be unique")
        if not isinstance(self.observed_at, datetime) or (
            self.observed_at.tzinfo is None or self.observed_at.utcoffset() is None
        ):
            raise ValueError("evidence observed_at must be timezone-aware")
        if not isinstance(self.status, EvidenceStatus):
            raise ValueError("evidence status must be a supported EvidenceStatus")


@dataclass(frozen=True, slots=True)
class VerifiedFact:
    assertion_id: str
    field: str
    value: str | int | Decimal | None
    unit: str | None
    title: str
    explanation: str
    evidence_refs: tuple[str, ...]

    def __post_init__(self) -> None:
        _validate_assertion(self.assertion_id, self.title, self.explanation, self.evidence_refs)
        if not isinstance(self.field, str) or not self.field.strip():
            raise ValueError("fact field must be non-empty")
        if isinstance(self.value, (bool, float)):
            raise ValueError("fact values must use strict strings, integers, Decimal or null")
        if self.value is not None and not isinstance(self.value, (str, int, Decimal)):
            raise ValueError("fact values must use strict strings, integers, Decimal or null")
        if isinstance(self.value, Decimal) and not self.value.is_finite():
            raise ValueError("fact Decimal value must be finite")
        if self.unit is not None and (not isinstance(self.unit, str) or not self.unit.strip()):
            raise ValueError("fact unit must be null or a non-empty string")
        if (
            self.unit == "percent"
            and self.value is not None
            and not isinstance(self.value, (int, Decimal))
        ):
            raise ValueError("percent facts require a numeric Decimal or integer value")


@dataclass(frozen=True, slots=True)
class OfficialBankReason:
    assertion_id: str
    code: str
    title: str
    explanation: str
    catalog_version: str
    evidence_refs: tuple[str, ...]

    def __post_init__(self) -> None:
        _validate_assertion(self.assertion_id, self.title, self.explanation, self.evidence_refs)
        if (
            not isinstance(self.code, str)
            or not self.code.strip()
            or not isinstance(self.catalog_version, str)
            or not self.catalog_version.strip()
        ):
            raise ValueError("official reason code and catalog version must be non-empty")


@dataclass(frozen=True, slots=True)
class ModelRiskFactor:
    assertion_id: str
    code: str
    direction: RiskDirection
    title: str
    explanation: str
    model_version: str
    output_scale: str
    contribution: Decimal
    fact_refs: tuple[str, ...]
    evidence_refs: tuple[str, ...]
    stability_verified: bool

    def __post_init__(self) -> None:
        _validate_assertion(self.assertion_id, self.title, self.explanation, self.evidence_refs)
        if (
            not isinstance(self.code, str)
            or not self.code.strip()
            or not isinstance(self.model_version, str)
            or not self.model_version.strip()
            or not isinstance(self.output_scale, str)
            or not self.output_scale.strip()
        ):
            raise ValueError("risk factor code, model version and output scale must be non-empty")
        if not self.output_scale.startswith("raw_"):
            raise ValueError("risk contributions must use an uncalibrated raw output scale")
        if not isinstance(self.contribution, Decimal) or not self.contribution.is_finite():
            raise ValueError("risk contribution must be finite")
        if not isinstance(self.direction, RiskDirection):
            raise ValueError("risk factor direction must be a supported RiskDirection")
        if (
            not isinstance(self.fact_refs, tuple)
            or not self.fact_refs
            or any(not isinstance(item, str) or not item.strip() for item in self.fact_refs)
        ):
            raise ValueError("risk factor must reference supporting facts")
        if len(set(self.fact_refs)) != len(self.fact_refs):
            raise ValueError("risk factor fact references must be unique")


@dataclass(frozen=True, slots=True)
class Recommendation:
    assertion_id: str
    code: str
    title: str
    explanation: str
    catalog_version: str
    related_factor_id: str | None
    related_reason_id: str | None
    evidence_refs: tuple[str, ...]

    def __post_init__(self) -> None:
        _validate_assertion(self.assertion_id, self.title, self.explanation, self.evidence_refs)
        if (
            not isinstance(self.code, str)
            or not self.code.strip()
            or not isinstance(self.catalog_version, str)
            or not self.catalog_version.strip()
        ):
            raise ValueError("recommendation code and catalog version must be non-empty")
        related = (self.related_factor_id, self.related_reason_id)
        if sum(item is not None for item in related) != 1:
            raise ValueError(
                "recommendation must reference exactly one visible risk factor or bank reason"
            )
        if any(
            item is not None and (not isinstance(item, str) or not item.strip()) for item in related
        ):
            raise ValueError("recommendation references must be null or non-empty strings")
        if not isinstance(self.related_factor_id, str) and self.related_factor_id is not None:
            raise ValueError("related_factor_id must be null or a string")
        if not isinstance(self.related_reason_id, str) and self.related_reason_id is not None:
            raise ValueError("related_reason_id must be null or a string")


@dataclass(frozen=True, slots=True)
class DecisionSnapshot:
    decision_id: str
    revision_id: str
    revision_version: int
    decision_at: datetime | None
    snapshot_hash: str
    facts: tuple[VerifiedFact, ...]
    official_reasons: tuple[OfficialBankReason, ...] = ()
    risk_factors: tuple[ModelRiskFactor, ...] = ()
    recommendations: tuple[Recommendation, ...] = ()
    model_availability: ModelAvailability = ModelAvailability.NOT_EXPECTED
    model_version: str | None = None
    profile_version: str = ""
    policy_version: str = ""
    catalog_version: str = ""

    def __post_init__(self) -> None:
        if (
            not isinstance(self.decision_id, str)
            or not self.decision_id.strip()
            or not isinstance(self.revision_id, str)
            or not self.revision_id.strip()
        ):
            raise ValueError("decision and revision identifiers must be non-empty")
        if (
            isinstance(self.revision_version, bool)
            or not isinstance(self.revision_version, int)
            or self.revision_version < 1
        ):
            raise ValueError("revision_version must be positive")
        if self.decision_at is not None and (
            not isinstance(self.decision_at, datetime)
            or self.decision_at.tzinfo is None
            or self.decision_at.utcoffset() is None
        ):
            raise ValueError("decision_at must be timezone-aware")
        if (
            not isinstance(self.snapshot_hash, str)
            or re.fullmatch(r"[0-9a-f]{64}", self.snapshot_hash) is None
        ):
            raise ValueError("snapshot_hash must be a lowercase SHA-256 digest")
        if not all(
            isinstance(items, tuple)
            for items in (
                self.facts,
                self.official_reasons,
                self.risk_factors,
                self.recommendations,
            )
        ):
            raise ValueError("snapshot assertion collections must be immutable tuples")
        if (
            any(not isinstance(item, VerifiedFact) for item in self.facts)
            or any(not isinstance(item, OfficialBankReason) for item in self.official_reasons)
            or any(not isinstance(item, ModelRiskFactor) for item in self.risk_factors)
            or any(not isinstance(item, Recommendation) for item in self.recommendations)
        ):
            raise ValueError("snapshot collections must contain their declared typed assertions")
        if not isinstance(self.model_availability, ModelAvailability):
            raise ValueError("model availability must be a supported ModelAvailability")
        if self.model_version is not None and (
            not isinstance(self.model_version, str) or not self.model_version.strip()
        ):
            raise ValueError("model_version must be null or a non-empty string")
        if not isinstance(self.profile_version, str) or not self.profile_version.strip():
            raise ValueError("snapshot requires a pinned profile version")
        if not isinstance(self.policy_version, str) or not self.policy_version.strip():
            raise ValueError("snapshot requires a pinned policy version")
        if self.official_reasons and (
            not isinstance(self.catalog_version, str) or not self.catalog_version.strip()
        ):
            raise ValueError("official reasons require a pinned catalog version")
        if (self.facts or self.risk_factors or self.recommendations) and (
            not isinstance(self.catalog_version, str) or not self.catalog_version.strip()
        ):
            raise ValueError("snapshot assertions require a pinned catalog version")
        assertion_ids = (
            [item.assertion_id for item in self.facts]
            + [item.assertion_id for item in self.official_reasons]
            + [item.assertion_id for item in self.risk_factors]
            + [item.assertion_id for item in self.recommendations]
        )
        if len(set(assertion_ids)) != len(assertion_ids):
            raise ValueError("assertion IDs must be unique across the snapshot")
        if self.model_availability in {ModelAvailability.AVAILABLE, ModelAvailability.REVOKED} and (
            not isinstance(self.model_version, str) or not self.model_version.strip()
        ):
            raise ValueError("available or revoked model requires a pinned model_version")
        if (
            self.model_availability is ModelAvailability.NOT_EXPECTED
            and self.model_version is not None
        ):
            raise ValueError(
                "a model version cannot be pinned when model availability is NOT_EXPECTED"
            )
        if self.risk_factors and self.model_availability not in {
            ModelAvailability.AVAILABLE,
            ModelAvailability.REVOKED,
        }:
            raise ValueError(
                "model risk factors require an available model or a revoked pinned model"
            )
        if len({item.code for item in self.risk_factors}) != len(self.risk_factors):
            raise ValueError("risk factor group codes must be unique")


def _validate_assertion(
    assertion_id: str, title: str, explanation: str, evidence_refs: tuple[str, ...]
) -> None:
    if any(
        not isinstance(value, str) or not value.strip()
        for value in (assertion_id, title, explanation)
    ):
        raise ValueError("assertion ID, title and explanation must be non-empty")
    if (
        not isinstance(evidence_refs, tuple)
        or not evidence_refs
        or any(not isinstance(item, str) or not item.strip() for item in evidence_refs)
    ):
        raise ValueError("every assertion must reference evidence")
    if len(set(evidence_refs)) != len(evidence_refs):
        raise ValueError("assertion evidence references must be unique")
