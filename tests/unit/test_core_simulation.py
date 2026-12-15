from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from creditshield.core.explanations import DisclosurePolicy
from creditshield.core.simulation import (
    SCENARIO_UNSUPPORTED,
    ScenarioChanges,
    simulate,
)
from creditshield.domain.explanations import (
    DecisionSnapshot,
    EvidenceRecord,
    EvidenceStatus,
    ModelAvailability,
    ModelRiskFactor,
    RiskDirection,
    VerifiedFact,
)

NOW = datetime(2026, 12, 14, tzinfo=UTC)


def _fact(
    field: str = "RevolvingUtilizationOfUnsecuredLines", value: Decimal | None = Decimal("0.94")
) -> VerifiedFact:
    return VerifiedFact(
        assertion_id=f"fact-{field}",
        field=field,
        value=value,
        unit="percent" if field == "RevolvingUtilizationOfUnsecuredLines" else None,
        title="Показатель",
        explanation="Проверенное значение",
        evidence_refs=("evidence-1",),
    )


def _snapshot(*facts: VerifiedFact, risk: bool = False) -> DecisionSnapshot:
    factors: tuple[ModelRiskFactor, ...] = ()
    availability = ModelAvailability.NOT_EXPECTED
    model_version = None
    if risk:
        availability = ModelAvailability.AVAILABLE
        model_version = "model-v1"
        factors = (
            ModelRiskFactor(
                assertion_id="risk-1",
                code="RISK",
                direction=RiskDirection.INCREASES_RISK,
                title="Фактор",
                explanation="Фактор модели",
                model_version="model-v1",
                output_scale="raw_log_odds",
                contribution=Decimal("0.1"),
                fact_refs=("fact-RevolvingUtilizationOfUnsecuredLines",),
                evidence_refs=("evidence-model",),
                stability_verified=True,
            ),
        )
    return DecisionSnapshot(
        decision_id="decision-1",
        revision_id="revision-1",
        revision_version=2,
        decision_at=NOW,
        snapshot_hash="b" * 64,
        facts=facts or (_fact(),),
        risk_factors=factors,
        model_availability=availability,
        model_version=model_version,
        profile_version="profile-v1",
        policy_version="policy-v1",
        catalog_version="catalog-v1",
    )


def _policy(**changes: object) -> DisclosurePolicy:
    values: dict[str, object] = {
        "version": "policy-v1",
        "allowed_profile_versions": frozenset({"profile-v1"}),
        "allowed_permission_ids": frozenset({"permission-1"}),
        "allowed_source_ids": frozenset({"bank-source"}),
        "allowed_fact_fields": frozenset({"RevolvingUtilizationOfUnsecuredLines"}),
        "allowed_catalog_versions": frozenset({"catalog-v1"}),
        "editable_scenario_fields": frozenset({"RevolvingUtilizationOfUnsecuredLines"}),
    }
    values.update(changes)
    return DisclosurePolicy(**values)  # type: ignore[arg-type]


def _evidence(
    *,
    decision_id: str = "decision-1",
    status: EvidenceStatus = EvidenceStatus.VERIFIED,
    permission: str = "permission-1",
    observed_at: datetime = NOW,
) -> tuple[EvidenceRecord, ...]:
    return (
        EvidenceRecord(
            evidence_id="evidence-1",
            decision_id=decision_id,
            source_id="bank-source",
            field_refs=("RevolvingUtilizationOfUnsecuredLines",),
            observed_at=observed_at,
            rule_or_formula="bank-snapshot-v1",
            version="source-v1",
            permission_id=permission,
            status=status,
        ),
    )


def test_utilization_scenario_is_conditional_facts_only_and_does_not_mutate_snapshot() -> None:
    snapshot = _snapshot()
    result = simulate(
        snapshot,
        ScenarioChanges((("RevolvingUtilizationOfUnsecuredLines", Decimal("0.70")),)),
        _policy(),
        _evidence(),
    )

    assert result.supported is True
    assert result.code is None
    assert result.base_revision_version == 2
    assert result.snapshot_hash == snapshot.snapshot_hash
    assert result.profile_version == "profile-v1"
    assert result.catalog_version == "catalog-v1"
    assert result.policy_version == "policy-v1"
    assert result.original_values == (("RevolvingUtilizationOfUnsecuredLines", Decimal("0.94")),)
    assert result.hypothetical_values == (
        ("RevolvingUtilizationOfUnsecuredLines", Decimal("0.70")),
    )
    assert "94%" in result.explanation and "70%" in result.explanation
    assert "не рассчитываются" in result.explanation
    assert result.risk_prediction_available is False
    assert result.bank_decision_simulation_available is False
    assert snapshot.facts[0].value == Decimal("0.94")


@pytest.mark.parametrize(
    "changes",
    [
        (("MonthlyIncome", Decimal("90000")),),
        (("NumberOfTimes90DaysLate", 0),),
        (("age", 35),),
        (("DebtRatio", Decimal("0.5")),),
        (("RevolvingUtilizationOfUnsecuredLines", Decimal("0.7")), ("DebtRatio", Decimal("0.5"))),
    ],
)
def test_unapproved_or_dependent_changes_fail_closed(
    changes: tuple[tuple[str, Decimal | int], ...],
) -> None:
    result = simulate(_snapshot(), ScenarioChanges(changes), _policy(), _evidence())
    assert not result.supported
    assert result.code == SCENARIO_UNSUPPORTED
    assert result.changed_fields == ()
    assert result.hypothetical_values == ()


def test_scenario_requires_current_permission_and_explicit_editable_field() -> None:
    change = ScenarioChanges((("RevolvingUtilizationOfUnsecuredLines", Decimal("0.70")),))
    assert not simulate(
        _snapshot(), change, _policy(editable_scenario_fields=frozenset()), _evidence()
    ).supported
    assert not simulate(
        _snapshot(), change, _policy(allowed_fact_fields=frozenset()), _evidence()
    ).supported
    assert not simulate(
        _snapshot(), change, _policy(allowed_catalog_versions=frozenset()), _evidence()
    ).supported


def test_model_backed_scenario_is_unsupported_without_full_pinned_model_replay() -> None:
    result = simulate(
        _snapshot(risk=True),
        ScenarioChanges((("RevolvingUtilizationOfUnsecuredLines", Decimal("0.7")),)),
        _policy(),
        _evidence(),
    )
    assert not result.supported
    assert result.code == SCENARIO_UNSUPPORTED


def test_scenario_is_not_facts_only_when_a_model_is_available_but_no_factor_was_injected() -> None:
    snapshot = _snapshot()
    snapshot = replace(
        snapshot, model_availability=ModelAvailability.AVAILABLE, model_version="model-v1"
    )
    result = simulate(
        snapshot,
        ScenarioChanges((("RevolvingUtilizationOfUnsecuredLines", Decimal("0.7")),)),
        _policy(),
        _evidence(),
    )
    assert not result.supported
    assert result.code == SCENARIO_UNSUPPORTED


def test_missing_or_invalid_base_value_is_unsupported() -> None:
    for value in (None, Decimal("-0.1")):
        result = simulate(
            _snapshot(_fact(value=value)),
            ScenarioChanges((("RevolvingUtilizationOfUnsecuredLines", Decimal("0.7")),)),
            _policy(),
            _evidence(),
        )
        assert not result.supported


def test_utilization_scenario_requires_a_percent_fact_unit() -> None:
    snapshot = _snapshot(replace(_fact(), unit="ratio"))
    result = simulate(
        snapshot,
        ScenarioChanges((("RevolvingUtilizationOfUnsecuredLines", Decimal("0.70")),)),
        _policy(),
        _evidence(),
    )

    assert not result.supported
    assert result.code == SCENARIO_UNSUPPORTED


def test_scenario_rejects_negative_hypothetical_value() -> None:
    result = simulate(
        _snapshot(),
        ScenarioChanges((("RevolvingUtilizationOfUnsecuredLines", Decimal("-0.1")),)),
        _policy(),
        _evidence(),
    )
    assert not result.supported


def test_ratio_above_one_requires_profile_approval_and_is_never_rendered_as_percent() -> None:
    change = ScenarioChanges((("RevolvingUtilizationOfUnsecuredLines", Decimal("1.2")),))
    assert not simulate(_snapshot(), change, _policy(), _evidence()).supported

    policy = _policy(
        max_raw_ratio_by_field=(("RevolvingUtilizationOfUnsecuredLines", Decimal("2")),)
    )
    result = simulate(_snapshot(), change, policy, _evidence())
    assert result.supported
    assert "1.2 (исходный коэффициент)" in result.explanation
    assert "120%" not in result.explanation


def test_extreme_ratio_scenario_respects_profile_specific_maximum() -> None:
    policy = _policy(
        max_raw_ratio_by_field=(("RevolvingUtilizationOfUnsecuredLines", Decimal("50708")),)
    )
    allowed = simulate(
        _snapshot(),
        ScenarioChanges((("RevolvingUtilizationOfUnsecuredLines", Decimal("50708")),)),
        policy,
        _evidence(),
    )
    rejected = simulate(
        _snapshot(),
        ScenarioChanges((("RevolvingUtilizationOfUnsecuredLines", Decimal("50709")),)),
        policy,
        _evidence(),
    )
    assert allowed.supported
    assert "50708 (исходный коэффициент)" in allowed.explanation
    assert not rejected.supported


def test_scenario_changes_require_unique_nonempty_strict_values() -> None:
    with pytest.raises(ValueError, match="unique changed fields"):
        ScenarioChanges((("age", 20), ("age", 21)))
    with pytest.raises(ValueError, match="strict integers or Decimals"):
        ScenarioChanges((("age", True),))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="finite"):
        ScenarioChanges((("age", Decimal("NaN")),))
    with pytest.raises(ValueError, match="strict integers or Decimals"):
        ScenarioChanges((([], 20),))  # type: ignore[list-item]


def test_scenario_result_is_deterministic_for_fixed_inputs() -> None:
    snapshot = _snapshot()
    changes = ScenarioChanges((("RevolvingUtilizationOfUnsecuredLines", Decimal("0.7")),))
    assert simulate(snapshot, changes, _policy(), _evidence()) == simulate(
        snapshot, changes, _policy(), _evidence()
    )


def test_scenario_result_rejects_claims_of_prediction_and_mismatched_values() -> None:
    result = simulate(
        _snapshot(),
        ScenarioChanges((("RevolvingUtilizationOfUnsecuredLines", Decimal("0.70")),)),
        _policy(),
        _evidence(),
    )
    with pytest.raises(ValueError, match="never claim a risk prediction"):
        replace(result, risk_prediction_available=True)
    with pytest.raises(ValueError, match="one matched utilization change"):
        replace(result, changed_fields=("DebtRatio",))


def test_scenario_rejects_untyped_or_mutable_evidence_collection() -> None:
    change = ScenarioChanges((("RevolvingUtilizationOfUnsecuredLines", Decimal("0.70")),))

    with pytest.raises(ValueError, match="immutable tuple of typed records"):
        simulate(_snapshot(), change, _policy(), [])  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="immutable tuple of typed records"):
        simulate(_snapshot(), change, _policy(), (object(),))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "evidence",
    [
        (),
        _evidence(decision_id="foreign-decision"),
        _evidence(status=EvidenceStatus.CONFLICT),
        _evidence(permission="revoked-permission"),
        _evidence(observed_at=datetime(2026, 12, 15, tzinfo=UTC)),
    ],
)
def test_scenario_requires_verified_current_decision_bound_evidence(
    evidence: tuple[EvidenceRecord, ...],
) -> None:
    result = simulate(
        _snapshot(),
        ScenarioChanges((("RevolvingUtilizationOfUnsecuredLines", Decimal("0.70")),)),
        _policy(),
        evidence,
    )
    assert not result.supported
    assert result.code == SCENARIO_UNSUPPORTED
