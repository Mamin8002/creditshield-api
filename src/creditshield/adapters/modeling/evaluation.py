"""Development-only subgroup metrics and vectorized paired group bootstrap."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd  # type: ignore[import-untyped]

from creditshield.adapters.modeling.metrics import compute_binary_metrics
from creditshield.domain.gmsc_features import DELINQUENCY_FEATURES

MIN_SUBGROUP_ROWS = 500
MIN_SUBGROUP_POSITIVES = 30
MIN_SUBGROUP_GROUPS = 30
DEFAULT_BOOTSTRAP_REPLICATES = 2000
DEFAULT_BOOTSTRAP_SEED = 20261214
BOOTSTRAP_METRICS = ("average_precision", "roc_auc", "gini", "brier_score", "log_loss", "ece")


def _checked_binary_labels(labels: Sequence[int] | np.ndarray) -> np.ndarray:
    values = np.asarray(labels)
    if (
        values.ndim != 1
        or not np.issubdtype(values.dtype, np.number)
        or not np.isfinite(values).all()
        or not np.isin(values, (0, 1)).all()
    ):
        raise ValueError("evaluation labels must be a one-dimensional binary 0/1 vector")
    return values.astype(np.int8)


def _checked_group_ids(group_ids: Sequence[str]) -> list[str]:
    values = list(group_ids)
    if any(
        not isinstance(group, str)
        or len(group) != 64
        or any(char not in "0123456789abcdef" for char in group)
        for group in values
    ):
        raise ValueError("group IDs must be lowercase SHA-256 digests")
    return values


def _subgroup_metrics(
    frame: pd.DataFrame,
    labels: np.ndarray,
    probabilities: np.ndarray,
    group_ids: Sequence[str],
    *,
    min_rows: int = MIN_SUBGROUP_ROWS,
    min_positives: int = MIN_SUBGROUP_POSITIVES,
    min_groups: int = MIN_SUBGROUP_GROUPS,
) -> dict[str, Any]:
    labels = _checked_binary_labels(labels)
    probabilities = np.asarray(probabilities, dtype=np.float64)
    group_ids = _checked_group_ids(group_ids)
    if (
        probabilities.ndim != 1
        or not np.isfinite(probabilities).all()
        or np.any((probabilities < 0.0) | (probabilities > 1.0))
    ):
        raise ValueError("subgroup probabilities must be finite values in [0, 1]")
    if not (len(frame) == len(labels) == len(probabilities) == len(group_ids)):
        raise ValueError("subgroup inputs must have equal row counts")
    indices = np.flatnonzero
    results: list[dict[str, Any]] = []

    def add_group(name: str, mask: np.ndarray) -> None:
        row_indices = indices(mask)
        row_count = int(len(row_indices))
        positive_count = int(labels[row_indices].sum())
        negative_count = row_count - positive_count
        group_count = len({group_ids[int(index)] for index in row_indices})
        reasons: list[str] = []
        if row_count < min_rows:
            reasons.append(f"rows<{min_rows}")
        if positive_count < min_positives:
            reasons.append(f"positives<{min_positives}")
        if negative_count < min_positives:
            reasons.append(f"negatives<{min_positives}")
        if group_count < min_groups:
            reasons.append(f"canonical_groups<{min_groups}")
        record: dict[str, Any] = {
            "subgroup": name,
            "rows": row_count,
            "positive_rows": positive_count,
            "negative_rows": negative_count,
            "positive_prevalence": (positive_count / row_count if row_count else None),
            "canonical_group_count": group_count,
        }
        if reasons:
            record.update({"status": "INSUFFICIENT_SAMPLE", "reasons": reasons})
        else:
            metrics = compute_binary_metrics(
                labels[row_indices].astype(int).tolist(),
                probabilities[row_indices].tolist(),
            )
            record.update({"status": "REPORTED", "metrics": metrics.numeric_values()})
        results.append(record)

    age = pd.to_numeric(frame["age"], errors="coerce").to_numpy(dtype=np.float64)
    age_bins = (
        ("age=0_anomaly", age == 0),
        ("age_18_24", (age >= 18) & (age <= 24)),
        ("age_25_34", (age >= 25) & (age <= 34)),
        ("age_35_44", (age >= 35) & (age <= 44)),
        ("age_45_54", (age >= 45) & (age <= 54)),
        ("age_55_64", (age >= 55) & (age <= 64)),
        ("age_65_plus", age >= 65),
    )
    for name, mask in age_bins:
        add_group(name, mask)
    age_assigned = np.logical_or.reduce([mask for _, mask in age_bins])
    add_group("age_outside_declared_bins_or_missing", ~age_assigned)

    dependents = pd.to_numeric(frame["NumberOfDependents"], errors="coerce").to_numpy(
        dtype=np.float64
    )
    dependent_bins = (
        ("dependents_missing", np.isnan(dependents)),
        ("dependents_0", dependents == 0),
        ("dependents_1", dependents == 1),
        ("dependents_2", dependents == 2),
        ("dependents_3_plus", dependents >= 3),
    )
    for name, mask in dependent_bins:
        add_group(name, mask)

    income = pd.to_numeric(frame["MonthlyIncome"], errors="coerce").to_numpy(dtype=np.float64)
    income_states = {
        "missing": np.isnan(income),
        "zero": income == 0,
        "positive": income > 0,
    }
    add_group("income_missing", income_states["missing"])
    add_group("income_observed", ~income_states["missing"])
    for state, mask in income_states.items():
        add_group(f"income_state_{state}", mask)

    debt_ratio = pd.to_numeric(frame["DebtRatio"], errors="coerce").to_numpy(dtype=np.float64)
    ratio_bins = {
        "ratio_missing": np.isnan(debt_ratio),
        "ratio_zero": debt_ratio == 0,
        "ratio_0_to_1": (debt_ratio > 0) & (debt_ratio <= 1),
        "ratio_above_1": debt_ratio > 1,
    }
    for state, state_mask in income_states.items():
        for ratio_name, ratio_mask in ratio_bins.items():
            add_group(f"debt_ratio_by_income_{state}_{ratio_name}", state_mask & ratio_mask)

    special_code = np.zeros(len(frame), dtype=bool)
    for feature_name in DELINQUENCY_FEATURES:
        values = pd.to_numeric(frame[feature_name], errors="coerce").to_numpy(dtype=np.float64)
        special_code |= np.isin(values, (96, 98))
    add_group("special_96_98_present", special_code)
    add_group("special_96_98_absent", ~special_code)

    return {
        "status": "COMPLETED",
        "minimums": {
            "rows": min_rows,
            "positive_rows": min_positives,
            "negative_rows": min_positives,
            "canonical_groups": min_groups,
        },
        "groups": results,
        "limitations": [
            "Descriptive development-only diagnostics, not a fairness certification.",
            "Age and dependents are not client-facing deficiencies or recommended changes.",
            "Feature-vector groups are not verified borrower identities.",
        ],
    }


def _weighted_score_metrics(
    labels: np.ndarray,
    probabilities: np.ndarray,
    weights: np.ndarray,
    score_codes: np.ndarray,
    unique_scores: np.ndarray,
    *,
    ece_bins: int = 15,
) -> dict[str, float]:
    total_weight = float(weights.sum())
    positive_weight = float(np.dot(weights, labels))
    negative_weight = total_weight - positive_weight
    if total_weight <= 0 or positive_weight <= 0 or negative_weight <= 0:
        raise ValueError("weighted metric sample must contain both classes")

    row_counts = np.bincount(score_codes, weights=weights, minlength=len(unique_scores))
    positive_counts = np.bincount(
        score_codes, weights=weights * labels, minlength=len(unique_scores)
    )
    negative_counts = row_counts - positive_counts
    descending_positive = positive_counts[::-1]
    descending_negative = negative_counts[::-1]
    descending_counts = row_counts[::-1]

    cumulative_positive = np.cumsum(descending_positive)
    cumulative_total = np.cumsum(descending_counts)
    precision = np.divide(
        cumulative_positive,
        cumulative_total,
        out=np.zeros_like(cumulative_positive, dtype=np.float64),
        where=cumulative_total > 0,
    )
    average_precision = float(np.sum(precision * descending_positive) / positive_weight)

    negative_below = negative_weight - np.cumsum(descending_negative)
    auc_numerator = np.sum(descending_positive * (negative_below + 0.5 * descending_negative))
    roc_auc = float(auc_numerator / (positive_weight * negative_weight))

    brier = float(np.dot(weights, np.square(probabilities - labels)) / total_weight)
    epsilon = np.finfo(np.float64).eps
    bounded = np.clip(probabilities, epsilon, 1.0 - epsilon)
    log_losses = -(labels * np.log(bounded) + (1 - labels) * np.log1p(-bounded))
    log_loss = float(np.dot(weights, log_losses) / total_weight)

    non_empty_score_groups = int(np.count_nonzero(row_counts > 0))
    target_bins = min(ece_bins, int(total_weight), non_empty_score_groups)
    target_bin_weight = total_weight / target_bins
    ece_sum = 0.0
    bin_weight = 0.0
    bin_probability_sum = 0.0
    bin_positive_sum = 0.0
    accumulated_weight = 0.0
    calibration_bin_count = 0
    for score_index, score in enumerate(unique_scores):
        count = float(row_counts[score_index])
        bin_weight += count
        bin_probability_sum += float(score) * count
        bin_positive_sum += float(positive_counts[score_index])
        accumulated_weight += count
        remaining_groups = len(unique_scores) - score_index - 1
        remaining_bins = target_bins - calibration_bin_count - 1
        if (
            bin_weight > 0
            and bin_weight >= target_bin_weight
            and remaining_groups >= remaining_bins
            and remaining_bins > 0
        ):
            ece_sum += (bin_weight / total_weight) * abs(
                bin_probability_sum / bin_weight - bin_positive_sum / bin_weight
            )
            calibration_bin_count += 1
            bin_weight = 0.0
            bin_probability_sum = 0.0
            bin_positive_sum = 0.0
            target_bin_weight = (total_weight - accumulated_weight) / max(
                1, target_bins - calibration_bin_count
            )
    if bin_weight > 0:
        ece_sum += (bin_weight / total_weight) * abs(
            bin_probability_sum / bin_weight - bin_positive_sum / bin_weight
        )
    return {
        "average_precision": average_precision,
        "roc_auc": roc_auc,
        "gini": 2.0 * roc_auc - 1.0,
        "brier_score": brier,
        "log_loss": log_loss,
        "ece": float(ece_sum),
    }


def paired_group_bootstrap_numpy(
    labels: Sequence[int],
    probabilities_by_model: Mapping[str, Sequence[float]],
    group_ids: Sequence[str],
    *,
    reference_model_id: str,
    replicates: int = DEFAULT_BOOTSTRAP_REPLICATES,
    seed: int = DEFAULT_BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Paired percentile intervals over canonical groups using vectorized weights."""

    checked_labels = _checked_binary_labels(labels)
    checked_group_values = _checked_group_ids(group_ids)
    checked_groups = np.asarray(checked_group_values, dtype="U64")
    if (
        checked_labels.ndim != 1
        or checked_groups.ndim != 1
        or len(checked_labels) == 0
        or len(checked_labels) != len(checked_groups)
    ):
        raise ValueError("bootstrap labels and group IDs must be aligned non-empty vectors")
    if set(np.unique(checked_labels).tolist()) != {0, 1}:
        raise ValueError("bootstrap labels must contain both binary classes")
    if replicates < 100:
        raise ValueError("at least 100 bootstrap replicates are required")
    if reference_model_id not in probabilities_by_model or not probabilities_by_model:
        raise ValueError("bootstrap reference model must be present")
    if any(len(values) != len(checked_labels) for values in probabilities_by_model.values()):
        raise ValueError("bootstrap labels, model probabilities, and group IDs must be aligned")
    unique_groups, row_group_codes = np.unique(checked_groups, return_inverse=True)
    if len(unique_groups) < 2:
        raise ValueError("bootstrap requires at least two canonical groups")

    model_data: dict[str, dict[str, np.ndarray]] = {}
    for model_id, values in probabilities_by_model.items():
        probabilities = np.asarray(values, dtype=np.float64)
        if (
            probabilities.ndim != 1
            or len(probabilities) != len(checked_labels)
            or not np.isfinite(probabilities).all()
            or np.any((probabilities < 0.0) | (probabilities > 1.0))
        ):
            raise ValueError(f"invalid bootstrap probabilities for {model_id}")
        unique_scores, score_codes = np.unique(probabilities, return_inverse=True)
        model_data[model_id] = {
            "probabilities": probabilities,
            "unique_scores": unique_scores,
            "score_codes": score_codes,
        }

    metric_samples = {
        model_id: {name: np.empty(replicates, dtype=np.float64) for name in BOOTSTRAP_METRICS}
        for model_id in model_data
    }
    reference_samples = {
        model_id: {name: np.empty(replicates, dtype=np.float64) for name in BOOTSTRAP_METRICS}
        for model_id in model_data
        if model_id != reference_model_id
    }
    rng = np.random.default_rng(seed)
    rejected = 0
    completed = 0
    while completed < replicates:
        draw = rng.integers(0, len(unique_groups), size=len(unique_groups))
        multiplicities = np.bincount(draw, minlength=len(unique_groups)).astype(np.float64)
        row_weights = multiplicities[row_group_codes]
        positive_weight = float(np.dot(row_weights, checked_labels))
        total_weight = float(row_weights.sum())
        if positive_weight <= 0 or positive_weight >= total_weight:
            rejected += 1
            if rejected > replicates * 20:
                raise RuntimeError("too many bootstrap samples contain only one class")
            continue

        current_metrics: dict[str, dict[str, float]] = {}
        for model_id, model in model_data.items():
            metrics = _weighted_score_metrics(
                checked_labels,
                model["probabilities"],
                row_weights,
                model["score_codes"],
                model["unique_scores"],
            )
            current_metrics[model_id] = metrics
            for name in BOOTSTRAP_METRICS:
                metric_samples[model_id][name][completed] = metrics[name]
        reference = current_metrics[reference_model_id]
        for model_id, differences in reference_samples.items():
            for name in BOOTSTRAP_METRICS:
                differences[name][completed] = current_metrics[model_id][name] - reference[name]
        completed += 1

    intervals: dict[str, dict[str, dict[str, float]]] = {}
    for model_id, model_metric_samples in metric_samples.items():
        intervals[model_id] = {
            name: {
                "lower": float(np.quantile(values, 0.025, method="linear")),
                "upper": float(np.quantile(values, 0.975, method="linear")),
            }
            for name, values in model_metric_samples.items()
        }
    paired: dict[str, dict[str, dict[str, float]]] = {}
    for model_id, model_difference_samples in reference_samples.items():
        paired[model_id] = {
            name: {
                "lower": float(np.quantile(values, 0.025, method="linear")),
                "upper": float(np.quantile(values, 0.975, method="linear")),
            }
            for name, values in model_difference_samples.items()
        }
    return {
        "status": "COMPLETED",
        "seed": seed,
        "requested_replicates": replicates,
        "completed_replicates": completed,
        "rejected_single_class_replicates": rejected,
        "group_count": int(len(unique_groups)),
        "reference_model_id": reference_model_id,
        "metric_intervals": intervals,
        "paired_difference_intervals_vs_reference": paired,
        "interpretation_limit": (
            "Canonical feature-vector groups are not verified borrowers or temporal clusters."
        ),
    }
