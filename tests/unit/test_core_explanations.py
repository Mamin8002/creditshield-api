from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from creditshield.core.explanations import (
    NEUTRAL_UNAVAILABLE,
    UNKNOWN_OFFICIAL_REASON,
    DisclosurePolicy,
    ExplanationMode,
    ExplanationStatus,
    explain,
    project_client,
    verify,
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

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)


def _fact(
    *, field: str = "RevolvingUtilizationOfUnsecuredLines", value: Decimal | None = Decimal("0.94")
) -> VerifiedFact:
    return VerifiedFact(
        assertion_id="fact-utilization",
        field=field,
        value=value,
        unit="percent" if field == "RevolvingUtilizationOfUnsecuredLines" else None,
        title="Использование лимита",
        explanation="По переданным данным использовано",
        evidence_refs=("e-fact",),
    )


def _evidence(
    evidence_id: str = "e-fact",
    *,
    fields: tuple[str, ...] = ("RevolvingUtilizationOfUnsecuredLines",),
    permission: str = "permission-facts",
    source: str = "bank-source",
    version: str = "source-v1",
    status: EvidenceStatus = EvidenceStatus.VERIFIED,
    decision_id: str = "decision-1",
) -> EvidenceRecord:
    return EvidenceRecord(
        evidence_id=evidence_id,
        decision_id=decision_id,
        source_id=source,
        field_refs=fields,
        observed_at=NOW,
        rule_or_formula="bank-snapshot-v1",
        version=version,
        permission_id=permission,
        status=status,
    )


def _policy(**changes: object) -> DisclosurePolicy:
    values: dict[str, object] = {
        "version": "policy-v2",
        "allowed_permission_ids": frozenset(
            {"permission-facts", "permission-reason", "permission-model"}
        ),
        "allowed_source_ids": frozenset({"bank-source", "reason-source", "model-source"}),
        "allowed_fact_fields": frozenset({"RevolvingUtilizationOfUnsecuredLines"}),
        "allowed_reason_codes": frozenset({"BANK_CODE_1"}),
        "allowed_risk_codes": frozenset({"UTILIZATION_RISK"}),
        "allowed_model_versions": frozenset({"risk-model-v1"}),
        "allowed_profile_versions": frozenset({"profile-v1"}),
        "allowed_catalog_versions": frozenset({"bank-catalog-v1"}),
        "allowed_recommendation_codes": frozenset({"REVIEW_PAYMENT_HISTORY"}),
        "allow_official_reasons": True,
        "allow_model_factors": True,
        "editable_scenario_fields": frozenset({"RevolvingUtilizationOfUnsecuredLines"}),
    }
    values.update(changes)
    return DisclosurePolicy(**values)  # type: ignore[arg-type]


def _snapshot(
    *,
    facts: tuple[VerifiedFact, ...] | None = None,
    reasons: tuple[OfficialBankReason, ...] = (),
    risk: tuple[ModelRiskFactor, ...] = (),
    recommendations: tuple[Recommendation, ...] = (),
    availability: ModelAvailability = ModelAvailability.NOT_EXPECTED,
) -> DecisionSnapshot:
    return DecisionSnapshot(
        decision_id="decision-1",
        revision_id="revision-1",
        revision_version=1,
        decision_at=NOW,
        snapshot_hash="a" * 64,
        facts=(_fact(),) if facts is None else facts,
        official_reasons=reasons,
        risk_factors=risk,
        recommendations=recommendations,
        model_availability=availability,
        model_version=(
            "risk-model-v1"
            if availability in {ModelAvailability.AVAILABLE, ModelAvailability.REVOKED}
            else None
        ),
        profile_version="profile-v1",
        policy_version="policy-at-decision-v1",
        catalog_version="bank-catalog-v1",
    )


def _reason() -> OfficialBankReason:
    return OfficialBankReason(
        assertion_id="reason-1",
        code="BANK_CODE_1",
        title="Подтверждённое основание банка",
        explanation="Банк указал это основание.",
        catalog_version="bank-catalog-v1",
        evidence_refs=("e-reason",),
    )


def _recommendation(*, related_reason_id: str | None = "reason-1") -> Recommendation:
    return Recommendation(
        assertion_id="recommendation-1",
        code="REVIEW_PAYMENT_HISTORY",
        title="Проверьте сведения о платежах",
        explanation="Сверьте переданные сведения о платежах с документами банка.",
        catalog_version="bank-catalog-v1",
        related_factor_id=None,
        related_reason_id=related_reason_id,
        evidence_refs=("e-recommendation",),
    )


def _risk() -> ModelRiskFactor:
    return ModelRiskFactor(
        assertion_id="risk-1",
        code="UTILIZATION_RISK",
        direction=RiskDirection.INCREASES_RISK,
        title="Использование лимита",
        explanation="Этот показатель повысил оценку риска в модели CreditShield.",
        model_version="risk-model-v1",
        output_scale="raw_log_odds",
        contribution=Decimal("0.25"),
        fact_refs=("fact-utilization",),
        evidence_refs=("e-model",),
        stability_verified=True,
    )


def _compatibility(
    *,
    model_version: str = "risk-model-v1",
    profile_version: str = "profile-v1",
    catalog_version: str = "bank-catalog-v1",
    registry_version: str = "model-registry-v1",
    state: ModelCompatibilityState = ModelCompatibilityState.ACTIVE,
) -> ModelCompatibility:
    return ModelCompatibility(
        model_version=model_version,
        profile_version=profile_version,
        catalog_version=catalog_version,
        registry_version=registry_version,
        state=state,
    )


def _all_evidence() -> tuple[EvidenceRecord, ...]:
    return (
        _evidence(),
        _evidence(
            "e-reason",
            fields=("official_reason_code",),
            permission="permission-reason",
            source="reason-source",
            version="bank-catalog-v1",
        ),
        _evidence(
            "e-model",
            fields=("model_contribution",),
            permission="permission-model",
            source="model-source",
            version="risk-model-v1",
        ),
        _evidence(
            "e-recommendation",
            fields=("recommendation_rule",),
            permission="permission-reason",
            source="reason-source",
            version="bank-catalog-v1",
        ),
    )


def _catalog(*extra: CatalogEntry) -> ExplanationCatalog:
    entries = [
        CatalogEntry(
            "fact:RevolvingUtilizationOfUnsecuredLines",
            "Использование лимита",
            "По переданным данным использовано",
        ),
        CatalogEntry(
            "reason:BANK_CODE_1",
            "Подтверждённое основание банка",
            "Банк указал это основание.",
        ),
        CatalogEntry(
            "risk:UTILIZATION_RISK",
            "Использование лимита",
            "Этот показатель повысил оценку риска в модели CreditShield.",
        ),
        CatalogEntry(
            "recommendation:REVIEW_PAYMENT_HISTORY",
            "Проверьте сведения о платежах",
            "Сверьте переданные сведения о платежах с документами банка.",
        ),
        *(
            CatalogEntry(
                f"risk:RISK_{index}",
                "Использование лимита",
                "Этот показатель повысил оценку риска в модели CreditShield.",
            )
            for index in range(4)
        ),
        CatalogEntry(
            "risk:RISK_ZERO",
            "Использование лимита",
            "Этот показатель повысил оценку риска в модели CreditShield.",
        ),
        *extra,
    ]
    return ExplanationCatalog(version="bank-catalog-v1", entries=tuple(entries))


def _explain(
    snapshot: DecisionSnapshot,
    policy: DisclosurePolicy,
    evidence: tuple[EvidenceRecord, ...],
    catalog: ExplanationCatalog | None = None,
    model_registry: tuple[ModelCompatibility, ...] | None = None,
):
    registry = model_registry
    if registry is None:
        registry = (
            (
                ModelCompatibility(
                    model_version=snapshot.model_version,
                    profile_version=snapshot.profile_version,
                    catalog_version=snapshot.catalog_version,
                    registry_version="model-registry-v1",
                    state=ModelCompatibilityState.ACTIVE,
                ),
            )
            if snapshot.model_version is not None
            else ()
        )
    return explain(snapshot, policy, catalog or _catalog(), evidence, registry)


def _verify(
    result: object,
    evidence: tuple[EvidenceRecord, ...],
    policy: DisclosurePolicy,
    catalog: ExplanationCatalog | None = None,
    model_registry: tuple[ModelCompatibility, ...] | None = None,
):
    registry = model_registry
    if registry is None:
        registry = (
            (
                ModelCompatibility(
                    model_version=result.model_version,
                    profile_version=result.profile_version,
                    catalog_version=result.catalog_version,
                    registry_version=result.model_registry_version or "model-registry-v1",
                    state=ModelCompatibilityState.ACTIVE,
                ),
            )
            if result.model_version is not None
            else ()
        )
    return verify(result, evidence, policy, catalog or _catalog(), registry)


def test_facts_only_explains_94_percent_without_inventing_bank_reason() -> None:
    result = _explain(
        _snapshot(),
        _policy(allow_official_reasons=False, allow_model_factors=False),
        _all_evidence(),
    )

    assert result.mode is ExplanationMode.FACTS_ONLY
    assert result.status is ExplanationStatus.COMPLETED
    assert result.official_reason_status == "UNAVAILABLE"
    assert result.official_reasons == ()
    assert result.risk_factors == ()
    assert "94%" in result.summary
    assert UNKNOWN_OFFICIAL_REASON in result.summary
    assert "вероятность отказа" not in result.summary
    assert result.bank_decision_simulation_available is False


def test_no_permitted_assertions_returns_neutral_limited_projection() -> None:
    closed_policy = DisclosurePolicy(version="closed")
    result = _explain(
        _snapshot(),
        closed_policy,
        _all_evidence(),
    )

    assert result.mode is None
    assert result.status is ExplanationStatus.LIMITED
    assert result.summary == NEUTRAL_UNAVAILABLE
    assert result.facts == result.official_reasons == result.risk_factors == ()
    projection = project_client(result, _all_evidence(), closed_policy, _catalog())
    assert projection.status is ExplanationStatus.LIMITED
    assert projection.mode is None
    assert projection.summary == NEUTRAL_UNAVAILABLE

    forged_capability = replace(result, risk_simulation_available=True)
    with pytest.raises(ValueError, match="failed internal verification"):
        project_client(forged_capability, _all_evidence(), closed_policy, _catalog())


def test_unapproved_profile_or_catalog_version_closes_all_client_claims() -> None:
    snapshot = _snapshot()
    profile_closed = _explain(
        snapshot,
        _policy(allowed_profile_versions=frozenset()),
        _all_evidence(),
    )
    catalog_closed = _explain(
        snapshot,
        _policy(allowed_catalog_versions=frozenset()),
        _all_evidence(),
    )
    assert profile_closed.mode is None
    assert catalog_closed.mode is None
    assert profile_closed.summary == catalog_closed.summary == NEUTRAL_UNAVAILABLE


def test_official_reason_and_model_risk_are_separate_and_verified_mode_wins() -> None:
    snapshot = _snapshot(
        reasons=(_reason(),),
        risk=(_risk(),),
        availability=ModelAvailability.AVAILABLE,
    )
    result = _explain(snapshot, _policy(), _all_evidence())

    assert result.mode is ExplanationMode.VERIFIED
    assert [item.code for item in result.official_reasons] == ["BANK_CODE_1"]
    assert [item.code for item in result.risk_factors] == ["UTILIZATION_RISK"]
    assert result.official_reasons[0].assertion_id != result.risk_factors[0].assertion_id
    assert result.model_version == "risk-model-v1"
    assert result.model_applicability.value == "APPLICABLE"
    assert _verify(result, _all_evidence(), _policy()).valid


def test_model_only_projection_is_independent_and_requires_stability_and_model_grant() -> None:
    snapshot = _snapshot(risk=(_risk(),), availability=ModelAvailability.AVAILABLE)
    result = _explain(snapshot, _policy(allow_official_reasons=False), _all_evidence())
    assert result.mode is ExplanationMode.INDEPENDENT
    assert result.official_reasons == ()
    assert len(result.risk_factors) == 1

    unstable = replace(_risk(), stability_verified=False)
    suppressed = _explain(
        _snapshot(risk=(unstable,), availability=ModelAvailability.AVAILABLE),
        _policy(allow_official_reasons=False),
        _all_evidence(),
    )
    assert suppressed.mode is ExplanationMode.FACTS_ONLY
    assert suppressed.risk_factors == ()


@pytest.mark.parametrize(
    "status", [EvidenceStatus.INSUFFICIENT, EvidenceStatus.CONFLICT, EvidenceStatus.STALE]
)
def test_non_verified_evidence_is_never_disclosed(status: EvidenceStatus) -> None:
    result = _explain(_snapshot(), _policy(), (_evidence(status=status),))
    assert result.mode is None
    assert result.summary == NEUTRAL_UNAVAILABLE


def test_revoked_permission_filters_old_assertion_on_every_new_projection() -> None:
    snapshot = _snapshot()
    before = _explain(snapshot, _policy(), _all_evidence())
    after = _explain(
        snapshot,
        _policy(allowed_permission_ids=frozenset({"permission-reason", "permission-model"})),
        _all_evidence(),
    )
    assert before.facts
    assert after.facts == ()
    assert after.mode is None
    assert after.summary == NEUTRAL_UNAVAILABLE


def test_wrong_decision_source_or_field_binding_suppresses_fact() -> None:
    for evidence in (
        _evidence(decision_id="another-decision"),
        _evidence(source="untrusted-source"),
        _evidence(fields=("DebtRatio",)),
    ):
        result = _explain(_snapshot(), _policy(), (evidence,))
        assert result.facts == ()
        assert result.mode is None


def test_fact_evidence_observed_after_decision_is_not_a_fact_at_decision_time() -> None:
    future = replace(_evidence(), observed_at=NOW.replace(day=15))
    result = _explain(_snapshot(), _policy(), (future,))
    assert result.facts == ()
    assert result.mode is None
    assert result.review_required is True


def test_unknown_official_reason_code_is_not_fuzzy_mapped() -> None:
    unknown = replace(_reason(), code="BANK_CODE_TYPO")
    result = _explain(_snapshot(reasons=(unknown,)), _policy(), _all_evidence())
    assert result.official_reasons == ()
    assert result.mode is ExplanationMode.FACTS_ONLY
    assert result.review_required is True


def test_recommendation_requires_approved_catalog_and_visible_official_reason_reference() -> None:
    snapshot = _snapshot(reasons=(_reason(),), recommendations=(_recommendation(),))
    result = _explain(snapshot, _policy(), _all_evidence())
    assert result.mode is ExplanationMode.VERIFIED
    assert len(result.recommendations) == 1
    assert _verify(result, _all_evidence(), _policy()).valid

    hidden_reason = _explain(
        snapshot,
        _policy(allow_official_reasons=False),
        _all_evidence(),
    )
    assert hidden_reason.official_reasons == ()
    assert hidden_reason.recommendations == ()


def test_recommendation_with_missing_related_assertion_fails_closed() -> None:
    snapshot = _snapshot(
        reasons=(_reason(),),
        recommendations=(_recommendation(related_reason_id="unknown-reason"),),
    )
    result = _explain(snapshot, _policy(), _all_evidence())
    assert result.recommendations == ()
    assert result.review_required is True


def test_client_projection_strips_evidence_contributions_hashes_and_internal_review_state() -> None:
    snapshot = _snapshot(
        reasons=(_reason(),),
        risk=(_risk(),),
        recommendations=(_recommendation(),),
        availability=ModelAvailability.AVAILABLE,
    )
    result = _explain(snapshot, _policy(), _all_evidence())
    projection = project_client(
        result,
        _all_evidence(),
        _policy(),
        _catalog(),
        (
            ModelCompatibility(
                "risk-model-v1",
                "profile-v1",
                "bank-catalog-v1",
                "model-registry-v1",
                ModelCompatibilityState.ACTIVE,
            ),
        ),
    )

    assert projection.risk_factors[0].fact_refs == ("RevolvingUtilizationOfUnsecuredLines",)
    assert not hasattr(projection.risk_factors[0], "contribution")
    assert not hasattr(projection.risk_factors[0], "evidence_refs")
    assert not hasattr(projection.facts[0], "evidence_refs")
    assert projection.recommendations[0].related_reason == "BANK_CODE_1"
    assert projection.official_reasons[0].evidence_refs == ("e-reason",)
    assert not hasattr(projection, "review_required")
    assert not hasattr(projection, "snapshot_hash")
    assert not hasattr(projection, "model_version")


def test_client_projection_rechecks_current_policy_at_serialization_time() -> None:
    result = _explain(_snapshot(), _policy(), _all_evidence())
    revoked_policy = _policy(
        allowed_permission_ids=frozenset({"permission-reason", "permission-model"})
    )
    projection = project_client(result, _all_evidence(), revoked_policy, _catalog())

    assert result.facts  # The immutable historical result is retained.
    assert projection.status is ExplanationStatus.LIMITED
    assert projection.mode is None
    assert projection.facts == ()
    assert projection.summary == NEUTRAL_UNAVAILABLE


def test_client_projection_retains_unrelated_fact_after_one_permission_is_revoked() -> None:
    utilization = _fact()
    debt_ratio = replace(
        _fact(field="DebtRatio", value=Decimal("0.5")),
        assertion_id="fact-debt-ratio",
        title="Долговая нагрузка",
        explanation="По переданным данным значение долговой нагрузки",
        evidence_refs=("e-debt-ratio",),
    )
    evidence = (
        *_all_evidence(),
        _evidence(
            "e-debt-ratio",
            fields=("DebtRatio",),
            permission="permission-debt-ratio",
        ),
    )
    catalog = _catalog(
        CatalogEntry(
            "fact:DebtRatio", "Долговая нагрузка", "По переданным данным значение долговой нагрузки"
        )
    )
    policy = _policy(
        allowed_permission_ids=frozenset(
            {"permission-facts", "permission-debt-ratio", "permission-reason", "permission-model"}
        ),
        allowed_fact_fields=frozenset({"RevolvingUtilizationOfUnsecuredLines", "DebtRatio"}),
    )
    result = _explain(_snapshot(facts=(utilization, debt_ratio)), policy, evidence, catalog)
    current_policy = replace(
        policy,
        version="policy-v3",
        allowed_permission_ids=frozenset(
            {"permission-debt-ratio", "permission-reason", "permission-model"}
        ),
    )

    projection = project_client(result, evidence, current_policy, catalog)

    assert tuple(item.field for item in projection.facts) == ("DebtRatio",)
    assert "Точная причина отказа неизвестна" in projection.summary


def test_hidden_and_absent_official_reason_have_identical_client_projection() -> None:
    with_reason = _snapshot(reasons=(_reason(),))
    without_reason = _snapshot()
    hidden_policy = _policy(allow_official_reasons=False)
    with_reason_result = _explain(with_reason, hidden_policy, _all_evidence())
    without_reason_result = _explain(without_reason, hidden_policy, _all_evidence())

    with_reason_projection = project_client(
        with_reason_result, _all_evidence(), hidden_policy, _catalog()
    )
    without_reason_projection = project_client(
        without_reason_result, _all_evidence(), hidden_policy, _catalog()
    )

    assert with_reason_projection == without_reason_projection


def test_unsafe_approval_or_decline_claim_text_is_suppressed() -> None:
    unsafe = replace(_fact(), explanation="Это гарантирует одобрение.")
    unsafe_catalog = ExplanationCatalog(
        version="bank-catalog-v1",
        entries=(
            CatalogEntry(
                "fact:RevolvingUtilizationOfUnsecuredLines",
                unsafe.title,
                unsafe.explanation,
            ),
        ),
    )
    result = _explain(_snapshot(facts=(unsafe,)), _policy(), _all_evidence(), unsafe_catalog)
    assert result.mode is None
    assert result.summary == NEUTRAL_UNAVAILABLE


def test_expected_but_unavailable_or_revoked_model_marks_partial_result() -> None:
    for availability in (ModelAvailability.UNAVAILABLE, ModelAvailability.REVOKED):
        result = _explain(_snapshot(availability=availability), _policy(), _all_evidence())
        assert result.mode is ExplanationMode.FACTS_ONLY
        assert result.status is ExplanationStatus.LIMITED
        assert "Оценка модели сейчас недоступна." in result.summary


def test_revoked_model_factors_are_removed_from_current_projection() -> None:
    snapshot = _snapshot(risk=(_risk(),), availability=ModelAvailability.REVOKED)
    result = _explain(snapshot, _policy(allow_official_reasons=False), _all_evidence())
    assert result.mode is ExplanationMode.FACTS_ONLY
    assert result.risk_factors == ()
    assert result.model_status == "UNAVAILABLE"
    assert result.status is ExplanationStatus.LIMITED
    assert result.review_required is True


def test_model_factor_from_different_model_version_is_never_projected() -> None:
    factor = replace(_risk(), model_version="risk-model-v2")
    evidence = (
        _evidence(),
        _evidence(
            "e-model",
            fields=("model_contribution",),
            permission="permission-model",
            source="model-source",
            version="risk-model-v2",
        ),
    )
    policy = _policy(
        allow_official_reasons=False,
        allowed_model_versions=frozenset({"risk-model-v1", "risk-model-v2"}),
    )
    result = _explain(
        _snapshot(risk=(factor,), availability=ModelAvailability.AVAILABLE),
        policy,
        evidence,
    )
    assert result.risk_factors == ()
    assert result.mode is ExplanationMode.FACTS_ONLY
    assert result.review_required is True


def test_model_factor_requires_an_exact_active_model_profile_catalog_registry_entry() -> None:
    snapshot = _snapshot(risk=(_risk(),), availability=ModelAvailability.AVAILABLE)
    missing = _explain(
        snapshot, _policy(allow_official_reasons=False), _all_evidence(), model_registry=()
    )
    incompatible = _explain(
        snapshot,
        _policy(allow_official_reasons=False),
        _all_evidence(),
        model_registry=(_compatibility(profile_version="profile-v2"),),
    )

    for result in (missing, incompatible):
        assert result.mode is ExplanationMode.FACTS_ONLY
        assert result.risk_factors == ()
        assert result.model_version is None
        assert result.model_registry_version is None
        assert result.review_required is True


def test_shadow_model_never_changes_client_projection_or_review_state() -> None:
    policy = _policy(allow_official_reasons=False)
    model_recommendation = replace(
        _recommendation(), related_factor_id="risk-1", related_reason_id=None
    )
    snapshot_with_shadow = _snapshot(
        risk=(_risk(),),
        recommendations=(model_recommendation,),
        availability=ModelAvailability.AVAILABLE,
    )
    snapshot_without_model = _snapshot()
    shadow = _explain(
        snapshot_with_shadow,
        policy,
        _all_evidence(),
        model_registry=(_compatibility(state=ModelCompatibilityState.SHADOW),),
    )
    baseline = _explain(snapshot_without_model, policy, _all_evidence())

    shadow_projection = project_client(shadow, _all_evidence(), policy, _catalog())
    baseline_projection = project_client(baseline, _all_evidence(), policy, _catalog())

    assert shadow_projection == baseline_projection
    assert shadow.review_required == baseline.review_required is False
    assert shadow.risk_factors == ()
    assert shadow.recommendations == ()


def test_revoked_model_registry_entry_degrades_and_removes_old_model_factors() -> None:
    snapshot = _snapshot(risk=(_risk(),), availability=ModelAvailability.AVAILABLE)
    result = _explain(
        snapshot,
        _policy(allow_official_reasons=False),
        _all_evidence(),
        model_registry=(_compatibility(state=ModelCompatibilityState.REVOKED),),
    )

    assert result.mode is ExplanationMode.FACTS_ONLY
    assert result.status is ExplanationStatus.LIMITED
    assert result.model_status == "UNAVAILABLE"
    assert result.risk_factors == ()
    assert result.review_required is True


def test_model_result_is_bound_to_the_exact_compatibility_registry_version() -> None:
    snapshot = _snapshot(risk=(_risk(),), availability=ModelAvailability.AVAILABLE)
    result = _explain(snapshot, _policy(allow_official_reasons=False), _all_evidence())
    changed_registry = (_compatibility(registry_version="model-registry-v2"),)

    report = _verify(
        result,
        _all_evidence(),
        _policy(allow_official_reasons=False),
        model_registry=changed_registry,
    )
    current_projection = project_client(
        result,
        _all_evidence(),
        _policy(allow_official_reasons=False),
        _catalog(),
        changed_registry,
    )

    assert "MODEL_REGISTRY_VERSION_MISMATCH" in {item.code for item in report.issues}
    assert current_projection.mode is ExplanationMode.FACTS_ONLY
    assert current_projection.risk_factors == ()


def test_model_registry_rejects_duplicate_compatibility_keys() -> None:
    snapshot = _snapshot(risk=(_risk(),), availability=ModelAvailability.AVAILABLE)
    entry = _compatibility()
    with pytest.raises(ValueError, match="unique model/profile/catalog keys"):
        _explain(
            snapshot,
            _policy(),
            _all_evidence(),
            model_registry=(entry, entry),
        )


def test_explanation_rejects_duplicate_risk_group_codes() -> None:
    second_factor = replace(_risk(), assertion_id="risk-second", code="RISK_0")
    result = _explain(
        _snapshot(risk=(_risk(), second_factor), availability=ModelAvailability.AVAILABLE),
        _policy(
            allow_official_reasons=False,
            allowed_risk_codes=frozenset({"UTILIZATION_RISK", "RISK_0"}),
        ),
        _all_evidence(),
    )

    with pytest.raises(ValueError, match="risk factor group codes must be unique"):
        replace(
            result,
            risk_factors=(
                result.risk_factors[0],
                replace(result.risk_factors[1], code=result.risk_factors[0].code),
            ),
        )


@pytest.mark.parametrize("value", [Decimal("1.01"), Decimal("50708")])
def test_extreme_ratio_is_suppressed_without_profile_specific_raw_ratio_approval(
    value: Decimal,
) -> None:
    fact = replace(_fact(), value=value)
    result = _explain(_snapshot(facts=(fact,)), _policy(), _all_evidence())
    assert result.facts == ()
    assert result.mode is None
    assert result.summary == NEUTRAL_UNAVAILABLE
    assert result.review_required is True


def test_approved_raw_ratio_range_never_renders_extreme_ratio_as_percent() -> None:
    fact = replace(_fact(), value=Decimal("50708"))
    policy = _policy(
        max_raw_ratio_by_field=(("RevolvingUtilizationOfUnsecuredLines", Decimal("50708")),)
    )
    result = _explain(_snapshot(facts=(fact,)), policy, _all_evidence())
    assert result.mode is ExplanationMode.FACTS_ONLY
    assert "50708 (исходный коэффициент)" in result.summary
    assert "5070800%" not in result.summary


def test_raw_ratio_above_approved_profile_limit_is_suppressed() -> None:
    fact = replace(_fact(), value=Decimal("50709"))
    policy = _policy(
        max_raw_ratio_by_field=(("RevolvingUtilizationOfUnsecuredLines", Decimal("50708")),)
    )
    result = _explain(_snapshot(facts=(fact,)), policy, _all_evidence())
    assert result.facts == ()
    assert result.mode is None


def test_only_three_positive_stable_risk_groups_are_returned_in_deterministic_order() -> None:
    factors = tuple(
        replace(
            _risk(), assertion_id=f"risk-{index}", code=f"RISK_{index}", contribution=Decimal(value)
        )
        for index, value in enumerate(("0.1", "0.5", "0.3", "0.8"))
    )
    evidence = (*_all_evidence(),)
    result = _explain(
        _snapshot(risk=factors, availability=ModelAvailability.AVAILABLE),
        _policy(
            allow_official_reasons=False,
            allowed_risk_codes=frozenset({"RISK_0", "RISK_1", "RISK_2", "RISK_3"}),
        ),
        evidence,
    )
    assert [item.contribution for item in result.risk_factors] == [
        Decimal("0.8"),
        Decimal("0.5"),
        Decimal("0.3"),
    ]


def test_nonpositive_or_decreasing_risk_contributions_are_not_client_factors() -> None:
    factors = (
        replace(_risk(), direction=RiskDirection.DECREASES_RISK, contribution=Decimal("-0.2")),
        replace(
            _risk(),
            assertion_id="risk-zero",
            code="RISK_ZERO",
            direction=RiskDirection.NEUTRAL,
            contribution=Decimal("0"),
        ),
    )
    result = _explain(
        _snapshot(risk=factors, availability=ModelAvailability.AVAILABLE),
        _policy(
            allow_official_reasons=False,
            allowed_risk_codes=frozenset({"UTILIZATION_RISK", "RISK_ZERO"}),
        ),
        _all_evidence(),
    )
    assert result.risk_factors == ()
    assert result.mode is ExplanationMode.FACTS_ONLY


def test_age_and_dependents_are_never_presented_as_negative_risk_factors() -> None:
    age_fact = VerifiedFact(
        assertion_id="fact-age",
        field="age",
        value=34,
        unit="years",
        title="Возраст",
        explanation="Возраст на момент решения",
        evidence_refs=("e-age",),
    )
    factor = replace(_risk(), fact_refs=("fact-age", "fact-utilization"))
    evidence = (*_all_evidence(), _evidence("e-age", fields=("age",)))
    catalog = _catalog(CatalogEntry("fact:age", "Возраст", "Возраст на момент решения"))
    policy = _policy(
        allow_official_reasons=False,
        allowed_fact_fields=frozenset({"age", "RevolvingUtilizationOfUnsecuredLines"}),
    )
    result = _explain(
        _snapshot(
            facts=(age_fact, _fact()), risk=(factor,), availability=ModelAvailability.AVAILABLE
        ),
        policy,
        evidence,
        catalog,
    )
    assert len(result.facts) == 2
    assert result.risk_factors == ()
    assert result.mode is ExplanationMode.FACTS_ONLY


def test_verify_rejects_stale_policy_and_tampered_disclosure() -> None:
    result = _explain(_snapshot(), _policy(), _all_evidence())
    stale = _verify(result, _all_evidence(), _policy(version="policy-v3"))
    assert not stale.valid
    assert "POLICY_VERSION_MISMATCH" in {item.code for item in stale.issues}

    revoked = _verify(
        result,
        _all_evidence(),
        _policy(allowed_permission_ids=frozenset({"permission-model", "permission-reason"})),
    )
    assert not revoked.valid
    assert "EVIDENCE_OR_PERMISSION_INVALID" in {item.code for item in revoked.issues}


def test_verify_rejects_forged_summary_not_reconstructable_from_assertions() -> None:
    result = _explain(_snapshot(), _policy(), _all_evidence())
    forged = replace(result, summary="Банк отказал из-за скрытого фактора.")
    report = _verify(forged, _all_evidence(), _policy())
    assert not report.valid
    assert "SUMMARY_ASSERTION_MISMATCH" in {item.code for item in report.issues}


def test_verify_rejects_cross_decision_evidence_and_unstable_model_factor() -> None:
    risk = replace(_risk(), stability_verified=False)
    snapshot = _snapshot(risk=(risk,), availability=ModelAvailability.AVAILABLE)
    result = _explain(snapshot, _policy(allow_official_reasons=False), _all_evidence())
    assert _verify(result, _all_evidence(), _policy(allow_official_reasons=False)).valid

    manually_added = replace(result, risk_factors=(risk,), mode=ExplanationMode.INDEPENDENT)
    report = _verify(manually_added, _all_evidence(), _policy(allow_official_reasons=False))
    assert not report.valid
    assert "MODEL_FACTOR_NOT_ALLOWED" in {item.code for item in report.issues}


def test_duplicate_evidence_ids_are_rejected() -> None:
    with pytest.raises(ValueError, match="evidence IDs must be unique"):
        _explain(_snapshot(), _policy(), (_evidence(), _evidence()))


def test_evidence_requires_aware_time_and_complete_provenance() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        replace(_evidence(), observed_at=datetime(2026, 12, 14))
    with pytest.raises(ValueError, match="permission_id"):
        replace(_evidence(), permission_id=" ")


def test_snapshot_requires_timezone_aware_decision_time() -> None:
    with pytest.raises(ValueError, match="decision_at must be timezone-aware"):
        replace(_snapshot(), decision_at=datetime(2026, 12, 14))


def test_missing_bank_decision_time_never_discloses_even_verified_evidence() -> None:
    snapshot = replace(_snapshot(), decision_at=None)

    result = _explain(snapshot, _policy(), _all_evidence())

    assert result.status is ExplanationStatus.LIMITED
    assert result.mode is None
    assert result.facts == ()
    assert result.official_reasons == ()
    assert result.official_reason_status == "UNAVAILABLE"
    assert result.summary == NEUTRAL_UNAVAILABLE
    assert verify(result, _all_evidence(), _policy(), _catalog()).valid


def test_snapshot_requires_sha256_digest_and_raw_model_contribution_scale() -> None:
    with pytest.raises(ValueError, match="lowercase SHA-256"):
        replace(_snapshot(), snapshot_hash="not-a-digest")
    with pytest.raises(ValueError, match="uncalibrated raw output scale"):
        replace(_risk(), output_scale="calibrated_probability")


def test_snapshot_rejects_model_factors_without_available_pinned_model() -> None:
    with pytest.raises(ValueError, match="available model"):
        _snapshot(risk=(_risk(),), availability=ModelAvailability.NOT_EXPECTED)


@given(st.decimals(min_value="0", max_value="1", allow_nan=False, allow_infinity=False, places=4))
def test_utilization_fact_renderer_is_deterministic_for_decimal_values(value: Decimal) -> None:
    fact = replace(_fact(), value=value)
    snapshot = _snapshot(facts=(fact,))
    first = _explain(
        snapshot, _policy(allow_official_reasons=False, allow_model_factors=False), _all_evidence()
    )
    second = _explain(
        snapshot, _policy(allow_official_reasons=False, allow_model_factors=False), _all_evidence()
    )
    assert first == second
    expected = format((value * 100).normalize(), "f")
    if "." in expected:
        expected = expected.rstrip("0").rstrip(".")
    assert f"{expected}%" in first.summary
