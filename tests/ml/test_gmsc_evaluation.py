from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from creditshield.adapters.modeling.evaluation import (
    _subgroup_metrics,
    _weighted_score_metrics,
    paired_group_bootstrap_numpy,
)
from creditshield.adapters.modeling.metrics import compute_binary_metrics


def test_vectorized_weighted_metrics_match_reference_metrics_without_reweighting() -> None:
    rng = np.random.default_rng(20261214)
    labels = rng.integers(0, 2, size=1000, dtype=np.int8)
    probabilities = np.round(rng.random(1000), 2)
    unique_scores, score_codes = np.unique(probabilities, return_inverse=True)

    actual = _weighted_score_metrics(
        labels,
        probabilities,
        np.ones(len(labels), dtype=np.float64),
        score_codes,
        unique_scores,
    )
    expected = compute_binary_metrics(labels.tolist(), probabilities.tolist()).numeric_values()

    for metric in ("average_precision", "roc_auc", "gini", "brier_score", "log_loss", "ece"):
        assert actual[metric] == pytest.approx(expected[metric], abs=1e-12)


def test_paired_group_bootstrap_is_reproducible_and_returns_all_candidate_comparisons() -> None:
    rng = np.random.default_rng(7331)
    rows = 500
    labels = rng.integers(0, 2, size=rows, dtype=np.int8)
    base = np.clip(0.1 + 0.75 * labels + rng.normal(0, 0.18, size=rows), 0.001, 0.999)
    better = np.clip(base + rng.normal(0, 0.01, size=rows), 0.001, 0.999)
    groups = [f"{index // 2:064x}" for index in range(rows)]
    models = {"prior": np.full(rows, float(labels.mean())), "lr": base, "tree": better}

    first = paired_group_bootstrap_numpy(
        labels.tolist(),
        {name: values.tolist() for name, values in models.items()},
        groups,
        reference_model_id="prior",
        replicates=100,
        seed=17,
    )
    second = paired_group_bootstrap_numpy(
        labels.tolist(),
        {name: values.tolist() for name, values in models.items()},
        groups,
        reference_model_id="prior",
        replicates=100,
        seed=17,
    )

    assert first == second
    assert first["completed_replicates"] == 100
    assert first["group_count"] == 250
    assert set(first["metric_intervals"]) == {"prior", "lr", "tree"}
    assert set(first["paired_difference_intervals_vs_reference"]) == {"lr", "tree"}


def test_paired_group_bootstrap_rejects_misaligned_inputs_and_missing_groups() -> None:
    labels = [0, 1, 0, 1]
    probabilities = [0.1, 0.9, 0.2, 0.8]
    groups = ["a" * 64, "b" * 64, "c" * 64, "d" * 64]
    with pytest.raises(ValueError, match="aligned"):
        paired_group_bootstrap_numpy(
            labels,
            {"model": probabilities[:-1]},
            groups,
            reference_model_id="model",
            replicates=100,
        )


@pytest.mark.parametrize("labels", [[0, 1, 0.5, 1], [0, 256, 1, 0]])
def test_paired_group_bootstrap_rejects_labels_before_integer_cast(labels) -> None:
    groups = [f"{index:064x}" for index in range(4)]

    with pytest.raises(ValueError, match="binary 0/1"):
        paired_group_bootstrap_numpy(
            labels,
            {"model": [0.1, 0.9, 0.2, 0.8]},
            groups,
            reference_model_id="model",
            replicates=100,
        )


def test_paired_group_bootstrap_rejects_group_ids_before_fixed_width_array_truncation() -> None:
    labels = [0, 1, 0, 1]
    probabilities = [0.1, 0.9, 0.2, 0.8]
    groups = ["a" * 64, "b" * 65, "c" * 64, "d" * 64]

    with pytest.raises(ValueError, match="lowercase SHA-256"):
        paired_group_bootstrap_numpy(
            labels,
            {"model": probabilities},
            groups,
            reference_model_id="model",
            replicates=100,
        )
    with pytest.raises(ValueError, match="SHA-256"):
        paired_group_bootstrap_numpy(
            labels,
            {"model": probabilities},
            ["not-a-digest"] * 4,
            reference_model_id="model",
            replicates=100,
        )


def test_subgroup_report_marks_small_bins_insufficient_and_keeps_aggregate_metrics() -> None:
    rng = np.random.default_rng(20261214)
    rows = 6000
    labels = rng.integers(0, 2, size=rows, dtype=np.int8)
    probabilities = np.clip(0.1 + 0.7 * labels + rng.normal(0, 0.1, size=rows), 0.001, 0.999)
    frame = pd.DataFrame(
        {
            "age": rng.integers(20, 70, size=rows),
            "NumberOfDependents": rng.choice([0, 1, 2, 3, np.nan], size=rows),
            "MonthlyIncome": rng.choice([0.0, 1000.0, 2000.0, np.nan], size=rows),
            "DebtRatio": rng.choice([0.0, 0.4, 1.2, 100.0], size=rows),
            "NumberOfTime30-59DaysPastDueNotWorse": np.zeros(rows),
            "NumberOfTimes90DaysLate": np.zeros(rows),
            "NumberOfTime60-89DaysPastDueNotWorse": np.zeros(rows),
        }
    )
    groups = [f"{index:064x}" for index in range(rows)]

    result = _subgroup_metrics(frame, labels, probabilities, groups)
    records = {record["subgroup"]: record for record in result["groups"]}

    assert result["status"] == "COMPLETED"
    assert records["age=0_anomaly"]["status"] == "INSUFFICIENT_SAMPLE"
    assert records["age_25_34"]["status"] == "REPORTED"
    assert "metrics" in records["age_25_34"]
    assert records["special_96_98_present"]["status"] == "INSUFFICIENT_SAMPLE"
    assert result["minimums"]["canonical_groups"] == 30
