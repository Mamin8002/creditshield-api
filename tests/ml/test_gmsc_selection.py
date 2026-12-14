from __future__ import annotations

from typing import Any

from creditshield.adapters.datasets.preregistration import load_plan
from creditshield.adapters.modeling.training import _select_development_candidate


def _family(
    ap: float,
    *,
    auc: float = 0.80,
    brier: float = 0.10,
    log_loss: float = 0.30,
    ece: float = 0.01,
    ap_std: float = 0.01,
    status: str = "SUCCESS",
) -> dict[str, Any]:
    metrics = {
        "average_precision": ap,
        "roc_auc": auc,
        "brier_score": brier,
        "log_loss": log_loss,
        "ece": ece,
    }
    return {
        "status": status,
        "cv_ap_mean_calibrated": ap,
        "cv_ap_std_calibrated": ap_std,
        "calibration": {
            "selected_method": "none",
            "methods": {"none": {"eligible": True, "metrics": metrics}},
        },
        "calibrated_cv_metrics": metrics,
    }


def test_candidate_selection_applies_complex_model_gain_and_selection_gates() -> None:
    results = {
        "constant_prevalence": {"status": "SUCCESS", "cv_ap_mean": 0.07},
        "logistic_regression": _family(0.08),
        "catboost": _family(0.084, auc=0.806, brier=0.101, log_loss=0.305, ece=0.018),
        "lightgbm": _family(0.079),
        "xgboost": _family(0.082, ap_std=0.02),
        "explainable_boosting_machine": _family(0.083, ece=0.03),
    }

    selection = _select_development_candidate(results, load_plan())

    assert selection["status"] == "SELECTED_FOR_POST_CV_ANALYSIS"
    assert selection["selected_model"] == "catboost"
    assert selection["candidates"]["xgboost"]["eligible"] is False
    assert selection["candidates"]["explainable_boosting_machine"]["eligible"] is False


def test_candidate_selection_prefers_logistic_in_the_ap_tie_band() -> None:
    results = {
        "constant_prevalence": {"status": "SUCCESS", "cv_ap_mean": 0.07},
        "logistic_regression": _family(0.08),
        "explainable_boosting_machine": _family(0.08200000000001),
    }

    selection = _select_development_candidate(results, load_plan())

    assert selection["selected_model"] == "logistic_regression"
    assert selection["tie_candidates"] == [
        "logistic_regression",
        "explainable_boosting_machine",
    ]


def test_candidate_selection_returns_no_candidate_when_every_family_fails_a_gate() -> None:
    results = {
        "constant_prevalence": {"status": "SUCCESS", "cv_ap_mean": 0.07},
        "logistic_regression": _family(0.08, ap_std=0.03),
        "catboost": _family(0.09, ece=0.05),
    }

    selection = _select_development_candidate(results, load_plan())

    assert selection["status"] == "NO_RELEASE_CANDIDATE"
    assert selection["selected_model"] is None
