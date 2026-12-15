"""Synthetic pure-bridge tests; fixtures do not establish provenance or authorization."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, cast

import pytest

import creditshield.adapters.persistence.client_projection as client_projection_module
import creditshield.core.explanations as core_explanations
from creditshield.adapters.persistence.client_projection import (
    UntrustedProjectionMaterial,
    build_client_projection,
)
from creditshield.adapters.persistence.typed_projection_codec import serialize_typed_material
from creditshield.core.explanations import (
    ClientProjection,
    DisclosurePolicy,
    ExplanationMode,
    ExplanationStatus,
)
from creditshield.core.explanations import explain as core_explain
from creditshield.core.explanations import project_client as core_project_client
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
    RiskDirection,
    VerifiedFact,
)

DECISION = "decision-1"
REVISION = "revision-1"
HASH = "a" * 64
NOW = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)


def _material(
    *, source: str = "source-1", permission: str = "permission-1", with_risk: bool = False
) -> tuple[
    DecisionSnapshot,
    tuple[EvidenceRecord, ...],
    ExplanationCatalog,
    tuple[ModelCompatibility, ...],
]:
    fact = VerifiedFact(
        "fact-1",
        "income",
        Decimal("123.4500"),
        "currency",
        "Income",
        "Synthetic verified income",
        ("evidence-1",),
    )
    evidence = [
        EvidenceRecord(
            "evidence-1",
            DECISION,
            source,
            ("income",),
            NOW,
            "synthetic-rule-v1",
            "source-v1",
            permission,
            EvidenceStatus.VERIFIED,
        )
    ]
    facts = (fact,)
    risk: tuple[ModelRiskFactor, ...] = ()
    compatibility: tuple[ModelCompatibility, ...] = ()
    availability = ModelAvailability.NOT_EXPECTED
    model_version = None
    catalog_entries = [CatalogEntry("fact:income", "Income", "Synthetic verified income")]
    if with_risk:
        risk = (
            ModelRiskFactor(
                "risk-1",
                "risk-code",
                RiskDirection.INCREASES_RISK,
                "Risk",
                "Synthetic model risk",
                "model-v1",
                "raw_log_odds",
                Decimal("0.25"),
                ("fact-1",),
                ("evidence-risk",),
                True,
            ),
        )
        evidence.append(
            EvidenceRecord(
                "evidence-risk",
                DECISION,
                "model-source",
                ("model_contribution",),
                NOW,
                "synthetic-model-rule",
                "model-v1",
                "model-permission",
                EvidenceStatus.VERIFIED,
            )
        )
        compatibility = (
            ModelCompatibility(
                "model-v1",
                "profile-v1",
                "catalog-v1",
                "registry-v1",
                ModelCompatibilityState.ACTIVE,
            ),
        )
        availability = ModelAvailability.AVAILABLE
        model_version = "model-v1"
        catalog_entries.append(CatalogEntry("risk:risk-code", "Risk", "Synthetic model risk"))
    snapshot = DecisionSnapshot(
        DECISION,
        REVISION,
        1,
        NOW,
        HASH,
        facts,
        (),
        risk,
        (),
        availability,
        model_version,
        "profile-v1",
        "policy-at-decision",
        "catalog-v1",
    )
    catalog = ExplanationCatalog("catalog-v1", tuple(catalog_entries))
    return snapshot, tuple(evidence), catalog, compatibility


def _payload(
    *, source: str = "source-1", permission: str = "permission-1", with_risk: bool = False
) -> dict[str, object]:
    snapshot, evidence, catalog, compatibility = _material(
        source=source, permission=permission, with_risk=with_risk
    )
    return serialize_typed_material(snapshot, evidence, catalog, compatibility)


def _policy(version: str = "policy-v1", **changes: object) -> DisclosurePolicy:
    values: dict[str, object] = {
        "version": version,
        "allowed_permission_ids": frozenset({"permission-1", "model-permission"}),
        "allowed_source_ids": frozenset({"source-1", "model-source"}),
        "allowed_fact_fields": frozenset({"income"}),
        "allowed_profile_versions": frozenset({"profile-v1"}),
        "allowed_catalog_versions": frozenset({"catalog-v1"}),
        "allowed_model_versions": frozenset({"model-v1"}),
        "allowed_risk_codes": frozenset({"risk-code"}),
        "allow_model_factors": True,
    }
    values.update(changes)
    return DisclosurePolicy(**values)  # type: ignore[arg-type]


def _build(
    payload: object,
    policy: DisclosurePolicy | None = None,
    *,
    expected_decision_id: str = DECISION,
    expected_revision_id: str = REVISION,
    expected_revision_version: int = 1,
    expected_profile_version: str = "profile-v1",
    expected_snapshot_hash: str = HASH,
) -> ClientProjection:
    return build_client_projection(
        cast(Any, payload),
        expected_decision_id=expected_decision_id,
        expected_revision_id=expected_revision_id,
        expected_revision_version=expected_revision_version,
        expected_profile_version=expected_profile_version,
        expected_snapshot_hash=expected_snapshot_hash,
        current_policy=policy or _policy(),
    )


def test_allowed_fact_requires_all_current_grants_verified_evidence_and_catalog() -> None:
    result = _build(_payload())
    assert result.status is ExplanationStatus.COMPLETED
    assert result.mode is ExplanationMode.FACTS_ONLY
    assert [item.field for item in result.facts] == ["income"]


@pytest.mark.parametrize(
    "policy",
    [
        _policy(allowed_permission_ids=frozenset()),
        _policy(allowed_source_ids=frozenset()),
        _policy(allowed_fact_fields=frozenset()),
        _policy(allowed_profile_versions=frozenset()),
        _policy(allowed_catalog_versions=frozenset()),
    ],
)
def test_empty_or_revoked_like_allowlists_return_neutral_limited(policy: DisclosurePolicy) -> None:
    result = _build(_payload(), policy)
    assert result.status is ExplanationStatus.LIMITED
    assert result.mode is None
    assert result.facts == ()
    assert result.summary == "Объяснение сейчас недоступно"


def test_same_material_is_reevaluated_under_each_current_policy_without_cache() -> None:
    payload = _payload()
    denied = _build(payload, _policy("policy-v1", allowed_fact_fields=frozenset()))
    allowed = _build(payload, _policy("policy-v2"))
    assert denied.facts == ()
    assert allowed.facts[0].field == "income"
    assert denied != allowed


@pytest.mark.parametrize(
    "binding,value",
    [
        ("expected_decision_id", "another-decision"),
        ("expected_revision_id", "stale-revision"),
        ("expected_revision_version", 2),
        ("expected_profile_version", "profile-old"),
        ("expected_snapshot_hash", "b" * 64),
    ],
)
def test_stale_or_mismatched_bindings_raise_dedicated_error(binding: str, value: object) -> None:
    overrides: Any = {binding: value}
    with pytest.raises(UntrustedProjectionMaterial):
        _build(_payload(), **overrides)


@pytest.mark.parametrize(
    "payload", [None, [], {}, {"schema": "unknown"}, {"schema": "x", "schema_version": 1}]
)
def test_malformed_payload_raises_dedicated_error(payload: object) -> None:
    with pytest.raises(UntrustedProjectionMaterial):
        _build(payload)


def test_non_policy_argument_is_rejected() -> None:
    with pytest.raises(UntrustedProjectionMaterial, match="DisclosurePolicy"):
        _build(_payload(), cast(Any, object()))


def test_cross_decision_evidence_and_permission_or_source_mismatch_never_disclose() -> None:
    payload = _payload()
    cast(dict[str, Any], payload)["evidence"][0]["decision_id"] = "other-decision"
    with pytest.raises(UntrustedProjectionMaterial):
        _build(payload)

    for source, permission in (
        ("unapproved-source", "permission-1"),
        ("source-1", "revoked-permission"),
    ):
        filtered = _build(_payload(source=source, permission=permission))
        assert filtered.status is ExplanationStatus.LIMITED
        assert filtered.facts == ()


def test_revoked_model_compatibility_filters_model_factors() -> None:
    snapshot, evidence, catalog, compatibility = _material(with_risk=True)
    revoked = (
        ModelCompatibility(
            "model-v1",
            "profile-v1",
            "catalog-v1",
            "registry-v1",
            ModelCompatibilityState.REVOKED,
        ),
    )
    payload = serialize_typed_material(snapshot, evidence, catalog, revoked)
    result = _build(payload)
    assert result.risk_factors == ()
    assert result.status is ExplanationStatus.LIMITED
    assert result.model_status == "UNAVAILABLE"


def test_registry_version_mismatch_blocks_model_factors(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = _payload(with_risk=True)
    original_explain = core_explain

    def stale_registry_explanation(*args: object, **kwargs: object) -> object:
        result = original_explain(*args, **kwargs)  # type: ignore[arg-type]
        return replace(result, model_registry_version="registry-stale")

    monkeypatch.setattr(cast(Any, client_projection_module), "explain", stale_registry_explanation)
    result = _build(payload)
    assert result.risk_factors == ()
    assert result.mode is ExplanationMode.FACTS_ONLY


def test_bridge_delegates_projection_to_core_without_manual_dto_mapping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original_project = core_project_client
    calls: list[tuple[object, ...]] = []

    def tracked_project(*args: object, **kwargs: object) -> ClientProjection:
        calls.append(args)
        return original_project(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(cast(Any, client_projection_module), "project_client", tracked_project)
    result = _build(_payload())
    assert len(calls) == 1
    assert calls[0][1]  # typed evidence is passed to Core
    assert result.facts[0].field == "income"


@pytest.mark.parametrize("tamper", ["unsafe_text", "catalog_text", "evidence"])
def test_core_projection_refilters_safe_text_catalog_and_evidence(
    monkeypatch: pytest.MonkeyPatch, tamper: str
) -> None:
    original_explain = core_explain

    def tampered_explanation(*args: object, **kwargs: object) -> object:
        result = original_explain(*args, **kwargs)  # type: ignore[arg-type]
        fact = result.facts[0]
        if tamper == "unsafe_text":
            fact = replace(fact, explanation="Гарантируем одобрение")
        elif tamper == "catalog_text":
            fact = replace(fact, title="Подменённый заголовок")
        else:
            fact = replace(fact, evidence_refs=("missing-evidence",))
        return replace(result, facts=(fact,))

    monkeypatch.setattr(cast(Any, client_projection_module), "explain", tampered_explanation)
    projection = _build(_payload())
    assert projection.facts == ()
    assert projection.mode is None
    assert projection.summary == "Объяснение сейчас недоступно"


def test_core_verification_failure_is_wrapped_and_never_returns_projection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original_verify = core_explanations.verify

    def reject_projection(*args: object, **kwargs: object) -> core_explanations.VerificationReport:
        return core_explanations.VerificationReport(
            valid=False,
            issues=(
                core_explanations.VerificationIssue("fact-1", "SYNTHETIC_VERIFICATION_FAILURE"),
            ),
        )

    monkeypatch.setattr(core_explanations, "verify", reject_projection)
    with pytest.raises(UntrustedProjectionMaterial, match="untrusted or incompatible"):
        _build(_payload())
    monkeypatch.setattr(core_explanations, "verify", original_verify)


def test_no_missing_or_raw_material_is_promoted_to_verified_facts() -> None:
    snapshot, evidence, catalog, compatibility = _material()
    empty_snapshot = DecisionSnapshot(
        DECISION,
        REVISION,
        1,
        NOW,
        HASH,
        (),
        profile_version="profile-v1",
        policy_version="policy-at-decision",
        catalog_version="catalog-v1",
    )
    payload = serialize_typed_material(empty_snapshot, evidence, catalog, compatibility)
    assert _build(payload).facts == ()


def test_codec_payload_is_not_itself_provenance_or_approval() -> None:
    assert "does not establish provenance or" in (
        __import__(
            "creditshield.adapters.persistence.typed_projection_codec", fromlist=["__doc__"]
        ).__doc__
        or ""
    )
    assert "not evidence persistence" in (
        __import__(
            "creditshield.adapters.persistence.client_projection", fromlist=["__doc__"]
        ).__doc__
        or ""
    )
