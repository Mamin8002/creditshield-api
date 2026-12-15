import hashlib
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from creditshield.core.verification import (
    ContributionComponent,
    group_contributions,
    verify_additivity,
    verify_sha256,
)


def test_additivity_accepts_exact_signed_contribution_sum() -> None:
    result = verify_additivity(
        base_value=Decimal("-1.25"),
        contributions=(Decimal("0.75"), Decimal("-0.10"), Decimal("0.20")),
        explained_output=Decimal("-0.40"),
        tolerance=Decimal("0.000001"),
        output_scale="raw_log_odds",
    )
    assert result.valid
    assert result.contribution_sum == Decimal("0.85")
    assert result.residual == Decimal("0.00")


def test_additivity_fails_outside_tolerance_and_reports_residual() -> None:
    result = verify_additivity(
        base_value=Decimal("0.1"),
        contributions=(Decimal("0.2"),),
        explained_output=Decimal("0.31"),
        tolerance=Decimal("0.001"),
        output_scale="raw_log_odds",
    )
    assert not result.valid
    assert result.residual == Decimal("0.01")


def test_additivity_boundary_is_inclusive() -> None:
    result = verify_additivity(
        base_value=Decimal("1"),
        contributions=(Decimal("2"),),
        explained_output=Decimal("3.01"),
        tolerance=Decimal("0.01"),
        output_scale="raw_log_odds",
    )
    assert result.valid


def test_additivity_rejects_calibrated_probability_scale() -> None:
    with pytest.raises(ValueError, match="uncalibrated raw output scale"):
        verify_additivity(
            base_value=Decimal("0.2"),
            contributions=(Decimal("0.1"),),
            explained_output=Decimal("0.3"),
            tolerance=Decimal("0.001"),
            output_scale="calibrated_probability",
        )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"base_value": Decimal("NaN")},
        {"explained_output": Decimal("Infinity")},
        {"tolerance": Decimal("-0.1")},
    ],
)
def test_additivity_rejects_nonfinite_values_and_negative_tolerance(
    kwargs: dict[str, Decimal],
) -> None:
    values = {
        "base_value": Decimal("0"),
        "contributions": (),
        "explained_output": Decimal("0"),
        "tolerance": Decimal("0"),
        "output_scale": "raw_log_odds",
    }
    values.update(kwargs)
    with pytest.raises(ValueError):
        verify_additivity(**values)  # type: ignore[arg-type]


def test_grouping_preserves_sign_and_counts_each_component_once() -> None:
    components = (
        ContributionComponent("c-1", "payment_history", Decimal("0.4")),
        ContributionComponent("c-2", "payment_history", Decimal("-0.1")),
        ContributionComponent("c-3", "utilization", Decimal("0.3")),
    )
    assert group_contributions(components) == (
        ("payment_history", Decimal("0.3")),
        ("utilization", Decimal("0.3")),
    )


def test_grouping_is_independent_of_component_input_order() -> None:
    first = (
        ContributionComponent("c-1", "b", Decimal("1")),
        ContributionComponent("c-2", "a", Decimal("2")),
    )
    assert group_contributions(first) == group_contributions(tuple(reversed(first)))


def test_grouping_rejects_duplicate_component_to_prevent_double_counting() -> None:
    duplicate = ContributionComponent("same", "history", Decimal("0.5"))
    with pytest.raises(ValueError, match="exactly once"):
        group_contributions((duplicate, duplicate))


@given(
    base=st.decimals(
        min_value="-1000", max_value="1000", places=4, allow_nan=False, allow_infinity=False
    ),
    contributions=st.lists(
        st.decimals(
            min_value="-100", max_value="100", places=4, allow_nan=False, allow_infinity=False
        ),
        max_size=20,
    ),
)
def test_additivity_property_holds_for_constructed_exact_sums(
    base: Decimal, contributions: list[Decimal]
) -> None:
    output = base + sum(contributions, start=Decimal(0))
    result = verify_additivity(
        base_value=base,
        contributions=tuple(contributions),
        explained_output=output,
        tolerance=Decimal(0),
        output_scale="raw_log_odds",
    )
    assert result.valid
    assert result.residual == 0


@given(
    values=st.lists(
        st.decimals(
            min_value="-100", max_value="100", places=3, allow_nan=False, allow_infinity=False
        ),
        min_size=1,
        max_size=30,
    )
)
def test_grouping_property_preserves_total_signed_contribution(values: list[Decimal]) -> None:
    components = tuple(
        ContributionComponent(f"component-{index}", f"group-{index % 3}", value)
        for index, value in enumerate(values)
    )
    grouped = group_contributions(components)
    assert sum((value for _, value in grouped), start=Decimal(0)) == sum(values, start=Decimal(0))


def test_snapshot_sha256_verifier_accepts_only_exact_canonical_payload_digest() -> None:
    payload = b'{"decision_id":"decision-1","revision":1}'
    digest = hashlib.sha256(payload).hexdigest()
    assert verify_sha256(payload, digest)
    assert not verify_sha256(payload + b" ", digest)
    with pytest.raises(ValueError, match="lowercase SHA-256"):
        verify_sha256(payload, "not-a-digest")
    with pytest.raises(ValueError, match="must be bytes"):
        verify_sha256("not bytes", digest)  # type: ignore[arg-type]
