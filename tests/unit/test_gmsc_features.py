from copy import deepcopy

import pytest

from conftest import FEATURES
from creditshield.api.schemas import DecisionFeatures
from creditshield.domain.features import FEATURE_KEYS
from creditshield.domain.gmsc_features import (
    FEATURE_PIPELINE_VERSION,
    MODEL_FEATURE_KEYS,
    transform_gmsc_features,
)


def test_pipeline_is_versioned_and_keeps_canonical_feature_order() -> None:
    result = transform_gmsc_features(FEATURES)

    assert result.version == FEATURE_PIPELINE_VERSION
    assert result.names == MODEL_FEATURE_KEYS
    assert result.names[: len(FEATURE_KEYS)] == FEATURE_KEYS
    assert len(result.values) == len(result.names)


def test_strict_api_payload_uses_the_same_transformer() -> None:
    contract_features = DecisionFeatures.model_validate(FEATURES).model_dump(by_alias=True)

    result = transform_gmsc_features(contract_features).as_mapping()

    assert result["RevolvingUtilizationOfUnsecuredLines"] == 0.94
    assert result["DebtRatio"] == 0.72


@pytest.mark.parametrize(
    ("field", "code"),
    [
        ("NumberOfTime30-59DaysPastDueNotWorse", 96),
        ("NumberOfTime30-59DaysPastDueNotWorse", 98),
        ("NumberOfTimes90DaysLate", 96),
        ("NumberOfTimes90DaysLate", 98),
        ("NumberOfTime60-89DaysPastDueNotWorse", 96),
        ("NumberOfTime60-89DaysPastDueNotWorse", 98),
    ],
)
def test_suspicious_delinquency_codes_are_not_treated_as_event_counts(
    field: str, code: int
) -> None:
    payload = deepcopy(FEATURES)
    payload[field] = code

    values = transform_gmsc_features(payload).as_mapping()

    assert values[field] is None
    assert values[f"{field}__is_special_{code}"] == 1
    other = 98 if code == 96 else 96
    assert values[f"{field}__is_special_{other}"] == 0


def test_income_missing_zero_and_debt_ratio_context_are_distinct() -> None:
    missing = deepcopy(FEATURES)
    missing["MonthlyIncome"] = None
    missing_values = transform_gmsc_features(missing).as_mapping()
    assert missing_values["MonthlyIncome"] is None
    assert missing_values["MonthlyIncome__is_missing"] == 1
    assert missing_values["MonthlyIncome__is_zero"] == 0
    assert missing_values["DebtRatio"] == FEATURES["DebtRatio"]

    zero = deepcopy(FEATURES)
    zero["MonthlyIncome"] = 0
    zero_values = transform_gmsc_features(zero).as_mapping()
    assert zero_values["MonthlyIncome"] == 0
    assert zero_values["MonthlyIncome__is_missing"] == 0
    assert zero_values["MonthlyIncome__is_zero"] == 1
    assert zero_values["DebtRatio"] == FEATURES["DebtRatio"]


def test_dependents_missing_and_age_zero_are_explicit_flags() -> None:
    payload = deepcopy(FEATURES)
    payload["NumberOfDependents"] = None
    payload["age"] = 0

    values = transform_gmsc_features(payload).as_mapping()

    assert values["NumberOfDependents"] is None
    assert values["NumberOfDependents__is_missing"] == 1
    assert values["age"] == 0
    assert values["age__is_zero_suspect"] == 1


def test_ratios_above_one_and_extreme_values_are_not_clipped() -> None:
    payload = deepcopy(FEATURES)
    payload["RevolvingUtilizationOfUnsecuredLines"] = 1.75
    payload["DebtRatio"] = 329664.0

    values = transform_gmsc_features(payload).as_mapping()

    assert values["RevolvingUtilizationOfUnsecuredLines"] == 1.75
    assert values["DebtRatio"] == 329664.0


@pytest.mark.parametrize(
    "mutation",
    [
        lambda value: value.update(age=True),
        lambda value: value.update(age=1.5),
        lambda value: value.update(age=-1),
        lambda value: value.update(MonthlyIncome=float("nan")),
        lambda value: value.update(NumberOfDependents=float("inf")),
        lambda value: value.update({"NumberOfTime30-59DaysPastDueNotWorse": None}),
        lambda value: value.update(extra_field=1),
    ],
)
def test_invalid_or_non_contract_inputs_are_rejected(mutation: object) -> None:
    payload = deepcopy(FEATURES)
    mutation(payload)  # type: ignore[operator]
    with pytest.raises(ValueError):
        transform_gmsc_features(payload)
