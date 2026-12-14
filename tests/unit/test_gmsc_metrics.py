import hashlib
import math

import pytest

from creditshield.adapters.modeling.metrics import (
    ConfidenceInterval,
    compute_binary_metrics,
    paired_group_bootstrap,
)


def test_perfect_binary_ranking_metrics() -> None:
    result = compute_binary_metrics([0, 1, 0, 1], [0.1, 0.9, 0.2, 0.8])

    assert result.average_precision == 1.0
    assert result.roc_auc == 1.0
    assert result.gini == 1.0
    assert result.brier_score == pytest.approx(0.025)
    assert result.log_loss > 0
    assert result.ece == pytest.approx(0.15)


def test_auc_uses_half_credit_for_tied_scores_and_ap_is_non_trapezoidal() -> None:
    result = compute_binary_metrics([0, 1], [0.5, 0.5])

    assert result.average_precision == pytest.approx(0.5)
    assert result.roc_auc == pytest.approx(0.5)
    assert result.gini == pytest.approx(0.0)
    assert len(result.calibration_bins) == 1


def test_reversed_ranking_has_zero_auc_and_prevalence_average_precision() -> None:
    result = compute_binary_metrics([0, 1], [0.9, 0.1])

    assert result.average_precision == pytest.approx(0.5)
    assert result.roc_auc == 0.0
    assert result.gini == -1.0


def test_ece_equal_frequency_bins_never_split_equal_probability_ties() -> None:
    result = compute_binary_metrics([0, 0, 1, 1], [0.2, 0.2, 0.8, 0.8])

    assert len(result.calibration_bins) == 2
    assert [item.rows for item in result.calibration_bins] == [2, 2]
    assert result.ece == pytest.approx(0.2)


@pytest.mark.parametrize(
    ("labels", "probabilities"),
    [
        ([0, 2], [0.2, 0.8]),
        ([False, True], [0.2, 0.8]),
        ([0, 1], [0.2, float("nan")]),
        ([0, 1], [0.2, float("inf")]),
        ([0, 1], [-0.1, 0.8]),
        ([0, 1], [0.2, 1.1]),
        ([1, 1], [0.2, 0.8]),
        ([0], [0.2, 0.3]),
    ],
)
def test_metric_input_validation(labels: list[object], probabilities: list[float]) -> None:
    with pytest.raises(ValueError):
        compute_binary_metrics(labels, probabilities)  # type: ignore[arg-type]


def test_group_bootstrap_is_reproducible_paired_and_group_level() -> None:
    labels = [int(index % 2 == 0) for index in range(40)]
    groups = [hashlib.sha256(f"canonical-{index // 2}".encode()).hexdigest() for index in range(40)]
    probabilities = [0.7 if label else 0.3 for label in labels]
    weaker = [0.6 if label else 0.4 for label in labels]

    first = paired_group_bootstrap(
        labels,
        {"reference": probabilities, "candidate": weaker},
        groups,
        reference_model_id="reference",
        replicates=200,
        seed=17,
    )
    second = paired_group_bootstrap(
        labels,
        {"reference": probabilities, "candidate": weaker},
        groups,
        reference_model_id="reference",
        replicates=200,
        seed=17,
    )

    assert first == second
    assert first.completed_replicates == 200
    assert first.group_count == 20
    assert first.positive_group_count == 20
    assert first.metric_intervals["reference"]["roc_auc"] is not None
    assert first.paired_difference_intervals["candidate"]["roc_auc"] == ConfidenceInterval(0.0, 0.0)


def test_group_bootstrap_rejects_too_few_class_groups() -> None:
    with pytest.raises(ValueError, match="two groups per class"):
        paired_group_bootstrap(
            [1, 1, 0],
            {"baseline": [0.7, 0.8, 0.1]},
            [
                hashlib.sha256(b"positive-group").hexdigest(),
                hashlib.sha256(b"positive-group").hexdigest(),
                hashlib.sha256(b"negative-group").hexdigest(),
            ],
            reference_model_id="baseline",
            replicates=100,
        )


def test_group_bootstrap_rejects_non_hash_group_identifiers() -> None:
    with pytest.raises(ValueError, match="SHA-256 canonical-vector digests"):
        paired_group_bootstrap(
            [0, 1, 0, 1],
            {"baseline": [0.1, 0.9, 0.2, 0.8]},
            ["borrower-1", "borrower-2", "borrower-3", "borrower-4"],
            reference_model_id="baseline",
            replicates=100,
        )


def test_extreme_probabilities_produce_finite_log_loss() -> None:
    result = compute_binary_metrics([0, 1], [0.0, 1.0])

    assert math.isfinite(result.log_loss)
    assert result.log_loss > 0


def test_binary_metrics_match_sklearn_reference_with_ties_and_extreme_probabilities() -> None:
    labels = [1, 1, 0, 0, 0, 0, 1, 1, 0, 1, 0, 1, 0, 1, 1, 1, 1, 0, 1, 0]
    probabilities = [
        0.1,
        0.9,
        0.8,
        0.0,
        1.0,
        1.0,
        1.0,
        0.5,
        0.0,
        1.0,
        0.9,
        0.5,
        0.5,
        0.1,
        0.5,
        0.5,
        0.0,
        0.5,
        1.0,
        0.2,
    ]

    result = compute_binary_metrics(labels, probabilities)

    # Reference values were generated with scikit-learn 1.10.0.
    assert result.average_precision == pytest.approx(0.5803284950343773)
    assert result.roc_auc == pytest.approx(0.5202020202020202)
    assert result.brier_score == pytest.approx(0.381)
    assert result.log_loss == pytest.approx(6.05677702545497)
