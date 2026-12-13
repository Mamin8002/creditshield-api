from copy import deepcopy

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from conftest import FEATURES
from creditshield.api.schemas import DecisionFeatures


def test_exact_ten_feature_names_are_accepted() -> None:
    result = DecisionFeatures.model_validate(FEATURES)
    assert result.age == 34
    assert result.revolving_utilization == 0.94


def test_only_two_features_may_be_null() -> None:
    payload = deepcopy(FEATURES)
    payload["MonthlyIncome"] = None
    payload["NumberOfDependents"] = None
    DecisionFeatures.model_validate(payload)

    for field in (
        "RevolvingUtilizationOfUnsecuredLines",
        "age",
        "NumberOfTime30-59DaysPastDueNotWorse",
        "DebtRatio",
        "NumberOfOpenCreditLinesAndLoans",
        "NumberOfTimes90DaysLate",
        "NumberRealEstateLoansOrLines",
        "NumberOfTime60-89DaysPastDueNotWorse",
    ):
        invalid = deepcopy(FEATURES)
        invalid[field] = None
        with pytest.raises(ValidationError):
            DecisionFeatures.model_validate(invalid)


def test_extra_keys_and_python_field_aliases_are_rejected() -> None:
    extra = {**FEATURES, "tenant_id": "must-not-be-a-feature"}
    with pytest.raises(ValidationError):
        DecisionFeatures.model_validate(extra)

    internal_names = {
        "revolving_utilization": 0.94,
        **{
            key: value
            for key, value in FEATURES.items()
            if key != "RevolvingUtilizationOfUnsecuredLines"
        },
    }
    with pytest.raises(ValidationError):
        DecisionFeatures.model_validate(internal_names)


@pytest.mark.parametrize("value", [True, False, float("nan"), float("inf"), -float("inf")])
def test_boolean_and_non_finite_numbers_are_rejected(value: object) -> None:
    payload = deepcopy(FEATURES)
    payload["RevolvingUtilizationOfUnsecuredLines"] = value
    with pytest.raises(ValidationError):
        DecisionFeatures.model_validate(payload)


@pytest.mark.parametrize(
    "field",
    [
        "age",
        "NumberOfTime30-59DaysPastDueNotWorse",
        "NumberOfOpenCreditLinesAndLoans",
        "NumberOfTimes90DaysLate",
        "NumberRealEstateLoansOrLines",
        "NumberOfTime60-89DaysPastDueNotWorse",
        "NumberOfDependents",
    ],
)
def test_count_fields_reject_fractional_and_negative_values(field: str) -> None:
    for value in (1.5, -1):
        payload = deepcopy(FEATURES)
        payload[field] = value
        with pytest.raises(ValidationError):
            DecisionFeatures.model_validate(payload)


@given(st.integers(min_value=0, max_value=10**9))
def test_nonnegative_integer_counts_are_accepted(count: int) -> None:
    payload = deepcopy(FEATURES)
    payload["age"] = count
    DecisionFeatures.model_validate(payload)


def test_ratios_greater_than_one_are_not_clipped() -> None:
    payload = deepcopy(FEATURES)
    payload["RevolvingUtilizationOfUnsecuredLines"] = 1.75
    parsed = DecisionFeatures.model_validate(payload)
    assert parsed.revolving_utilization == 1.75
