"""Fold-level contribution audits and feature-group stability reports."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from itertools import combinations
from typing import Any

import numpy as np
from catboost import Pool  # type: ignore[import-untyped]
from shap import TreeExplainer  # type: ignore[import-untyped]
from xgboost import DMatrix

from creditshield.domain.gmsc_features import MODEL_FEATURE_KEYS

ADDITIVITY_TOLERANCE = 1e-5
EXCLUDED_CUSTOMER_GROUPS = frozenset({"age", "NumberOfDependents"})
MAX_CUSTOMER_GROUPS = 3


def semantic_group_for_feature(feature_name: str) -> str:
    """Collapse generated flags back into their source feature concepts."""

    if feature_name.startswith("MonthlyIncome__"):
        return "MonthlyIncome"
    if feature_name.startswith("NumberOfDependents__"):
        return "NumberOfDependents"
    if feature_name == "age__is_zero_suspect":
        return "age"
    for suffix in ("__is_special_96", "__is_special_98"):
        if feature_name.endswith(suffix):
            return feature_name.removesuffix(suffix)
    return feature_name


def _sample_rows(matrix: np.ndarray, sample_size: int, seed: int) -> np.ndarray:
    if matrix.ndim != 2 or len(matrix) == 0:
        raise ValueError("explainability matrix must be a non-empty 2-D array")
    count = min(len(matrix), sample_size)
    if count == len(matrix):
        return matrix
    generator = np.random.default_rng(seed)
    indices = np.sort(generator.choice(len(matrix), size=count, replace=False))
    return matrix[indices]


def _model_input(pipeline: Any, matrix: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    imputed = pipeline.named_steps["imputer"].transform(matrix)
    scaler = pipeline.named_steps["scaler"]
    transformed = scaler.transform(imputed) if scaler != "passthrough" else imputed
    return np.asarray(imputed, dtype=np.float64), np.asarray(transformed, dtype=np.float64)


def _feature_contributions(
    pipeline: Any,
    family: str,
    matrix: np.ndarray,
    feature_keys: Sequence[str],
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return raw-margin feature contributions, baselines, and model margins."""

    imputed, transformed = _model_input(pipeline, matrix)
    estimator = pipeline.named_steps["model"]
    feature_count = len(feature_keys)
    if transformed.shape[1] != feature_count:
        raise ValueError("model matrix width differs from the declared feature order")

    if family == "logistic_regression":
        coefficients = np.asarray(estimator.coef_, dtype=np.float64)[0]
        contributions = transformed * coefficients.reshape(1, -1)
        baseline = np.full(len(matrix), float(np.asarray(estimator.intercept_).reshape(-1)[0]))
        margin = np.asarray(estimator.decision_function(transformed), dtype=np.float64)
    elif family == "catboost":
        shap_values = np.asarray(
            estimator.get_feature_importance(Pool(imputed), type="ShapValues"),
            dtype=np.float64,
        )
        if shap_values.shape != (len(matrix), feature_count + 1):
            raise ValueError("CatBoost SHAP output has an unexpected shape")
        contributions = shap_values[:, :-1]
        baseline = shap_values[:, -1]
        margin = np.asarray(
            estimator.predict(imputed, prediction_type="RawFormulaVal"), dtype=np.float64
        )
    elif family in {"lightgbm", "xgboost"}:
        explainer = TreeExplainer(estimator)
        shap_values = explainer.shap_values(imputed)
        if isinstance(shap_values, list):
            shap_values = shap_values[-1]
        contributions = np.asarray(shap_values, dtype=np.float64)
        if contributions.ndim == 3:
            contributions = contributions[:, :, -1]
        if contributions.shape != (len(matrix), feature_count):
            raise ValueError("tree SHAP output has an unexpected shape")
        expected = np.asarray(explainer.expected_value, dtype=np.float64).reshape(-1)
        baseline = np.full(len(matrix), float(expected[-1]))
        if family == "lightgbm":
            margin = np.asarray(estimator.predict(imputed, raw_score=True), dtype=np.float64)
        else:
            margin = np.asarray(
                estimator.get_booster().predict(DMatrix(imputed), output_margin=True),
                dtype=np.float64,
            )
    elif family == "explainable_boosting_machine":
        explanation = estimator.explain_local(imputed)
        term_feature_indices = estimator.term_features_
        contributions = np.zeros((len(matrix), feature_count), dtype=np.float64)
        for row_index in range(len(matrix)):
            local = explanation.data(row_index)
            scores = np.asarray(local["scores"], dtype=np.float64)
            if len(scores) != len(term_feature_indices):
                raise ValueError("EBM local explanation term count differs from term metadata")
            for term_index, feature_indices in enumerate(term_feature_indices):
                if not feature_indices:
                    continue
                share = scores[term_index] / len(feature_indices)
                for feature_index in feature_indices:
                    contributions[row_index, feature_index] += share
        baseline_value = float(np.asarray(estimator.intercept_).reshape(-1)[0])
        baseline = np.full(len(matrix), baseline_value)
        margin = np.asarray(estimator.decision_function(imputed), dtype=np.float64)
    else:
        raise ValueError(f"unsupported explainability family: {family}")

    if (
        contributions.shape != (len(matrix), feature_count)
        or baseline.shape != (len(matrix),)
        or margin.shape != (len(matrix),)
    ):
        raise ValueError("explainability result shapes do not match the model output")
    if not (
        np.isfinite(contributions).all()
        and np.isfinite(baseline).all()
        and np.isfinite(margin).all()
    ):
        raise ValueError("explainability outputs contain a non-finite value")
    return contributions, baseline, margin


def explain_fold(
    pipeline: Any,
    family: str,
    validation_matrix: np.ndarray,
    *,
    feature_keys: Sequence[str] = MODEL_FEATURE_KEYS,
    sample_size: int = 1024,
    seed: int = 20261214,
) -> dict[str, Any]:
    """Explain a deterministic validation sample and verify raw-margin additivity."""

    sampled = _sample_rows(validation_matrix, sample_size, seed)
    contributions, baselines, margins = _feature_contributions(
        pipeline, family, sampled, feature_keys
    )
    reconstructed = contributions.sum(axis=1) + baselines
    errors = np.abs(reconstructed - margins)
    if float(np.max(errors)) > ADDITIVITY_TOLERANCE:
        raise ValueError(
            "explanation contributions are not additive in raw margin: "
            f"max absolute error {float(np.max(errors)):.8g} exceeds {ADDITIVITY_TOLERANCE}"
        )

    group_values: dict[str, list[int]] = {}
    for index, feature_name in enumerate(feature_keys):
        group_values.setdefault(semantic_group_for_feature(feature_name), []).append(index)
    group_metrics: dict[str, dict[str, float]] = {}
    for group_name, feature_indices in group_values.items():
        group_contributions = contributions[:, feature_indices].sum(axis=1)
        group_metrics[group_name] = {
            "mean_absolute_contribution": float(np.mean(np.abs(group_contributions))),
            "mean_signed_contribution": float(np.mean(group_contributions)),
        }

    customer_groups = {
        name: values
        for name, values in group_metrics.items()
        if name not in EXCLUDED_CUSTOMER_GROUPS
    }
    top_groups = sorted(
        customer_groups,
        key=lambda name: customer_groups[name]["mean_absolute_contribution"],
        reverse=True,
    )[:MAX_CUSTOMER_GROUPS]
    return {
        "sample_rows": int(len(sampled)),
        "max_abs_additivity_error": float(np.max(errors)),
        "mean_abs_additivity_error": float(np.mean(errors)),
        "top_customer_groups": top_groups,
        "group_contributions": group_metrics,
        "excluded_from_customer_group_ranking": sorted(EXCLUDED_CUSTOMER_GROUPS),
        "scale": "raw_model_margin_before_probability_calibration",
    }


def summarize_stability(fold_reports: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Summarize pairwise top-three Jaccard and cross-fold sign consistency."""

    if len(fold_reports) != 5:
        raise ValueError("explainability stability requires exactly five fold reports")
    top_sets = [set(report["top_customer_groups"]) for report in fold_reports]
    jaccard_values: list[float] = []
    for left, right in combinations(top_sets, 2):
        union = left | right
        jaccard_values.append(len(left & right) / len(union) if union else 1.0)
    top_jaccard = float(np.mean(jaccard_values))

    all_groups = sorted(
        set().union(*(set(report["group_contributions"]) for report in fold_reports))
    )
    group_sign_consistency: dict[str, float] = {}
    group_mean_absolute: dict[str, float] = {}
    group_mean_signed: dict[str, float] = {}
    for group in all_groups:
        signed = [
            float(report["group_contributions"].get(group, {}).get("mean_signed_contribution", 0.0))
            for report in fold_reports
        ]
        magnitudes = [
            float(
                report["group_contributions"].get(group, {}).get("mean_absolute_contribution", 0.0)
            )
            for report in fold_reports
        ]
        signs = [1 if value > 0 else -1 if value < 0 else 0 for value in signed]
        nonzero_signs = [value for value in signs if value]
        consistency = (
            max(nonzero_signs.count(1), nonzero_signs.count(-1)) / len(nonzero_signs)
            if nonzero_signs
            else 0.0
        )
        group_sign_consistency[group] = float(consistency)
        group_mean_absolute[group] = float(np.mean(magnitudes))
        group_mean_signed[group] = float(np.mean(signed))

    customer_groups = {
        name: magnitude
        for name, magnitude in group_mean_absolute.items()
        if name not in EXCLUDED_CUSTOMER_GROUPS
    }
    overall_top = sorted(customer_groups, key=lambda name: customer_groups[name], reverse=True)[
        :MAX_CUSTOMER_GROUPS
    ]
    selected_sign_consistency = [group_sign_consistency[name] for name in overall_top]
    overall_sign_consistency = (
        float(np.mean(selected_sign_consistency)) if selected_sign_consistency else 0.0
    )
    stable_groups = [
        {
            "feature_group": name,
            "mean_absolute_contribution": customer_groups[name],
            "mean_signed_contribution": group_mean_signed[name],
            "sign_consistency": group_sign_consistency[name],
        }
        for name in overall_top
        if group_sign_consistency[name] >= 0.80
    ]
    additivity_max = max(float(report["max_abs_additivity_error"]) for report in fold_reports)
    return {
        "fold_count": 5,
        "top_group_jaccard_mean_pairwise": top_jaccard,
        "sign_consistency_mean_top_groups": overall_sign_consistency,
        "group_sign_consistency": group_sign_consistency,
        "mean_absolute_contribution_by_group": group_mean_absolute,
        "mean_signed_contribution_by_group": group_mean_signed,
        "stable_customer_facing_groups": stable_groups[:MAX_CUSTOMER_GROUPS],
        "additivity_max_abs_error": additivity_max,
        "additivity_tolerance": ADDITIVITY_TOLERANCE,
        "additivity_pass": additivity_max <= ADDITIVITY_TOLERANCE,
        "top_group_jaccard_pass": top_jaccard >= 0.60,
        "sign_consistency_pass": overall_sign_consistency >= 0.80,
        "age_and_dependents_excluded_from_customer_group_ranking": True,
    }
