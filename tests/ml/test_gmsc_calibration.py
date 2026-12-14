from __future__ import annotations

import numpy as np
import pytest

from creditshield.adapters.modeling import calibration


def test_crossfit_calibrator_fits_only_the_other_four_development_folds(
    monkeypatch,
) -> None:
    rows = 500
    labels = np.asarray([index % 2 for index in range(rows)], dtype=np.int8)
    probabilities = np.where(labels == 1, 0.7, 0.3).astype(np.float64)
    fold_ids = np.arange(rows, dtype=np.int8) % 5
    fit_calls: list[tuple[np.ndarray, np.ndarray]] = []

    def fake_fit(method: str, train_labels: np.ndarray, train_probabilities: np.ndarray):
        assert method == "sigmoid_platt"
        fit_calls.append((train_labels.copy(), train_probabilities.copy()))
        return object()

    def identity_apply(method: str, calibrator: object, values: np.ndarray) -> np.ndarray:
        assert method == "sigmoid_platt"
        assert calibrator is not None
        return values

    monkeypatch.setattr(calibration, "_fit_calibrator", fake_fit)
    monkeypatch.setattr(calibration, "apply_calibrator", identity_apply)

    result = calibration.cross_fitted_calibration(labels, probabilities, fold_ids)

    assert len(fit_calls) == 5
    for fold_number, (train_labels, train_probabilities) in enumerate(fit_calls):
        train_mask = fold_ids != fold_number
        assert np.array_equal(train_labels, labels[train_mask])
        assert np.array_equal(train_probabilities, probabilities[train_mask])
    assert result["selected_method"] == "none"
    assert np.array_equal(result["selected_oof_probabilities"], probabilities)
    assert result["methods"]["isotonic"]["eligible"] is False


def test_sigmoid_and_isotonic_final_calibrators_fit_on_supplied_calibration_rows() -> None:
    labels = np.asarray([0, 1] * 5000, dtype=np.int8)
    probabilities = np.linspace(0.01, 0.99, len(labels), dtype=np.float64)

    sigmoid = calibration.fit_final_calibrator("sigmoid_platt", labels, probabilities)
    isotonic = calibration.fit_final_calibrator("isotonic", labels, probabilities)

    sigmoid_values = calibration.apply_calibrator("sigmoid_platt", sigmoid, probabilities)
    isotonic_values = calibration.apply_calibrator("isotonic", isotonic, probabilities)
    assert np.isfinite(sigmoid_values).all()
    assert np.isfinite(isotonic_values).all()
    assert ((sigmoid_values >= 0.0) & (sigmoid_values <= 1.0)).all()
    assert ((isotonic_values >= 0.0) & (isotonic_values <= 1.0)).all()


def test_isotonic_final_fit_rejects_small_calibration_set() -> None:
    labels = np.asarray([0, 1] * 100, dtype=np.int8)
    probabilities = np.linspace(0.01, 0.99, len(labels), dtype=np.float64)

    try:
        calibration.fit_final_calibrator("isotonic", labels, probabilities)
    except ValueError as exc:
        assert "at least 10000 rows and 500 positives" in str(exc)
    else:
        raise AssertionError("isotonic must reject a calibration set below its frozen minimum")


@pytest.mark.parametrize("labels", [[0, 1, 0.5, 1], [0, 1, 256, 1], [False, True, False, True]])
def test_crossfit_rejects_labels_that_would_be_changed_by_integer_cast(labels) -> None:
    with pytest.raises(ValueError, match="binary 0/1"):
        calibration.cross_fitted_calibration(
            np.asarray(labels),
            np.asarray([0.1, 0.9, 0.2, 0.8]),
            np.asarray([0, 1, 2, 3]),
        )


@pytest.mark.parametrize("fold_ids", [[256, 1, 2, 3, 4], [0.5, 1, 2, 3, 4]])
def test_crossfit_rejects_noncanonical_fold_ids_before_integer_cast(fold_ids) -> None:
    labels = np.asarray([0, 1, 0, 1, 0])
    probabilities = np.asarray([0.1, 0.9, 0.2, 0.8, 0.3])

    with pytest.raises(ValueError, match="fold IDs"):
        calibration.cross_fitted_calibration(labels, probabilities, np.asarray(fold_ids))


def test_final_calibrator_rejects_nonbinary_labels_before_fit() -> None:
    with pytest.raises(ValueError, match="binary 0/1"):
        calibration.fit_final_calibrator(
            "sigmoid_platt",
            np.asarray([0, 1, 0.5, 1]),
            np.asarray([0.1, 0.9, 0.2, 0.8]),
        )


def _calibration_result(
    method: str,
    *,
    log_loss: float,
    brier: float,
    eligible: bool = True,
) -> calibration.CalibrationMethodResult:
    return calibration.CalibrationMethodResult(
        method=method,
        eligible=eligible,
        reason=None if eligible else "synthetic ineligible fixture",
        probabilities=np.asarray([0.2, 0.8]),
        metrics={"log_loss": log_loss, "brier_score": brier},
        fold_metrics=(),
    )


def test_calibration_selection_keeps_none_when_log_loss_worsens_outside_tie_band() -> None:
    results = {
        "none": _calibration_result("none", log_loss=0.30, brier=0.10),
        "sigmoid_platt": _calibration_result("sigmoid_platt", log_loss=0.32, brier=0.08),
        "isotonic": _calibration_result("isotonic", log_loss=0.34, brier=0.07, eligible=False),
    }

    selected, _ = calibration._select_calibration_method(results)

    assert selected == "none"


def test_calibration_selection_uses_brier_only_inside_log_loss_tie_band() -> None:
    results = {
        "none": _calibration_result("none", log_loss=0.30, brier=0.10),
        "sigmoid_platt": _calibration_result("sigmoid_platt", log_loss=0.304, brier=0.098),
        "isotonic": _calibration_result("isotonic", log_loss=0.34, brier=0.07, eligible=False),
    }

    selected, _ = calibration._select_calibration_method(results)

    assert selected == "sigmoid_platt"


def test_calibration_selection_uses_material_log_loss_improvement() -> None:
    results = {
        "none": _calibration_result("none", log_loss=0.30, brier=0.10),
        "sigmoid_platt": _calibration_result("sigmoid_platt", log_loss=0.294, brier=0.101),
        "isotonic": _calibration_result("isotonic", log_loss=0.34, brier=0.07, eligible=False),
    }

    selected, _ = calibration._select_calibration_method(results)

    assert selected == "sigmoid_platt"
