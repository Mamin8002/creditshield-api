"""Leakage-safe development cross-fit calibration for GMSC risk models."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np
from sklearn.isotonic import IsotonicRegression  # type: ignore[import-untyped]
from sklearn.linear_model import LogisticRegression  # type: ignore[import-untyped]

from creditshield.adapters.modeling.metrics import compute_binary_metrics

CALIBRATION_METHODS = ("none", "sigmoid_platt", "isotonic")
MIN_ISOTONIC_ROWS = 10_000
MIN_ISOTONIC_POSITIVES = 500


@dataclass(frozen=True, slots=True)
class CalibrationMethodResult:
    method: str
    eligible: bool
    reason: str | None
    probabilities: np.ndarray | None
    metrics: dict[str, float | None] | None
    fold_metrics: tuple[dict[str, float | int | None], ...]


def _bounded_probabilities(probabilities: np.ndarray) -> np.ndarray:
    values = np.asarray(probabilities, dtype=np.float64)
    if values.ndim != 1 or not np.isfinite(values).all():
        raise ValueError("calibration probabilities must be a finite one-dimensional array")
    if np.any((values < 0.0) | (values > 1.0)):
        raise ValueError("calibration probabilities must be in [0, 1]")
    return np.clip(values, 1e-12, 1.0 - 1e-12)


def _binary_labels(labels: np.ndarray) -> np.ndarray:
    values = np.asarray(labels)
    if (
        values.ndim != 1
        or not np.issubdtype(values.dtype, np.number)
        or not np.isfinite(values).all()
        or not np.isin(values, (0, 1)).all()
    ):
        raise ValueError("calibration labels must be a one-dimensional binary 0/1 vector")
    return values.astype(np.int8)


def _fold_ids(fold_ids: np.ndarray) -> np.ndarray:
    values = np.asarray(fold_ids)
    if (
        values.ndim != 1
        or not np.issubdtype(values.dtype, np.number)
        or not np.isfinite(values).all()
        or not np.equal(values, np.floor(values)).all()
        or not np.isin(values, (0, 1, 2, 3, 4)).all()
    ):
        raise ValueError("calibration fold IDs must be integer values from 0 through 4")
    return values.astype(np.int8)


def _logit(probabilities: np.ndarray) -> np.ndarray:
    bounded = _bounded_probabilities(probabilities)
    return np.log(bounded / (1.0 - bounded)).reshape(-1, 1)


def _fit_calibrator(
    method: str,
    labels: np.ndarray,
    probabilities: np.ndarray,
) -> Any | None:
    checked = _bounded_probabilities(probabilities)
    checked_labels = _binary_labels(labels)
    if len(checked_labels) != len(checked) or set(np.unique(checked_labels).tolist()) != {0, 1}:
        raise ValueError("calibration fit requires aligned rows and both label classes")
    if method == "none":
        return None
    if method == "sigmoid_platt":
        model = LogisticRegression(
            alpha=1e-6,
            l1_ratio=0.0,
            solver="lbfgs",
            max_iter=2000,
            random_state=7331,
        )
        model.fit(_logit(checked), checked_labels)
        return model
    if method == "isotonic":
        if (
            len(checked_labels) < MIN_ISOTONIC_ROWS
            or int(checked_labels.sum()) < MIN_ISOTONIC_POSITIVES
        ):
            raise ValueError("isotonic calibration requires at least 10000 rows and 500 positives")
        model = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip")
        model.fit(checked, checked_labels)
        return model
    raise ValueError(f"unsupported calibration method: {method}")


def apply_calibrator(method: str, calibrator: Any | None, probabilities: np.ndarray) -> np.ndarray:
    checked = _bounded_probabilities(probabilities)
    if method == "none":
        calibrated = checked
    elif method == "sigmoid_platt":
        if calibrator is None:
            raise ValueError("sigmoid calibration artifact is missing")
        calibrated = calibrator.predict_proba(_logit(checked))[:, 1]
    elif method == "isotonic":
        if calibrator is None:
            raise ValueError("isotonic calibration artifact is missing")
        calibrated = calibrator.predict(checked)
    else:
        raise ValueError(f"unsupported calibration method: {method}")
    return np.clip(np.asarray(calibrated, dtype=np.float64), 0.0, 1.0)


def _method_metrics(
    labels: np.ndarray,
    probabilities: np.ndarray,
    fold_ids: np.ndarray,
) -> tuple[dict[str, float | None], tuple[dict[str, float | int | None], ...]]:
    fold_results: list[dict[str, float | int | None]] = []
    for fold_number in range(5):
        mask = fold_ids == fold_number
        metrics = compute_binary_metrics(
            labels[mask].astype(int).tolist(), probabilities[mask].tolist()
        )
        fold_results.append({"fold": fold_number + 1, **metrics.numeric_values()})
    means: dict[str, float | None] = {}
    for name in fold_results[0]:
        if name == "fold":
            continue
        values = [fold[name] for fold in fold_results]
        present = [value for value in values if value is not None]
        means[name] = (
            float(np.mean([float(value) for value in present])) if len(present) == 5 else None
        )
    pooled = compute_binary_metrics(labels.astype(int).tolist(), probabilities.tolist())
    means["pooled_average_precision"] = pooled.average_precision
    means["pooled_roc_auc"] = pooled.roc_auc
    means["pooled_gini"] = pooled.gini
    means["pooled_brier_score"] = pooled.brier_score
    means["pooled_log_loss"] = pooled.log_loss
    means["pooled_ece"] = pooled.ece
    return means, tuple(fold_results)


def _select_calibration_method(
    results: Mapping[str, CalibrationMethodResult],
) -> tuple[str, list[str]]:
    """Apply the preregistered Log Loss primary rule and bounded simplicity tie-break."""

    selected_method = "none"
    selected = results[selected_method]
    if selected.metrics is None:
        raise ValueError("uncalibrated reference metrics are unavailable")
    trace: list[str] = []

    def metric_value(method: str, name: str) -> float:
        values = results[method].metrics
        value = values.get(name) if values is not None else None
        if value is None:
            raise ValueError(f"calibration metric {name} is unavailable for {method}")
        return float(value)

    for method in ("sigmoid_platt", "isotonic"):
        candidate = results[method]
        if not candidate.eligible or candidate.metrics is None:
            trace.append(f"{method}: ineligible ({candidate.reason})")
            continue
        current_log_loss = metric_value(selected_method, "log_loss")
        candidate_log_loss = metric_value(method, "log_loss")
        log_loss_improvement = current_log_loss - candidate_log_loss
        brier_improvement = metric_value(selected_method, "brier_score") - metric_value(
            method, "brier_score"
        )
        if log_loss_improvement >= 0.005:
            selected_method = method
            selected = candidate
            trace.append(f"{method}: selected; Log Loss improved by at least 0.005")
        elif log_loss_improvement > -0.005 and brier_improvement >= 0.001:
            selected_method = method
            selected = candidate
            trace.append(
                f"{method}: selected; Log Loss is within the 0.005 tie band and "
                "Brier improved by at least 0.001"
            )
        else:
            trace.append(f"{method}: simpler existing method preferred")
    return selected_method, trace


def cross_fitted_calibration(
    labels: np.ndarray,
    probabilities: np.ndarray,
    fold_ids: np.ndarray,
) -> dict[str, Any]:
    """Evaluate calibration methods using other OOF folds to fit each calibrator."""

    checked_labels = _binary_labels(labels)
    checked_probabilities = _bounded_probabilities(probabilities)
    checked_folds = _fold_ids(fold_ids)
    if (
        checked_labels.ndim != 1
        or len(checked_labels) != len(checked_probabilities)
        or len(checked_labels) != len(checked_folds)
        or set(np.unique(checked_labels).tolist()) != {0, 1}
        or set(np.unique(checked_folds).tolist()) != set(range(5))
    ):
        raise ValueError("calibration requires aligned labels/probabilities and exactly five folds")

    no_calibration, no_calibration_folds = _method_metrics(
        checked_labels, checked_probabilities, checked_folds
    )
    results: dict[str, CalibrationMethodResult] = {
        "none": CalibrationMethodResult(
            method="none",
            eligible=True,
            reason=None,
            probabilities=checked_probabilities.copy(),
            metrics=no_calibration,
            fold_metrics=no_calibration_folds,
        )
    }
    for method in ("sigmoid_platt", "isotonic"):
        if method == "isotonic":
            minimum_train_rows = min(int(np.sum(checked_folds != fold)) for fold in range(5))
            minimum_train_positives = min(
                int(checked_labels[checked_folds != fold].sum()) for fold in range(5)
            )
            if (
                minimum_train_rows < MIN_ISOTONIC_ROWS
                or minimum_train_positives < MIN_ISOTONIC_POSITIVES
            ):
                results[method] = CalibrationMethodResult(
                    method=method,
                    eligible=False,
                    reason="cross-fit training folds do not meet isotonic minimum sample rules",
                    probabilities=None,
                    metrics=None,
                    fold_metrics=(),
                )
                continue
        calibrated = np.full(len(checked_labels), np.nan, dtype=np.float64)
        try:
            for fold_number in range(5):
                train_mask = checked_folds != fold_number
                validation_mask = checked_folds == fold_number
                calibrator = _fit_calibrator(
                    method,
                    checked_labels[train_mask],
                    checked_probabilities[train_mask],
                )
                calibrated[validation_mask] = apply_calibrator(
                    method, calibrator, checked_probabilities[validation_mask]
                )
        except (ValueError, FloatingPointError, ArithmeticError) as exc:
            results[method] = CalibrationMethodResult(
                method=method,
                eligible=False,
                reason=f"{type(exc).__name__}: {str(exc)[:240]}",
                probabilities=None,
                metrics=None,
                fold_metrics=(),
            )
            continue
        if np.isnan(calibrated).any():
            raise AssertionError("cross-fitted calibrator did not predict every development row")
        metrics, fold_metrics = _method_metrics(checked_labels, calibrated, checked_folds)
        results[method] = CalibrationMethodResult(
            method=method,
            eligible=True,
            reason=None,
            probabilities=calibrated,
            metrics=metrics,
            fold_metrics=fold_metrics,
        )

    none_metrics = results["none"].metrics
    assert none_metrics is not None
    for method in ("sigmoid_platt", "isotonic"):
        candidate = results[method]
        if not candidate.eligible or candidate.metrics is None:
            continue
        no_calibration_ap = none_metrics.get("average_precision")
        candidate_ap = candidate.metrics.get("average_precision")
        no_calibration_brier = none_metrics.get("brier_score")
        candidate_brier = candidate.metrics.get("brier_score")
        ece = candidate.metrics["ece"]
        if (
            not isinstance(no_calibration_ap, int | float)
            or not isinstance(candidate_ap, int | float)
            or not isinstance(no_calibration_brier, int | float)
            or not isinstance(candidate_brier, int | float)
            or ece is None
            or ece > 0.02
        ):
            results[method] = CalibrationMethodResult(
                method=method,
                eligible=False,
                reason="candidate failed the AP/Brier/ECE guardrail",
                probabilities=None,
                metrics=None,
                fold_metrics=(),
            )
            continue
        ap_drop = no_calibration_ap - candidate_ap
        brier_increase = candidate_brier - no_calibration_brier
        if ap_drop > 0.001 or brier_increase > 0.002:
            results[method] = CalibrationMethodResult(
                method=method,
                eligible=False,
                reason="candidate failed the AP/Brier/ECE guardrail",
                probabilities=None,
                metrics=None,
                fold_metrics=(),
            )

    selected_method, selection_rule = _select_calibration_method(results)
    selected = results[selected_method]

    assert selected.metrics is not None and selected.probabilities is not None
    return {
        "selected_method": selected_method,
        "selection_rule_trace": selection_rule,
        "methods": {
            method: {
                "eligible": value.eligible,
                "reason": value.reason,
                "metrics": value.metrics,
                "fold_metrics": list(value.fold_metrics),
            }
            for method, value in results.items()
        },
        "selected_oof_probabilities": selected.probabilities,
    }


def fit_final_calibrator(method: str, labels: np.ndarray, probabilities: np.ndarray) -> Any | None:
    """Fit the frozen calibrator method on the separate calibration pack only."""

    return _fit_calibrator(method, labels, probabilities)
