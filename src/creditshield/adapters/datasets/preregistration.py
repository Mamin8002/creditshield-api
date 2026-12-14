"""Validate the frozen GMSC model preregistration without accessing data."""

from __future__ import annotations

import hashlib
import json
import tomllib
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[4]
PLAN_PATH = ROOT / "configs" / "ml" / "gmsc_preregistration.json"
EXPECTED_MODELS = {
    "constant_prevalence",
    "logistic_regression",
    "catboost",
    "lightgbm",
    "xgboost",
    "explainable_boosting_machine",
}
EXPECTED_ML_TOOLCHAIN = {
    "catboost": "1.2.10",
    "interpret": "0.7.8",
    "joblib": "1.6.0",
    "lightgbm": "4.7.0",
    "matplotlib": "3.11.2",
    "numpy": "2.5.5",
    "optuna": "5.1.0",
    "pandas": "3.1.2",
    "scikit-learn": "1.10.0",
    "scipy": "1.18.1",
    "shap": "0.54.1",
    "xgboost-cpu": "3.4.1",
}


def load_plan() -> dict[str, Any]:
    payload = json.loads(PLAN_PATH.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("preregistration root must be a JSON object")
    return payload


def validate_plan(plan: dict[str, Any]) -> None:
    if plan.get("status") != "DRAFT_PENDING_MODEL_OWNER_APPROVAL":
        raise ValueError("plan must remain pending Model Owner approval")
    approval = plan.get("approval", {})
    if approval.get("training_authorized") is not False:
        raise ValueError("training must remain disabled until external gates are approved")
    if approval.get("locked_final_evaluation_authorized") is not False:
        raise ValueError("locked final evaluation must remain disabled")

    data_policy = plan.get("data_policy", {})
    if data_policy.get("payload_access_status") != "BLOCKED_BY_BLK_004_AND_BLK_005":
        raise ValueError("real GMSC payload access must remain fail-closed")

    split = plan.get("split", {})
    ratios = split.get("ratios", {})
    if ratios != {"development": 0.7, "calibration": 0.15, "locked_final": 0.15}:
        raise ValueError("split ratios must stay 70/15/15")
    cv = split.get("development_cv", {})
    if cv.get("algorithm") != "StratifiedGroupKFold" or cv.get("n_splits") != 5:
        raise ValueError("development CV must remain five-fold grouped stratified")
    if cv.get("training_preprocessing_fit_scope") != "training fold only":
        raise ValueError("preprocessing must be fitted inside each training fold")

    models = plan.get("candidate_models", [])
    model_ids = {model.get("id") for model in models}
    if model_ids != EXPECTED_MODELS:
        raise ValueError(f"candidate model set mismatch: {sorted(model_ids)}")
    for model in models:
        if model["id"] != "constant_prevalence" and model.get("tuning_trials") != 20:
            raise ValueError("all tuned model families must have the same 20-trial budget")

    search = plan.get("search", {})
    if search.get("folds_per_trial") != 5 or search.get("maximum_cv_model_fits") != 500:
        raise ValueError("search fit budget does not match 20 trials × 5 families × 5 folds")
    if plan.get("independent_evaluation", {}).get("report") != (
        "aggregate metrics and confidence intervals only; "
        "no row-level predictions, labels or examples"
    ):
        raise ValueError("independent evaluator must emit aggregate-only results")

    toolchain = plan.get("ml_toolchain", {})
    if toolchain.get("python") != ">=3.12,<3.13" or toolchain.get("dependency_group") != "ml":
        raise ValueError("ML toolchain must be isolated in the pinned Python 3.12 ml group")
    if toolchain.get("distributions") != EXPECTED_ML_TOOLCHAIN:
        raise ValueError("pre-registered ML dependency versions differ from the expected set")
    if toolchain.get("training_device") != "CPU":
        raise ValueError("this preregistered run is CPU-only")

    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    declared_group = pyproject.get("dependency-groups", {}).get("ml", [])
    declared_versions: dict[str, str] = {}
    for requirement in declared_group:
        if not isinstance(requirement, str) or "==" not in requirement:
            raise ValueError("all ML dependencies must be exact-version pins")
        package, pinned_version = requirement.split("==", maxsplit=1)
        declared_versions[package] = pinned_version
    if declared_versions != EXPECTED_ML_TOOLCHAIN:
        raise ValueError("pyproject.toml ML group differs from preregistered versions")

    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    locked_versions = {
        package["name"]: package["version"]
        for package in lock.get("package", [])
        if package["name"] in EXPECTED_ML_TOOLCHAIN
    }
    if locked_versions != EXPECTED_ML_TOOLCHAIN:
        raise ValueError("uv.lock ML package versions differ from the preregistered versions")
    lock_digest = hashlib.sha256((ROOT / "uv.lock").read_bytes()).hexdigest()
    if toolchain.get("uv_lock_sha256") != lock_digest:
        raise ValueError("uv.lock SHA-256 differs from the preregistered lock hash")


def main() -> int:
    try:
        plan = load_plan()
        validate_plan(plan)
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        print(f"GMSC preregistration invalid: {exc}")
        return 2
    digest = hashlib.sha256(PLAN_PATH.read_bytes()).hexdigest()
    print(f"GMSC preregistration valid; sha256={digest}")
    lock_digest = hashlib.sha256((ROOT / "uv.lock").read_bytes()).hexdigest()
    print(f"ML dependency lock sha256={lock_digest}")
    print("status=DRAFT_PENDING_MODEL_OWNER_APPROVAL; training_authorized=false")
    print("No dataset files were opened. This command does not authorize model training.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
