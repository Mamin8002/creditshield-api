from __future__ import annotations

from copy import deepcopy

import numpy as np
import pytest

from creditshield.adapters.modeling import training
from creditshield.adapters.modeling.explainability import (
    EXCLUDED_CUSTOMER_GROUPS,
    explain_fold,
    semantic_group_for_feature,
    summarize_stability,
)
from creditshield.domain.gmsc_features import MODEL_FEATURE_KEYS


def _data() -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(20261214)
    features = rng.normal(size=(420, len(MODEL_FEATURE_KEYS)))
    features[rng.random(features.shape) < 0.03] = np.nan
    labels = (
        np.nan_to_num(features[:, 0])
        + 0.4 * np.nan_to_num(features[:, 1])
        + rng.normal(size=len(features))
        > 0.1
    ).astype(np.int8)
    return features, labels


@pytest.mark.parametrize(
    ("family", "params"),
    [
        ("logistic_regression", {"C": 1.0}),
        (
            "catboost",
            {
                "iterations": 30,
                "depth": 4,
                "learning_rate": 0.05,
                "l2_leaf_reg": 3.0,
                "random_strength": 0.1,
                "rsm": 0.8,
            },
        ),
        (
            "lightgbm",
            {
                "n_estimators": 30,
                "learning_rate": 0.05,
                "num_leaves": 15,
                "max_depth": 4,
                "min_child_samples": 10,
                "reg_alpha": 0.1,
                "reg_lambda": 1.0,
                "feature_fraction": 0.8,
                "bagging_fraction": 0.8,
            },
        ),
        (
            "xgboost",
            {
                "n_estimators": 30,
                "learning_rate": 0.05,
                "max_depth": 3,
                "min_child_weight": 2.0,
                "subsample": 0.8,
                "colsample_bytree": 0.8,
                "reg_alpha": 0.0,
                "reg_lambda": 1.0,
                "gamma": 0.0,
            },
        ),
        (
            "explainable_boosting_machine",
            {
                "max_bins": 64,
                "max_leaves": 2,
                "learning_rate": 0.05,
                "interactions": 2,
                "min_samples_leaf": 4,
            },
        ),
    ],
)
def test_model_explanations_are_additive_in_raw_margin_and_exclude_sensitive_groups(
    family: str, params: dict[str, int | float]
) -> None:
    features, labels = _data()
    pipeline = training._pipeline(family, params)
    pipeline.fit(features, labels)

    report = explain_fold(pipeline, family, features[:80], sample_size=64)

    assert report["max_abs_additivity_error"] <= 1e-5
    assert report["scale"] == "raw_model_margin_before_probability_calibration"
    assert len(report["top_customer_groups"]) <= 3
    assert not (set(report["top_customer_groups"]) & EXCLUDED_CUSTOMER_GROUPS)


def test_semantic_group_mapping_collapses_generated_flags() -> None:
    assert semantic_group_for_feature("MonthlyIncome__is_missing") == "MonthlyIncome"
    assert semantic_group_for_feature("age__is_zero_suspect") == "age"
    assert (
        semantic_group_for_feature("NumberOfTimes90DaysLate__is_special_98")
        == "NumberOfTimes90DaysLate"
    )


def test_stability_report_uses_pairwise_top_group_jaccard_and_suppresses_unstable_signs() -> None:
    group_values = {
        "DebtRatio": {
            "mean_absolute_contribution": 0.5,
            "mean_signed_contribution": 0.3,
        },
        "MonthlyIncome": {
            "mean_absolute_contribution": 0.4,
            "mean_signed_contribution": -0.2,
        },
        "NumberOfTime30-59DaysPastDueNotWorse": {
            "mean_absolute_contribution": 0.3,
            "mean_signed_contribution": 0.1,
        },
        "age": {
            "mean_absolute_contribution": 0.9,
            "mean_signed_contribution": 0.8,
        },
        "NumberOfDependents": {
            "mean_absolute_contribution": 0.8,
            "mean_signed_contribution": 0.7,
        },
    }
    stable = {
        "sample_rows": 20,
        "max_abs_additivity_error": 1e-12,
        "top_customer_groups": [
            "DebtRatio",
            "MonthlyIncome",
            "NumberOfTime30-59DaysPastDueNotWorse",
        ],
        "group_contributions": deepcopy(group_values),
    }
    reports = [deepcopy(stable) for _ in range(5)]
    for index in (2, 3, 4):
        reports[index]["group_contributions"]["DebtRatio"]["mean_signed_contribution"] = -0.1
        reports[index]["group_contributions"]["MonthlyIncome"]["mean_signed_contribution"] = 0.1

    result = summarize_stability(reports)

    assert result["top_group_jaccard_mean_pairwise"] == 1.0
    assert result["sign_consistency_pass"] is False
    assert result["additivity_pass"] is True
    assert all(
        item["feature_group"] not in EXCLUDED_CUSTOMER_GROUPS
        for item in result["stable_customer_facing_groups"]
    )
