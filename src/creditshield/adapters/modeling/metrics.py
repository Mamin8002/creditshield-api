"""Deterministic binary-risk metrics and paired grouped bootstrap intervals.

No fitted model, dataset reader, or third-party ML package is imported here.
Rows with identical canonical feature vectors are resampled as whole groups;
those groups are not asserted to be borrower identities.
"""

from __future__ import annotations

import math
import random
import re
import sys
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

METRIC_NAMES = (
    "average_precision",
    "roc_auc",
    "gini",
    "brier_score",
    "log_loss",
    "ece",
    "calibration_intercept",
    "calibration_slope",
)
_PROBABILITY_EPSILON = sys.float_info.epsilon


@dataclass(frozen=True, slots=True)
class CalibrationBin:
    rows: int
    positives: int
    mean_probability: float
    observed_prevalence: float
    absolute_gap: float


@dataclass(frozen=True, slots=True)
class BinaryMetrics:
    average_precision: float
    roc_auc: float
    gini: float
    brier_score: float
    log_loss: float
    ece: float
    calibration_intercept: float | None
    calibration_slope: float | None
    calibration_bins: tuple[CalibrationBin, ...]

    def numeric_values(self) -> dict[str, float | None]:
        return {name: getattr(self, name) for name in METRIC_NAMES}


@dataclass(frozen=True, slots=True)
class ConfidenceInterval:
    lower: float
    upper: float


@dataclass(frozen=True, slots=True)
class GroupBootstrapReport:
    seed: int
    requested_replicates: int
    completed_replicates: int
    rejected_replicates: int
    group_count: int
    positive_group_count: int
    reference_model_id: str
    metric_intervals: Mapping[str, Mapping[str, ConfidenceInterval | None]]
    paired_difference_intervals: Mapping[str, Mapping[str, ConfidenceInterval | None]]


def _validate_inputs(
    labels: Sequence[int], probabilities: Sequence[float]
) -> tuple[list[int], list[float]]:
    if len(labels) != len(probabilities) or len(labels) == 0:
        raise ValueError("labels and probabilities must have the same non-zero length")
    checked_labels: list[int] = []
    checked_probabilities: list[float] = []
    for label in labels:
        if isinstance(label, bool) or not isinstance(label, int) or label not in (0, 1):
            raise ValueError("labels must contain only integer 0/1 values")
        checked_labels.append(label)
    for probability in probabilities:
        if (
            isinstance(probability, bool)
            or not isinstance(probability, int | float)
            or not math.isfinite(float(probability))
            or not 0.0 <= float(probability) <= 1.0
        ):
            raise ValueError("probabilities must be finite numbers in [0, 1]")
        checked_probabilities.append(float(probability))
    if sum(checked_labels) in (0, len(checked_labels)):
        raise ValueError("both positive and negative labels are required")
    return checked_labels, checked_probabilities


def _sigmoid(value: float) -> float:
    if value >= 0:
        exp_value = math.exp(-min(value, 700.0))
        return 1.0 / (1.0 + exp_value)
    exp_value = math.exp(max(value, -700.0))
    return exp_value / (1.0 + exp_value)


def _calibration_coefficients(
    labels: Sequence[int], probabilities: Sequence[float], weights: Sequence[int]
) -> tuple[float | None, float | None]:
    total_weight = sum(weights)
    if total_weight <= 0:
        return None, None
    logits = [
        math.log(
            min(1.0 - _PROBABILITY_EPSILON, max(_PROBABILITY_EPSILON, p))
            / (1.0 - min(1.0 - _PROBABILITY_EPSILON, max(_PROBABILITY_EPSILON, p)))
        )
        for p in probabilities
    ]
    mean_x = sum(w * x for w, x in zip(weights, logits, strict=True)) / total_weight
    variance_x = (
        sum(w * (x - mean_x) ** 2 for w, x in zip(weights, logits, strict=True)) / total_weight
    )
    if variance_x < 1e-12:
        return None, None

    intercept = 0.0
    slope = 1.0
    for _ in range(60):
        gradient_0 = 0.0
        gradient_1 = 0.0
        hessian_00 = 0.0
        hessian_01 = 0.0
        hessian_11 = 0.0
        for label, x, weight in zip(labels, logits, weights, strict=True):
            if weight == 0:
                continue
            fitted = _sigmoid(intercept + slope * x)
            residual = weight * (label - fitted)
            curvature = weight * fitted * (1.0 - fitted)
            gradient_0 += residual
            gradient_1 += residual * x
            hessian_00 += curvature
            hessian_01 += curvature * x
            hessian_11 += curvature * x * x
        determinant = hessian_00 * hessian_11 - hessian_01 * hessian_01
        if determinant <= 1e-18 or not math.isfinite(determinant):
            return None, None
        delta_0 = (hessian_11 * gradient_0 - hessian_01 * gradient_1) / determinant
        delta_1 = (hessian_00 * gradient_1 - hessian_01 * gradient_0) / determinant
        if not math.isfinite(delta_0) or not math.isfinite(delta_1):
            return None, None
        intercept += delta_0
        slope += delta_1
        if abs(delta_0) + abs(delta_1) < 1e-8:
            return intercept, slope
        if abs(intercept) > 40 or abs(slope) > 40:
            return None, None
    return None, None


def _probability_groups(
    labels: Sequence[int], probabilities: Sequence[float]
) -> list[tuple[float, list[int]]]:
    grouped: dict[float, list[int]] = defaultdict(list)
    for index, probability in enumerate(probabilities):
        grouped[probability].append(index)
    return [(probability, grouped[probability]) for probability in sorted(grouped)]


def _metrics_with_weights(
    labels: Sequence[int],
    probabilities: Sequence[float],
    weights: Sequence[int],
    probability_groups: Sequence[tuple[float, Sequence[int]]],
) -> tuple[dict[str, float | None], tuple[CalibrationBin, ...]]:
    total_weight = sum(weights)
    positive_weight = sum(w for y, w in zip(labels, weights, strict=True) if y == 1)
    negative_weight = total_weight - positive_weight
    if total_weight <= 0 or positive_weight <= 0 or negative_weight <= 0:
        raise ValueError("weighted metric calculation requires both classes")

    average_precision = 0.0
    cumulative_positive = 0
    cumulative_negative = 0
    concordance = 0.0
    negative_below = 0
    score_groups_desc = reversed(probability_groups)
    for _, indices in score_groups_desc:
        group_positive = sum(weights[index] for index in indices if labels[index] == 1)
        group_negative = sum(weights[index] for index in indices if labels[index] == 0)
        cumulative_positive += group_positive
        cumulative_negative += group_negative
        if group_positive:
            average_precision += (group_positive / positive_weight) * (
                cumulative_positive / (cumulative_positive + cumulative_negative)
            )
    for _, indices in probability_groups:
        group_positive = sum(weights[index] for index in indices if labels[index] == 1)
        group_negative = sum(weights[index] for index in indices if labels[index] == 0)
        concordance += group_positive * (negative_below + 0.5 * group_negative)
        negative_below += group_negative
    roc_auc = concordance / (positive_weight * negative_weight)

    weighted_squared_error = 0.0
    weighted_log_loss = 0.0
    for label, probability, weight in zip(labels, probabilities, weights, strict=True):
        if weight == 0:
            continue
        bounded = min(1.0 - _PROBABILITY_EPSILON, max(_PROBABILITY_EPSILON, probability))
        weighted_squared_error += weight * (probability - label) ** 2
        weighted_log_loss -= weight * (
            label * math.log(bounded) + (1 - label) * math.log1p(-bounded)
        )
    brier_score = weighted_squared_error / total_weight
    log_loss = weighted_log_loss / total_weight

    non_empty_score_groups = sum(
        any(weights[index] > 0 for index in indices) for _, indices in probability_groups
    )
    target_bins = min(15, total_weight, non_empty_score_groups)
    target_size = total_weight / target_bins
    calibration_bins: list[CalibrationBin] = []
    current_indices: list[int] = []
    current_weight = 0
    accumulated_weight = 0
    for group_index, (_, indices) in enumerate(probability_groups):
        for index in indices:
            if weights[index] > 0:
                current_indices.append(index)
                current_weight += weights[index]
        accumulated_weight += sum(weights[index] for index in indices)
        remaining_groups = len(probability_groups) - group_index - 1
        remaining_bins = target_bins - len(calibration_bins) - 1
        if (
            current_weight > 0
            and current_weight >= target_size
            and remaining_groups >= remaining_bins
            and remaining_bins > 0
        ):
            calibration_bins.append(
                _make_calibration_bin(labels, probabilities, weights, current_indices)
            )
            current_indices = []
            current_weight = 0
            target_size = (total_weight - accumulated_weight) / max(
                1, target_bins - len(calibration_bins)
            )
    if current_indices:
        calibration_bins.append(
            _make_calibration_bin(labels, probabilities, weights, current_indices)
        )
    ece = sum(item.rows / total_weight * item.absolute_gap for item in calibration_bins)
    intercept, slope = _calibration_coefficients(labels, probabilities, weights)
    values: dict[str, float | None] = {
        "average_precision": average_precision,
        "roc_auc": roc_auc,
        "gini": 2.0 * roc_auc - 1.0,
        "brier_score": brier_score,
        "log_loss": log_loss,
        "ece": ece,
        "calibration_intercept": intercept,
        "calibration_slope": slope,
    }
    return values, tuple(calibration_bins)


def _make_calibration_bin(
    labels: Sequence[int],
    probabilities: Sequence[float],
    weights: Sequence[int],
    indices: Sequence[int],
) -> CalibrationBin:
    total = sum(weights[index] for index in indices)
    positives = sum(weights[index] for index in indices if labels[index] == 1)
    probability_sum = sum(weights[index] * probabilities[index] for index in indices)
    mean_probability = probability_sum / total
    prevalence = positives / total
    return CalibrationBin(
        rows=total,
        positives=positives,
        mean_probability=mean_probability,
        observed_prevalence=prevalence,
        absolute_gap=abs(mean_probability - prevalence),
    )


def compute_binary_metrics(labels: Sequence[int], probabilities: Sequence[float]) -> BinaryMetrics:
    """Compute AP, ROC-AUC/Gini, Brier, Log Loss and equal-frequency ECE."""

    checked_labels, checked_probabilities = _validate_inputs(labels, probabilities)
    groups = _probability_groups(checked_labels, checked_probabilities)
    values, bins = _metrics_with_weights(
        checked_labels, checked_probabilities, [1] * len(checked_labels), groups
    )
    return BinaryMetrics(
        average_precision=_required_metric(values, "average_precision"),
        roc_auc=_required_metric(values, "roc_auc"),
        gini=_required_metric(values, "gini"),
        brier_score=_required_metric(values, "brier_score"),
        log_loss=_required_metric(values, "log_loss"),
        ece=_required_metric(values, "ece"),
        calibration_intercept=(
            None
            if values["calibration_intercept"] is None
            else float(values["calibration_intercept"])
        ),
        calibration_slope=(
            None if values["calibration_slope"] is None else float(values["calibration_slope"])
        ),
        calibration_bins=bins,
    )


def _percentile(values: Sequence[float], probability: float) -> float:
    ordered = sorted(values)
    if not ordered:
        raise ValueError("cannot compute percentile for an empty sample")
    position = (len(ordered) - 1) * probability
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    fraction = position - lower
    return ordered[lower] * (1.0 - fraction) + ordered[upper] * fraction


def _required_metric(values: Mapping[str, float | None], name: str) -> float:
    value = values[name]
    if value is None:
        raise AssertionError(f"metric {name} must be present")
    return value


def paired_group_bootstrap(
    labels: Sequence[int],
    probabilities_by_model: Mapping[str, Sequence[float]],
    group_ids: Sequence[str],
    *,
    reference_model_id: str,
    replicates: int = 2000,
    seed: int = 20261214,
) -> GroupBootstrapReport:
    """Paired percentile intervals, resampling whole canonical-vector groups.

    Each bootstrap replicate samples the same groups for every candidate. A
    multiplicity weight represents a group's number of appearances, avoiding
    copying row-level data. Groups are not interpreted as verified borrowers.
    """

    if replicates < 100:
        raise ValueError("at least 100 bootstrap replicates are required")
    if len(labels) == 0 or len(labels) != len(group_ids):
        raise ValueError("labels and group IDs must have the same non-zero length")
    if not probabilities_by_model or reference_model_id not in probabilities_by_model:
        raise ValueError("reference model must exist in probabilities_by_model")
    checked_labels, _ = _validate_inputs(labels, next(iter(probabilities_by_model.values())))
    checked_probabilities: dict[str, list[float]] = {}
    for model_id, probability_values in probabilities_by_model.items():
        _, checked = _validate_inputs(checked_labels, probability_values)
        checked_probabilities[model_id] = checked
    if any(
        not isinstance(group, str) or re.fullmatch(r"[0-9a-f]{64}", group) is None
        for group in group_ids
    ):
        raise ValueError("group IDs must be lowercase SHA-256 canonical-vector digests")

    group_rows: dict[str, list[int]] = defaultdict(list)
    for index, group_id in enumerate(group_ids):
        group_rows[group_id].append(index)
    groups = list(group_rows)
    positive_groups = sum(
        any(checked_labels[index] == 1 for index in group_rows[group]) for group in groups
    )
    negative_groups = sum(
        any(checked_labels[index] == 0 for index in group_rows[group]) for group in groups
    )
    if positive_groups < 2 or negative_groups < 2:
        raise ValueError("group bootstrap requires at least two groups per class")

    probability_groups = {
        model_id: _probability_groups(checked_labels, probabilities)
        for model_id, probabilities in checked_probabilities.items()
    }
    metric_samples: dict[str, dict[str, list[float]]] = {
        model_id: {
            name: []
            for name in METRIC_NAMES
            if name not in {"calibration_intercept", "calibration_slope"}
        }
        for model_id in checked_probabilities
    }
    paired_samples: dict[str, dict[str, list[float]]] = {
        model_id: {
            name: []
            for name in METRIC_NAMES
            if name not in {"calibration_intercept", "calibration_slope"}
        }
        for model_id in checked_probabilities
        if model_id != reference_model_id
    }

    rng = random.Random(seed)
    completed = 0
    rejected = 0
    while completed < replicates:
        if rejected > replicates * 20:
            raise RuntimeError("too many bootstrap samples lacked both classes")
        draw = rng.choices(groups, k=len(groups))
        multiplicities: dict[str, int] = defaultdict(int)
        for group in draw:
            multiplicities[group] += 1
        weights = [multiplicities[group] for group in group_ids]
        weighted_positive = sum(
            weight for label, weight in zip(checked_labels, weights, strict=True) if label == 1
        )
        weighted_total = sum(weights)
        if weighted_positive in (0, weighted_total):
            rejected += 1
            continue

        replicate_values: dict[str, dict[str, float | None]] = {}
        for model_id, probabilities in checked_probabilities.items():
            metric_values, _ = _metrics_with_weights(
                checked_labels, probabilities, weights, probability_groups[model_id]
            )
            replicate_values[model_id] = metric_values
            for name in metric_samples[model_id]:
                metric_value = metric_values[name]
                if metric_value is not None:
                    metric_samples[model_id][name].append(metric_value)
        reference_values = replicate_values[reference_model_id]
        for model_id, samples in paired_samples.items():
            for name in samples:
                value = replicate_values[model_id][name]
                reference_value = reference_values[name]
                if value is not None and reference_value is not None:
                    samples[name].append(value - reference_value)
        completed += 1

    intervals: dict[str, dict[str, ConfidenceInterval | None]] = {}
    for model_id, samples in metric_samples.items():
        intervals[model_id] = {
            name: (
                ConfidenceInterval(_percentile(values, 0.025), _percentile(values, 0.975))
                if values
                else None
            )
            for name, values in samples.items()
        }
    differences: dict[str, dict[str, ConfidenceInterval | None]] = {}
    for model_id, samples in paired_samples.items():
        differences[model_id] = {
            name: (
                ConfidenceInterval(_percentile(values, 0.025), _percentile(values, 0.975))
                if values
                else None
            )
            for name, values in samples.items()
        }
    return GroupBootstrapReport(
        seed=seed,
        requested_replicates=replicates,
        completed_replicates=completed,
        rejected_replicates=rejected,
        group_count=len(groups),
        positive_group_count=positive_groups,
        reference_model_id=reference_model_id,
        metric_intervals=intervals,
        paired_difference_intervals=differences,
    )
