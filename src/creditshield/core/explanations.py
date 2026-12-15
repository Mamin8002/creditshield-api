"""Pure explanation projection, current disclosure filtering and evidence verification."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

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
    VerifiedFact,
)

NEUTRAL_UNAVAILABLE = "Объяснение сейчас недоступно"
UNKNOWN_OFFICIAL_REASON = "Точная причина отказа неизвестна"
_FORBIDDEN_TEXT = (
    "вероятность отказа",
    "банк, вероятно",
    "банк вероятно",
    "гарантируем одобрение",
    "гарантирует одобрение",
    "точно одобрят",
    "когда одобрят",
    "решение банка изменится",
    "обещаем одобрение",
)
_PROTECTED_PERSONAL_FIELDS = frozenset({"age", "NumberOfDependents"})


class ExplanationMode(StrEnum):
    FACTS_ONLY = "FACTS_ONLY"
    INDEPENDENT = "INDEPENDENT"
    VERIFIED = "VERIFIED"


class ExplanationStatus(StrEnum):
    COMPLETED = "COMPLETED"
    LIMITED = "LIMITED"


class ModelApplicability(StrEnum):
    APPLICABLE = "APPLICABLE"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    UNAVAILABLE = "UNAVAILABLE"


@dataclass(frozen=True, slots=True)
class FactProjection:
    field: str
    value: str | int | Decimal
    unit: str | None
    title: str
    explanation: str


@dataclass(frozen=True, slots=True)
class OfficialReasonProjection:
    code: str
    title: str
    explanation: str
    evidence_refs: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RiskFactorProjection:
    code: str
    direction: str
    title: str
    explanation: str
    fact_refs: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RecommendationProjection:
    code: str
    title: str
    explanation: str
    related_factor: str | None
    related_reason: str | None


@dataclass(frozen=True, slots=True)
class ClientCapabilities:
    risk_simulation: bool
    bank_decision_simulation: bool


@dataclass(frozen=True, slots=True)
class ClientProjection:
    status: ExplanationStatus
    mode: ExplanationMode | None
    official_reasons: tuple[OfficialReasonProjection, ...]
    official_reason_status: str
    risk_factors: tuple[RiskFactorProjection, ...]
    facts: tuple[FactProjection, ...]
    model_status: str
    model_applicability: ModelApplicability
    summary: str
    recommendations: tuple[RecommendationProjection, ...]
    capabilities: ClientCapabilities


@dataclass(frozen=True, slots=True)
class DisclosurePolicy:
    """Current, caller-independent disclosure grants; empty allowlists deny access."""

    version: str
    allowed_permission_ids: frozenset[str] = frozenset()
    allowed_source_ids: frozenset[str] = frozenset()
    allowed_fact_fields: frozenset[str] = frozenset()
    allowed_reason_codes: frozenset[str] = frozenset()
    allowed_risk_codes: frozenset[str] = frozenset()
    allowed_model_versions: frozenset[str] = frozenset()
    allowed_profile_versions: frozenset[str] = frozenset()
    allowed_catalog_versions: frozenset[str] = frozenset()
    allowed_recommendation_codes: frozenset[str] = frozenset()
    max_raw_ratio_by_field: tuple[tuple[str, Decimal], ...] = ()
    allow_official_reasons: bool = False
    allow_model_factors: bool = False
    editable_scenario_fields: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if not isinstance(self.version, str) or not self.version.strip():
            raise ValueError("disclosure policy version must be non-empty")
        allowlists = (
            self.allowed_permission_ids,
            self.allowed_source_ids,
            self.allowed_fact_fields,
            self.allowed_reason_codes,
            self.allowed_risk_codes,
            self.allowed_model_versions,
            self.allowed_profile_versions,
            self.allowed_catalog_versions,
            self.allowed_recommendation_codes,
            self.editable_scenario_fields,
        )
        if any(
            not isinstance(items, frozenset)
            or any(not isinstance(item, str) or not item.strip() for item in items)
            for items in allowlists
        ):
            raise ValueError(
                "disclosure policy allowlists must be immutable sets of non-empty strings"
            )
        if any(
            not isinstance(flag, bool)
            for flag in (self.allow_official_reasons, self.allow_model_factors)
        ):
            raise ValueError("disclosure policy switches must be booleans")
        if not isinstance(self.max_raw_ratio_by_field, tuple) or any(
            not isinstance(item, tuple)
            or len(item) != 2
            or not isinstance(item[0], str)
            or not item[0].strip()
            or not isinstance(item[1], Decimal)
            or not item[1].is_finite()
            or item[1] <= 1
            for item in self.max_raw_ratio_by_field
        ):
            raise ValueError(
                "raw ratio maxima must be immutable field/Decimal pairs greater than one"
            )
        if len({item[0] for item in self.max_raw_ratio_by_field}) != len(
            self.max_raw_ratio_by_field
        ):
            raise ValueError("raw ratio maximum fields must be unique")


@dataclass(frozen=True, slots=True)
class Explanation:
    decision_id: str
    revision_id: str
    revision_version: int
    decision_at: datetime | None
    snapshot_hash: str
    profile_version: str
    catalog_version: str
    policy_version: str
    model_version: str | None
    status: ExplanationStatus
    mode: ExplanationMode | None
    facts: tuple[VerifiedFact, ...]
    official_reasons: tuple[OfficialBankReason, ...]
    risk_factors: tuple[ModelRiskFactor, ...]
    recommendations: tuple[Recommendation, ...]
    official_reason_status: str
    model_status: str
    model_applicability: ModelApplicability
    summary: str
    risk_simulation_available: bool
    bank_decision_simulation_available: bool = False
    review_required: bool = False
    model_registry_version: str | None = None

    def __post_init__(self) -> None:
        for name in (
            "decision_id",
            "revision_id",
            "profile_version",
            "catalog_version",
            "policy_version",
            "summary",
            "snapshot_hash",
        ):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"explanation {name} must be non-empty")
        if (
            isinstance(self.revision_version, bool)
            or not isinstance(self.revision_version, int)
            or self.revision_version < 1
        ):
            raise ValueError("explanation revision_version must be positive")
        if self.decision_at is not None and (
            not isinstance(self.decision_at, datetime)
            or self.decision_at.tzinfo is None
            or self.decision_at.utcoffset() is None
        ):
            raise ValueError("explanation decision_at must be timezone-aware")
        if re.fullmatch(r"[0-9a-f]{64}", self.snapshot_hash) is None:
            raise ValueError("explanation snapshot_hash must be a lowercase SHA-256 digest")
        if not isinstance(self.status, ExplanationStatus) or (
            self.mode is not None and not isinstance(self.mode, ExplanationMode)
        ):
            raise ValueError("explanation status and mode must use supported enums")
        if not all(
            isinstance(items, tuple)
            for items in (
                self.facts,
                self.official_reasons,
                self.risk_factors,
                self.recommendations,
            )
        ):
            raise ValueError("explanation assertions must be immutable tuples")
        if (
            any(not isinstance(item, VerifiedFact) for item in self.facts)
            or any(not isinstance(item, OfficialBankReason) for item in self.official_reasons)
            or any(not isinstance(item, ModelRiskFactor) for item in self.risk_factors)
            or any(not isinstance(item, Recommendation) for item in self.recommendations)
        ):
            raise ValueError("explanation collections must contain their declared typed assertions")
        assertion_ids = tuple(
            item.assertion_id
            for items in (
                self.facts,
                self.official_reasons,
                self.risk_factors,
                self.recommendations,
            )
            for item in items
        )
        if len(set(assertion_ids)) != len(assertion_ids):
            raise ValueError("explanation assertion IDs must be unique across all source types")
        risk_codes = tuple(item.code for item in self.risk_factors)
        if len(set(risk_codes)) != len(risk_codes):
            raise ValueError("explanation risk factor group codes must be unique")
        if not isinstance(self.official_reason_status, str) or self.official_reason_status not in {
            "CONFIRMED",
            "UNAVAILABLE",
        }:
            raise ValueError("official reason status must be CONFIRMED or UNAVAILABLE")
        if not isinstance(self.model_status, str) or self.model_status not in {
            "AVAILABLE",
            "UNAVAILABLE",
            "NOT_APPLICABLE",
        }:
            raise ValueError("model status must be AVAILABLE, UNAVAILABLE or NOT_APPLICABLE")
        if not isinstance(self.model_applicability, ModelApplicability):
            raise ValueError("model applicability must use a supported ModelApplicability")
        if self.model_version is not None and (
            not isinstance(self.model_version, str) or not self.model_version.strip()
        ):
            raise ValueError("model_version must be null or a non-empty string")
        if self.model_registry_version is not None and (
            not isinstance(self.model_registry_version, str)
            or not self.model_registry_version.strip()
        ):
            raise ValueError("model_registry_version must be null or a non-empty string")
        if any(
            not isinstance(flag, bool)
            for flag in (
                self.risk_simulation_available,
                self.bank_decision_simulation_available,
                self.review_required,
            )
        ):
            raise ValueError("explanation capability and review flags must be booleans")


type Assertion = VerifiedFact | OfficialBankReason | ModelRiskFactor | Recommendation


@dataclass(frozen=True, slots=True)
class VerificationIssue:
    assertion_id: str
    code: str


@dataclass(frozen=True, slots=True)
class VerificationReport:
    valid: bool
    issues: tuple[VerificationIssue, ...]


def explain(
    snapshot: DecisionSnapshot,
    policy: DisclosurePolicy,
    catalog: ExplanationCatalog,
    evidence: tuple[EvidenceRecord, ...],
    model_registry: tuple[ModelCompatibility, ...] = (),
) -> Explanation:
    """Build a deterministic client projection using the policy current at call time."""

    evidence_by_id = _evidence_index(evidence)
    model_registry_by_key = _model_registry_index(model_registry)
    model_compatibility = _snapshot_model_compatibility(snapshot, model_registry_by_key)
    profile_allowed = snapshot.profile_version in policy.allowed_profile_versions
    catalog_allowed = (
        catalog.version == snapshot.catalog_version
        and catalog.version in policy.allowed_catalog_versions
    )
    catalog_by_id = {item.entry_id: item for item in catalog.entries}
    visible_facts = tuple(
        item
        for item in snapshot.facts
        if profile_allowed
        and _fact_value_displayable(item, policy)
        and item.field in policy.allowed_fact_fields
        and catalog_allowed
        and _catalog_matches(item, catalog_by_id)
        and _safe_claim_text(item.title, item.explanation)
        and assertion_is_disclosable(
            item, snapshot.decision_id, evidence_by_id, policy, snapshot.decision_at
        )
    )
    visible_reasons = tuple(
        item
        for item in snapshot.official_reasons
        if profile_allowed
        and policy.allow_official_reasons
        and item.code in policy.allowed_reason_codes
        and item.catalog_version in policy.allowed_catalog_versions
        and item.catalog_version == snapshot.catalog_version
        and catalog_allowed
        and _catalog_matches(item, catalog_by_id)
        and _safe_claim_text(item.title, item.explanation)
        and assertion_is_disclosable(
            item, snapshot.decision_id, evidence_by_id, policy, snapshot.decision_at
        )
    )
    visible_risk = tuple(
        item
        for item in snapshot.risk_factors
        if profile_allowed
        and snapshot.model_availability is ModelAvailability.AVAILABLE
        and model_compatibility is not None
        and model_compatibility.state is ModelCompatibilityState.ACTIVE
        and policy.allow_model_factors
        and item.code in policy.allowed_risk_codes
        and snapshot.model_version in policy.allowed_model_versions
        and item.model_version == snapshot.model_version
        and item.stability_verified
        and catalog_allowed
        and _catalog_matches(item, catalog_by_id)
        and item.direction.value == "INCREASES_RISK"
        and item.contribution > 0
        and set(item.fact_refs).issubset({fact.assertion_id for fact in visible_facts})
        and not any(
            fact.field in _PROTECTED_PERSONAL_FIELDS
            for fact in visible_facts
            if fact.assertion_id in item.fact_refs
        )
        and _safe_claim_text(item.title, item.explanation)
        and assertion_is_disclosable(
            item, snapshot.decision_id, evidence_by_id, policy, snapshot.decision_at
        )
    )
    visible_risk = tuple(
        sorted(visible_risk, key=lambda item: (-item.contribution, item.code, item.assertion_id))[
            :3
        ]
    )
    visible_recommendations = tuple(
        item
        for item in snapshot.recommendations
        if profile_allowed
        and catalog_allowed
        and item.code in policy.allowed_recommendation_codes
        and item.catalog_version == snapshot.catalog_version
        and _catalog_matches(item, catalog_by_id)
        and _safe_claim_text(item.title, item.explanation)
        and _assertion_references_visible(item, visible_reasons, visible_risk)
        and assertion_is_disclosable(
            item, snapshot.decision_id, evidence_by_id, policy, snapshot.decision_at
        )
    )

    if visible_reasons:
        mode: ExplanationMode | None = ExplanationMode.VERIFIED
    elif visible_risk:
        mode = ExplanationMode.INDEPENDENT
    elif visible_facts:
        mode = ExplanationMode.FACTS_ONLY
    else:
        mode = None

    model_unavailable = snapshot.model_availability in {
        ModelAvailability.UNAVAILABLE,
        ModelAvailability.REVOKED,
    } or (
        model_compatibility is not None
        and model_compatibility.state is ModelCompatibilityState.REVOKED
    )
    status = ExplanationStatus.LIMITED if model_unavailable else ExplanationStatus.COMPLETED
    if mode is None:
        status = ExplanationStatus.LIMITED
    summary = _render_summary(
        mode=mode,
        facts=visible_facts,
        reasons=visible_reasons,
        risk_factors=visible_risk,
        model_unavailable=model_unavailable,
    )

    model_status = (
        "AVAILABLE" if visible_risk else "UNAVAILABLE" if model_unavailable else "NOT_APPLICABLE"
    )
    model_applicability = (
        ModelApplicability.APPLICABLE
        if visible_risk
        else ModelApplicability.UNAVAILABLE
        if model_unavailable
        else ModelApplicability.NOT_APPLICABLE
    )
    return Explanation(
        decision_id=snapshot.decision_id,
        revision_id=snapshot.revision_id,
        revision_version=snapshot.revision_version,
        decision_at=snapshot.decision_at,
        snapshot_hash=snapshot.snapshot_hash,
        profile_version=snapshot.profile_version,
        catalog_version=snapshot.catalog_version,
        policy_version=policy.version,
        model_version=snapshot.model_version if visible_risk else None,
        status=status,
        mode=mode,
        facts=visible_facts,
        official_reasons=visible_reasons,
        risk_factors=visible_risk,
        recommendations=visible_recommendations,
        official_reason_status="CONFIRMED" if visible_reasons else "UNAVAILABLE",
        model_status=model_status,
        model_applicability=model_applicability,
        summary=summary,
        risk_simulation_available=False,
        model_registry_version=(
            model_compatibility.registry_version if visible_risk and model_compatibility else None
        ),
        review_required=_requires_internal_review(
            snapshot,
            evidence_by_id,
            policy,
            catalog,
            catalog_by_id,
            visible_reasons,
            visible_risk,
            model_compatibility,
        ),
    )


def verify(
    result: Explanation,
    evidence: tuple[EvidenceRecord, ...],
    policy: DisclosurePolicy,
    catalog: ExplanationCatalog,
    model_registry: tuple[ModelCompatibility, ...] = (),
) -> VerificationReport:
    """Re-check every claim against supplied evidence and the current policy."""

    evidence_by_id = _evidence_index(evidence)
    model_registry_by_key = _model_registry_index(model_registry)
    issues: list[VerificationIssue] = []
    has_assertions = bool(_all_assertions(result))
    if result.policy_version != policy.version:
        issues.append(VerificationIssue("", "POLICY_VERSION_MISMATCH"))
    if has_assertions and result.profile_version not in policy.allowed_profile_versions:
        issues.append(VerificationIssue("", "PROFILE_VERSION_NOT_ALLOWED"))
    catalog_by_id = {item.entry_id: item for item in catalog.entries}
    if has_assertions and result.catalog_version != catalog.version:
        issues.append(VerificationIssue("", "CATALOG_VERSION_MISMATCH"))
    if has_assertions and result.catalog_version not in policy.allowed_catalog_versions:
        issues.append(VerificationIssue("", "CATALOG_VERSION_NOT_ALLOWED"))
    if (
        result.model_version is not None
        and result.model_version not in policy.allowed_model_versions
    ):
        issues.append(VerificationIssue("", "MODEL_VERSION_NOT_ALLOWED"))
    if result.mode is ExplanationMode.FACTS_ONLY and (
        result.official_reasons or result.risk_factors or result.recommendations
    ):
        issues.append(VerificationIssue("", "FACTS_ONLY_SOURCE_MIX"))
    if result.mode is ExplanationMode.FACTS_ONLY and not result.facts:
        issues.append(VerificationIssue("", "FACTS_ONLY_FACT_MISSING"))
    if result.mode is ExplanationMode.INDEPENDENT and (
        result.official_reasons or not result.risk_factors
    ):
        issues.append(VerificationIssue("", "INDEPENDENT_SOURCE_MISMATCH"))
    if result.mode is ExplanationMode.VERIFIED and not result.official_reasons:
        issues.append(VerificationIssue("", "VERIFIED_REASON_MISSING"))
    if result.mode is None and (
        result.facts or result.official_reasons or result.risk_factors or result.recommendations
    ):
        issues.append(VerificationIssue("", "EMPTY_MODE_HAS_ASSERTIONS"))
    if result.mode is None and result.status is not ExplanationStatus.LIMITED:
        issues.append(VerificationIssue("", "EMPTY_MODE_STATUS_MISMATCH"))
    expected_status = (
        ExplanationStatus.LIMITED
        if result.mode is None or result.model_status == "UNAVAILABLE"
        else ExplanationStatus.COMPLETED
    )
    if result.status is not expected_status:
        issues.append(VerificationIssue("", "EXPLANATION_STATUS_MISMATCH"))
    if result.risk_simulation_available or result.bank_decision_simulation_available:
        issues.append(VerificationIssue("", "UNSUPPORTED_SIMULATION_CAPABILITY"))
    if len(result.risk_factors) > 3 or any(
        item.direction.value != "INCREASES_RISK" or item.contribution <= 0
        for item in result.risk_factors
    ):
        issues.append(VerificationIssue("", "RISK_FACTOR_SELECTION_INVALID"))
    if tuple(result.risk_factors) != tuple(
        sorted(
            result.risk_factors, key=lambda item: (-item.contribution, item.code, item.assertion_id)
        )
    ):
        issues.append(VerificationIssue("", "RISK_FACTOR_ORDER_INVALID"))
    if bool(result.risk_factors) != (result.model_status == "AVAILABLE"):
        issues.append(VerificationIssue("", "MODEL_STATUS_MISMATCH"))
    expected_applicability = (
        ModelApplicability.APPLICABLE
        if result.model_status == "AVAILABLE"
        else ModelApplicability.UNAVAILABLE
        if result.model_status == "UNAVAILABLE"
        else ModelApplicability.NOT_APPLICABLE
    )
    if result.model_applicability is not expected_applicability:
        issues.append(VerificationIssue("", "MODEL_APPLICABILITY_MISMATCH"))
    if re.fullmatch(r"[0-9a-f]{64}", result.snapshot_hash) is None:
        issues.append(VerificationIssue("", "SNAPSHOT_HASH_INVALID"))
    if bool(result.risk_factors) != (result.model_version is not None) or any(
        item.model_version != result.model_version for item in result.risk_factors
    ):
        issues.append(VerificationIssue("", "MODEL_VERSION_BINDING_MISMATCH"))
    if result.risk_factors:
        compatibility = (
            model_registry_by_key.get(
                (result.model_version, result.profile_version, result.catalog_version)
            )
            if result.model_version is not None
            else None
        )
        if compatibility is None:
            issues.append(VerificationIssue("", "MODEL_PROFILE_INCOMPATIBLE"))
        elif compatibility.state is not ModelCompatibilityState.ACTIVE:
            issues.append(VerificationIssue("", "MODEL_RELEASE_NOT_ACTIVE"))
        elif result.model_registry_version != compatibility.registry_version:
            issues.append(VerificationIssue("", "MODEL_REGISTRY_VERSION_MISMATCH"))
    elif result.model_registry_version is not None:
        issues.append(VerificationIssue("", "MODEL_REGISTRY_VERSION_WITHOUT_MODEL_FACTORS"))

    for assertion in _all_assertions(result):
        if not assertion_is_disclosable(
            assertion, result.decision_id, evidence_by_id, policy, result.decision_at
        ):
            issues.append(
                VerificationIssue(assertion.assertion_id, "EVIDENCE_OR_PERMISSION_INVALID")
            )
        if (
            isinstance(assertion, VerifiedFact)
            and assertion.field not in policy.allowed_fact_fields
        ):
            issues.append(VerificationIssue(assertion.assertion_id, "FACT_FIELD_NOT_ALLOWED"))
        elif isinstance(assertion, OfficialBankReason) and (
            not policy.allow_official_reasons
            or assertion.code not in policy.allowed_reason_codes
            or assertion.catalog_version not in policy.allowed_catalog_versions
            or assertion.catalog_version != result.catalog_version
        ):
            issues.append(VerificationIssue(assertion.assertion_id, "OFFICIAL_REASON_NOT_ALLOWED"))
        elif isinstance(assertion, ModelRiskFactor) and (
            not policy.allow_model_factors
            or assertion.code not in policy.allowed_risk_codes
            or not assertion.stability_verified
            or assertion.model_version not in policy.allowed_model_versions
            or assertion.model_version != result.model_version
        ):
            issues.append(VerificationIssue(assertion.assertion_id, "MODEL_FACTOR_NOT_ALLOWED"))
        elif isinstance(assertion, Recommendation) and (
            assertion.code not in policy.allowed_recommendation_codes
            or assertion.catalog_version != result.catalog_version
        ):
            issues.append(VerificationIssue(assertion.assertion_id, "RECOMMENDATION_NOT_ALLOWED"))
        if not _safe_claim_text(assertion.title, assertion.explanation):
            issues.append(VerificationIssue(assertion.assertion_id, "UNSAFE_CLAIM_TEXT"))
        if not _catalog_matches(assertion, catalog_by_id):
            issues.append(VerificationIssue(assertion.assertion_id, "CATALOG_TEXT_MISMATCH"))
        if isinstance(assertion, VerifiedFact) and not _fact_value_displayable(assertion, policy):
            issues.append(
                VerificationIssue(assertion.assertion_id, "FACT_VALUE_OUTSIDE_DISPLAY_RANGE")
            )
        if isinstance(assertion, ModelRiskFactor) and not set(assertion.fact_refs).issubset(
            {fact.assertion_id for fact in result.facts}
        ):
            issues.append(
                VerificationIssue(assertion.assertion_id, "SUPPORTING_FACT_NOT_DISCLOSED")
            )
        if isinstance(assertion, ModelRiskFactor) and any(
            fact.field in _PROTECTED_PERSONAL_FIELDS
            for fact in result.facts
            if fact.assertion_id in assertion.fact_refs
        ):
            issues.append(
                VerificationIssue(assertion.assertion_id, "PROTECTED_FACT_AS_RISK_FACTOR")
            )
        if isinstance(assertion, Recommendation) and not _assertion_references_visible(
            assertion, result.official_reasons, result.risk_factors
        ):
            issues.append(
                VerificationIssue(assertion.assertion_id, "RECOMMENDATION_REFERENCE_NOT_VISIBLE")
            )
    if result.official_reason_status != ("CONFIRMED" if result.official_reasons else "UNAVAILABLE"):
        issues.append(VerificationIssue("", "OFFICIAL_REASON_STATUS_MISMATCH"))
    if not result.summary.strip():
        issues.append(VerificationIssue("", "SUMMARY_EMPTY"))
    expected_summary = _render_summary(
        mode=result.mode,
        facts=result.facts,
        reasons=result.official_reasons,
        risk_factors=result.risk_factors,
        model_unavailable=result.model_status == "UNAVAILABLE",
    )
    if result.summary != expected_summary:
        issues.append(VerificationIssue("", "SUMMARY_ASSERTION_MISMATCH"))
    return VerificationReport(valid=not issues, issues=tuple(issues))


def project_client(
    result: Explanation,
    evidence: tuple[EvidenceRecord, ...],
    policy: DisclosurePolicy,
    catalog: ExplanationCatalog,
    model_registry: tuple[ModelCompatibility, ...] = (),
) -> ClientProjection:
    """Re-filter an immutable result under current disclosure and model policies."""

    evidence_by_id = _evidence_index(evidence)
    model_registry_by_key = _model_registry_index(model_registry)
    profile_allowed = result.profile_version in policy.allowed_profile_versions
    catalog_allowed = (
        result.catalog_version == catalog.version
        and catalog.version in policy.allowed_catalog_versions
    )
    catalog_by_id = {item.entry_id: item for item in catalog.entries}

    facts = tuple(
        item
        for item in result.facts
        if profile_allowed
        and catalog_allowed
        and item.field in policy.allowed_fact_fields
        and _fact_value_displayable(item, policy)
        and _catalog_matches(item, catalog_by_id)
        and _safe_claim_text(item.title, item.explanation)
        and assertion_is_disclosable(
            item, result.decision_id, evidence_by_id, policy, result.decision_at
        )
    )
    reasons = tuple(
        item
        for item in result.official_reasons
        if profile_allowed
        and catalog_allowed
        and policy.allow_official_reasons
        and item.code in policy.allowed_reason_codes
        and item.catalog_version == result.catalog_version
        and item.catalog_version in policy.allowed_catalog_versions
        and _catalog_matches(item, catalog_by_id)
        and _safe_claim_text(item.title, item.explanation)
        and assertion_is_disclosable(
            item, result.decision_id, evidence_by_id, policy, result.decision_at
        )
    )
    compatibility = (
        model_registry_by_key.get(
            (result.model_version, result.profile_version, result.catalog_version)
        )
        if result.model_version is not None
        else None
    )
    model_active = (
        compatibility is not None
        and compatibility.state is ModelCompatibilityState.ACTIVE
        and compatibility.registry_version == result.model_registry_version
    )
    facts_by_id = {item.assertion_id: item for item in facts}
    risk = tuple(
        item
        for item in result.risk_factors
        if profile_allowed
        and catalog_allowed
        and result.model_status == "AVAILABLE"
        and model_active
        and policy.allow_model_factors
        and item.code in policy.allowed_risk_codes
        and item.model_version in policy.allowed_model_versions
        and item.model_version == result.model_version
        and item.stability_verified
        and item.direction.value == "INCREASES_RISK"
        and item.contribution > 0
        and set(item.fact_refs).issubset(facts_by_id)
        and not any(
            facts_by_id[reference].field in _PROTECTED_PERSONAL_FIELDS
            for reference in item.fact_refs
        )
        and _catalog_matches(item, catalog_by_id)
        and _safe_claim_text(item.title, item.explanation)
        and assertion_is_disclosable(
            item, result.decision_id, evidence_by_id, policy, result.decision_at
        )
    )
    risk = tuple(
        sorted(risk, key=lambda item: (-item.contribution, item.code, item.assertion_id))[:3]
    )
    recommendations = tuple(
        item
        for item in result.recommendations
        if profile_allowed
        and catalog_allowed
        and item.code in policy.allowed_recommendation_codes
        and item.catalog_version == result.catalog_version
        and _catalog_matches(item, catalog_by_id)
        and _safe_claim_text(item.title, item.explanation)
        and _assertion_references_visible(item, reasons, risk)
        and assertion_is_disclosable(
            item, result.decision_id, evidence_by_id, policy, result.decision_at
        )
    )

    if reasons:
        mode: ExplanationMode | None = ExplanationMode.VERIFIED
    elif risk:
        mode = ExplanationMode.INDEPENDENT
    elif facts:
        mode = ExplanationMode.FACTS_ONLY
    else:
        mode = None
    model_unavailable = result.model_status == "UNAVAILABLE" or (
        compatibility is not None and compatibility.state is ModelCompatibilityState.REVOKED
    )
    model_status = "AVAILABLE" if risk else "UNAVAILABLE" if model_unavailable else "NOT_APPLICABLE"
    model_applicability = (
        ModelApplicability.APPLICABLE
        if risk
        else ModelApplicability.UNAVAILABLE
        if model_unavailable
        else ModelApplicability.NOT_APPLICABLE
    )
    shadow_factor_ids = (
        {item.assertion_id for item in result.risk_factors}
        if compatibility is not None and compatibility.state is ModelCompatibilityState.SHADOW
        else set()
    )
    filtered_result = replace(
        result,
        policy_version=policy.version,
        model_version=result.model_version if risk else None,
        model_registry_version=compatibility.registry_version if risk and compatibility else None,
        status=(
            ExplanationStatus.LIMITED
            if mode is None or model_unavailable
            else ExplanationStatus.COMPLETED
        ),
        mode=mode,
        facts=facts,
        official_reasons=reasons,
        risk_factors=risk,
        recommendations=recommendations,
        official_reason_status="CONFIRMED" if reasons else "UNAVAILABLE",
        model_status=model_status,
        model_applicability=model_applicability,
        summary=_render_summary(
            mode=mode,
            facts=facts,
            reasons=reasons,
            risk_factors=risk,
            model_unavailable=model_unavailable,
        ),
        review_required=result.review_required
        or (bool(result.risk_factors) and compatibility is None)
        or (
            bool(result.risk_factors)
            and not model_active
            and compatibility is not None
            and compatibility.state is not ModelCompatibilityState.SHADOW
        )
        or (compatibility is not None and compatibility.state is ModelCompatibilityState.REVOKED)
        or any(
            not assertion_is_disclosable(
                assertion, result.decision_id, evidence_by_id, policy, result.decision_at
            )
            for assertion in _all_assertions(result)
            if not (
                isinstance(assertion, ModelRiskFactor)
                and compatibility is not None
                and compatibility.state is ModelCompatibilityState.SHADOW
            )
            and not (
                isinstance(assertion, Recommendation)
                and assertion.related_factor_id in shadow_factor_ids
            )
        ),
    )
    if not verify(filtered_result, evidence, policy, catalog, model_registry).valid:
        raise ValueError("cannot project an explanation that failed internal verification")

    facts_by_id = {item.assertion_id: item for item in filtered_result.facts}
    reasons_by_id = {item.assertion_id: item for item in filtered_result.official_reasons}
    factors_by_id = {item.assertion_id: item for item in filtered_result.risk_factors}
    return ClientProjection(
        status=filtered_result.status,
        mode=filtered_result.mode,
        official_reasons=tuple(
            OfficialReasonProjection(item.code, item.title, item.explanation, item.evidence_refs)
            for item in filtered_result.official_reasons
        ),
        official_reason_status=filtered_result.official_reason_status,
        risk_factors=tuple(
            RiskFactorProjection(
                code=item.code,
                direction=item.direction.value,
                title=item.title,
                explanation=item.explanation,
                fact_refs=tuple(facts_by_id[reference].field for reference in item.fact_refs),
            )
            for item in filtered_result.risk_factors
        ),
        facts=tuple(_project_fact(item) for item in filtered_result.facts),
        model_status=filtered_result.model_status,
        model_applicability=filtered_result.model_applicability,
        summary=filtered_result.summary,
        recommendations=tuple(
            RecommendationProjection(
                code=item.code,
                title=item.title,
                explanation=item.explanation,
                related_factor=(
                    factors_by_id[item.related_factor_id].code
                    if item.related_factor_id is not None
                    else None
                ),
                related_reason=(
                    reasons_by_id[item.related_reason_id].code
                    if item.related_reason_id is not None
                    else None
                ),
            )
            for item in filtered_result.recommendations
        ),
        capabilities=ClientCapabilities(
            risk_simulation=filtered_result.risk_simulation_available,
            bank_decision_simulation=filtered_result.bank_decision_simulation_available,
        ),
    )


def _project_fact(fact: VerifiedFact) -> FactProjection:
    if fact.value is None:
        raise ValueError("verified client facts must have a concrete value")
    return FactProjection(
        field=fact.field,
        value=fact.value,
        unit=fact.unit,
        title=fact.title,
        explanation=fact.explanation,
    )


def _evidence_index(evidence: tuple[EvidenceRecord, ...]) -> dict[str, EvidenceRecord]:
    if not isinstance(evidence, tuple) or any(
        not isinstance(item, EvidenceRecord) for item in evidence
    ):
        raise ValueError("evidence must be an immutable tuple of typed records")
    indexed = {item.evidence_id: item for item in evidence}
    if len(indexed) != len(evidence):
        raise ValueError("evidence IDs must be unique")
    return indexed


def _model_registry_index(
    model_registry: tuple[ModelCompatibility, ...],
) -> dict[tuple[str, str, str], ModelCompatibility]:
    if not isinstance(model_registry, tuple) or any(
        not isinstance(item, ModelCompatibility) for item in model_registry
    ):
        raise ValueError("model registry must be an immutable tuple of typed compatibility entries")
    indexed = {
        (item.model_version, item.profile_version, item.catalog_version): item
        for item in model_registry
    }
    if len(indexed) != len(model_registry):
        raise ValueError("model compatibility entries must have unique model/profile/catalog keys")
    return indexed


def _snapshot_model_compatibility(
    snapshot: DecisionSnapshot,
    model_registry: dict[tuple[str, str, str], ModelCompatibility],
) -> ModelCompatibility | None:
    if snapshot.model_version is None:
        return None
    return model_registry.get(
        (snapshot.model_version, snapshot.profile_version, snapshot.catalog_version)
    )


def assertion_is_disclosable(
    assertion: Assertion,
    decision_id: str,
    evidence: dict[str, EvidenceRecord],
    policy: DisclosurePolicy,
    decision_at: datetime | None,
) -> bool:
    # No observation can be proven to precede the bank decision without its
    # attested timestamp. Keep all assertions internal and let explain() return
    # the neutral LIMITED projection in that case.
    if decision_at is None:
        return False
    for reference in assertion.evidence_refs:
        item = evidence.get(reference)
        if item is None or item.decision_id != decision_id:
            return False
        if item.status is not EvidenceStatus.VERIFIED:
            return False
        if item.permission_id not in policy.allowed_permission_ids:
            return False
        if item.source_id not in policy.allowed_source_ids:
            return False
        if not item.field_refs:
            return False
        if isinstance(assertion, VerifiedFact) and assertion.field not in item.field_refs:
            return False
        if item.observed_at > decision_at:
            return False
        if isinstance(assertion, OfficialBankReason) and (
            "official_reason_code" not in item.field_refs
            or item.version != assertion.catalog_version
            or assertion.catalog_version not in policy.allowed_catalog_versions
        ):
            return False
        if isinstance(assertion, ModelRiskFactor) and (
            "model_contribution" not in item.field_refs or item.version != assertion.model_version
        ):
            return False
        if isinstance(assertion, Recommendation) and (
            "recommendation_rule" not in item.field_refs
            or item.version != assertion.catalog_version
            or assertion.catalog_version not in policy.allowed_catalog_versions
        ):
            return False
    return True


def _render_summary(
    *,
    mode: ExplanationMode | None,
    facts: tuple[VerifiedFact, ...],
    reasons: tuple[OfficialBankReason, ...],
    risk_factors: tuple[ModelRiskFactor, ...],
    model_unavailable: bool,
) -> str:
    if mode is None:
        return NEUTRAL_UNAVAILABLE
    parts: list[str] = []
    if not reasons:
        parts.append(UNKNOWN_OFFICIAL_REASON)
    parts.extend(_render_fact(item) for item in facts)
    parts.extend(item.explanation for item in reasons)
    parts.extend(item.explanation for item in risk_factors)
    if model_unavailable:
        parts.append("Оценка модели сейчас недоступна.")
    return " ".join(parts)


def _all_assertions(result: Explanation) -> tuple[Assertion, ...]:
    return (*result.facts, *result.official_reasons, *result.risk_factors, *result.recommendations)


def _requires_internal_review(
    snapshot: DecisionSnapshot,
    evidence: dict[str, EvidenceRecord],
    policy: DisclosurePolicy,
    catalog: ExplanationCatalog,
    catalog_by_id: dict[str, CatalogEntry],
    visible_reasons: tuple[OfficialBankReason, ...],
    visible_risk: tuple[ModelRiskFactor, ...],
    model_compatibility: ModelCompatibility | None,
) -> bool:
    if (
        catalog.version != snapshot.catalog_version
        or catalog.version not in policy.allowed_catalog_versions
    ):
        return True
    if snapshot.model_availability is ModelAvailability.REVOKED and snapshot.risk_factors:
        return True
    if snapshot.risk_factors and model_compatibility is None:
        return True
    if (
        snapshot.risk_factors
        and model_compatibility is not None
        and model_compatibility.state is ModelCompatibilityState.REVOKED
    ):
        return True
    for reason in snapshot.official_reasons:
        if (
            reason.code not in policy.allowed_reason_codes
            or reason.catalog_version != snapshot.catalog_version
            or not assertion_is_disclosable(
                reason, snapshot.decision_id, evidence, policy, snapshot.decision_at
            )
        ):
            return True
    snapshot_assertions = _all_snapshot_assertions(snapshot)
    if (
        model_compatibility is not None
        and model_compatibility.state is ModelCompatibilityState.SHADOW
    ):
        shadow_factor_ids = {item.assertion_id for item in snapshot.risk_factors}
        snapshot_assertions = tuple(
            item
            for item in snapshot_assertions
            if not isinstance(item, ModelRiskFactor)
            and not (
                isinstance(item, Recommendation) and item.related_factor_id in shadow_factor_ids
            )
        )
    for assertion in snapshot_assertions:
        if not _catalog_matches(assertion, catalog_by_id):
            return True
        if isinstance(assertion, VerifiedFact) and not _fact_value_displayable(assertion, policy):
            return True
        if (
            isinstance(assertion, ModelRiskFactor)
            and assertion.model_version != snapshot.model_version
        ):
            return True
        if not assertion_is_disclosable(
            assertion, snapshot.decision_id, evidence, policy, snapshot.decision_at
        ):
            return True
        if isinstance(assertion, Recommendation) and (
            assertion.code not in policy.allowed_recommendation_codes
            or assertion.catalog_version != snapshot.catalog_version
            or not _assertion_references_visible(assertion, visible_reasons, visible_risk)
        ):
            return True
    return False


def _fact_value_displayable(fact: VerifiedFact, policy: DisclosurePolicy) -> bool:
    if fact.value is None:
        return False
    if fact.unit != "percent":
        return True
    value = Decimal(str(fact.value))
    if not value.is_finite() or value < 0:
        return False
    if value <= 1:
        return True
    maximum = dict(policy.max_raw_ratio_by_field).get(fact.field)
    return maximum is not None and value <= maximum


def _catalog_matches(assertion: Assertion, catalog: Mapping[str, CatalogEntry]) -> bool:
    entry_id = (
        f"fact:{assertion.field}"
        if isinstance(assertion, VerifiedFact)
        else f"reason:{assertion.code}"
        if isinstance(assertion, OfficialBankReason)
        else f"risk:{assertion.code}"
        if isinstance(assertion, ModelRiskFactor)
        else f"recommendation:{assertion.code}"
    )
    entry = catalog.get(entry_id)
    return (
        entry is not None
        and entry.title == assertion.title
        and entry.explanation == assertion.explanation
    )


def _all_snapshot_assertions(snapshot: DecisionSnapshot) -> tuple[Assertion, ...]:
    return (
        *snapshot.facts,
        *snapshot.official_reasons,
        *snapshot.risk_factors,
        *snapshot.recommendations,
    )


def _assertion_references_visible(
    recommendation: Recommendation,
    reasons: tuple[OfficialBankReason, ...],
    risk_factors: tuple[ModelRiskFactor, ...],
) -> bool:
    if recommendation.related_factor_id is not None:
        return recommendation.related_factor_id in {item.assertion_id for item in risk_factors}
    if recommendation.related_reason_id is not None:
        return recommendation.related_reason_id in {item.assertion_id for item in reasons}
    return False


def _render_fact(fact: VerifiedFact) -> str:
    value = str(fact.value)
    if fact.unit == "percent":
        numeric = Decimal(str(fact.value))
        if numeric <= 1:
            value = f"{_decimal_percent(fact.value)}%"
        else:
            value = f"{value} (исходный коэффициент)"
    elif fact.unit:
        value = f"{value} {fact.unit}"
    return f"{fact.explanation} Значение: {value}."


def _safe_claim_text(title: str, explanation: str) -> bool:
    combined = f"{title} {explanation}".casefold()
    return not any(phrase in combined for phrase in _FORBIDDEN_TEXT)


def _decimal_percent(value: str | int | Decimal | None) -> str:
    number = Decimal(str(value)) * Decimal(100)
    rendered = format(number.normalize(), "f")
    return rendered.rstrip("0").rstrip(".") if "." in rendered else rendered
