"""Validate the frozen GMSC model preregistration without accessing data."""

from __future__ import annotations

import hashlib
import json
import re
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
    "xlrd": "2.0.2",
}
_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
_SHA256_REFERENCE_RE = re.compile(r"sha256:[0-9a-f]{64}\Z")
_DRAFT_PERMISSIONS = {
    "archive SHA-256 and ZIP central-directory metadata",
    "synthetic fixtures for tests",
    "code and preregistration review",
}


def load_plan() -> dict[str, Any]:
    payload = json.loads(PLAN_PATH.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("preregistration root must be a JSON object")
    return payload


def require_gmsc_payload_access(plan: dict[str, Any]) -> None:
    """Fail closed on local approval state and require all three evidence references.

    This validates the frozen plan's structure and references only. It does not
    authenticate signatures or prove OS-level ACL/mount isolation; BLK-004/005
    still require independent verification by the designated owners/operators.
    """

    validate_plan(plan)
    approval = plan["approval"]
    if plan["status"] != "APPROVED_LOCAL_HACKATHON_RESEARCH":
        raise PermissionError(
            "GMSC payload access is blocked by BLK-004/005/011; "
            "metadata-only archive audit and synthetic tests remain available"
        )
    if approval["training_authorized"] is not True:
        raise PermissionError("GMSC training is not authorized by the approved plan")
    if approval["locked_final_evaluation_authorized"] is not True:
        raise PermissionError("locked-final evaluation is not authorized by the approved plan")


def validate_plan(plan: dict[str, Any]) -> None:
    status = plan.get("status")
    approval = plan.get("approval", {})
    data_policy = plan.get("data_policy", {})
    local_authorization = approval.get("project_owner_authorization", {})
    if local_authorization.get("status") != "APPROVED_BY_USER":
        raise ValueError("local hackathon training requires explicit project-owner approval")
    if local_authorization.get("scope") != "LOCAL_HACKATHON_RESEARCH_ONLY":
        raise ValueError("local hackathon approval must be narrowly scoped")
    if local_authorization.get("commercial_use") is not False:
        raise ValueError("local hackathon approval must not authorize commercial use")
    if local_authorization.get("bank_decision_use") is not False:
        raise ValueError("local hackathon approval must not authorize bank decisions")
    if local_authorization.get("locked_final_evaluation") != (
        "USER_AUTHORIZED_ONE_TIME_AFTER_FREEZE"
    ):
        raise ValueError("local locked-final evaluation requires explicit user authorization")
    if status == "DRAFT_PENDING_MODEL_OWNER_APPROVAL":
        if approval.get("training_authorized") is not False:
            raise ValueError("training must remain disabled while the plan is pending")
        if approval.get("locked_final_evaluation_authorized") is not False:
            raise ValueError("locked final evaluation must remain disabled in a draft plan")
        if data_policy.get("payload_access_status") != "BLOCKED_BY_BLK_004_AND_BLK_005":
            raise ValueError("draft plan must keep real GMSC payload access blocked")
        if approval.get("model_owner") != "PENDING_EXTERNAL_MODEL_OWNER":
            raise ValueError("draft plan must retain the pending external Model Owner status")
        if approval.get("model_owner_approval_ref") is not None:
            raise ValueError("draft plan cannot contain a Model Owner approval reference")
        if approval.get("data_owner_admission_manifest_sha256") is not None:
            raise ValueError("draft plan cannot claim a Data Owner admission manifest")
        if approval.get("security_owner_acl_evidence_ref") is not None:
            raise ValueError("draft plan cannot claim Security Owner ACL evidence")
        if set(data_policy.get("permitted_now", [])) != _DRAFT_PERMISSIONS:
            raise ValueError("draft plan may permit metadata audit and synthetic work only")
    elif status == "APPROVED_LOCAL_HACKATHON_RESEARCH":
        if approval.get("training_authorized") is not True:
            raise ValueError("approved local hackathon scope must explicitly authorize training")
        if approval.get("locked_final_evaluation_authorized") is not True:
            raise ValueError("local locked-final evaluation must be explicitly authorized")
        if data_policy.get("payload_access_status") != "AUTHORIZED_LOCAL_HACKATHON_RESEARCH_ONLY":
            raise ValueError("local research authorization and data policy status must match")
        if approval.get("model_owner") != "APPROVED":
            raise ValueError("training requires explicit external Model Owner approval")
        if not _SHA256_RE.fullmatch(str(approval.get("data_owner_admission_manifest_sha256", ""))):
            raise ValueError("training requires a verified Data Owner admission manifest SHA-256")
        if not _SHA256_REFERENCE_RE.fullmatch(
            str(approval.get("security_owner_acl_evidence_ref", ""))
        ):
            raise ValueError("training requires a Security Owner ACL evidence SHA-256 reference")
        if not _SHA256_REFERENCE_RE.fullmatch(str(approval.get("model_owner_approval_ref", ""))):
            raise ValueError("training requires a Model Owner approval evidence SHA-256 reference")
    else:
        raise ValueError("unsupported GMSC preregistration approval status")

    execution_status = plan.get("current_execution_status", {})
    if status == "DRAFT_PENDING_MODEL_OWNER_APPROVAL":
        if execution_status.get("training") != "BLOCKED_PENDING_BLK_004_005_011":
            raise ValueError("draft plan execution status must keep training blocked")
        if execution_status.get("locked_final_evaluation") != (
            "NOT_AUTHORIZED_PENDING_BLK_004_005_011_AND_R07"
        ):
            raise ValueError("draft plan execution status must keep locked-final unauthorized")
    elif status == "APPROVED_LOCAL_HACKATHON_RESEARCH":
        if execution_status.get("training") != "AUTHORIZED_LOCAL_HACKATHON_RESEARCH_ONLY":
            raise ValueError("approved plan execution status must match its training authorization")
        if execution_status.get("locked_final_evaluation") != (
            "AUTHORIZED_ONCE_AFTER_FROZEN_CANDIDATE_AND_CALIBRATOR"
        ):
            raise ValueError("approved plan execution status must match its locked-final scope")
    if execution_status.get("hyperparameter_search") != "NOT_STARTED":
        raise ValueError("hyperparameter search must remain not started before the first run")
    if execution_status.get("calibration") != "NOT_STARTED":
        raise ValueError("calibration must remain not started before the first run")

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
    sampler = search.get("sampler")
    if sampler != "Optuna TPESampler" or search.get("seed") != 7331:
        raise ValueError("Optuna sampler and seed must match the preregistered search")
    if search.get("startup_trials_per_family") != 8 or search.get("trials_per_tuned_family") != 20:
        raise ValueError("TPE startup/search trial budget differs from preregistration")
    if search.get("maximum_tuned_configurations") != 100:
        raise ValueError("maximum tuned configuration count must remain 100")
    if (
        search.get("trial_pruning")
        != "disabled in v1 to preserve equal evaluation count across families"
    ):
        raise ValueError("pruning must remain disabled for equal trial budgets")
    ebm = next(model for model in models if model["id"] == "explainable_boosting_machine")[
        "search_space"
    ]
    if (
        ebm.get("outer_bags_fixed") != 1
        or ebm.get("max_rounds_fixed") != 500
        or ebm.get("internal_validation") != "disabled"
        or ebm.get("early_stopping_rounds_fixed") != 0
    ):
        raise ValueError("EBM internal-validation/round limits differ from the frozen plan")
    if plan.get("independent_evaluation", {}).get("report") != (
        "aggregate metrics and confidence intervals only; "
        "no row-level predictions, labels or examples"
    ):
        raise ValueError("independent evaluator must emit aggregate-only results")
    local_evaluation_controls = plan.get("independent_evaluation", {}).get(
        "local_hackathon_preconditions", []
    )
    required_local_controls = {
        (
            "project owner has explicitly authorized one local evaluation "
            "after candidate and calibrator freeze"
        ),
        "training and tuning processes never mount calibration or locked-final during search",
        (
            "calibration fitting runs only after candidate/calibrator method selection is frozen "
            "and has no locked-final mount"
        ),
        "independent evaluator runs under a distinct unprivileged UID and process",
        (
            "evaluator mounts only the frozen model bundle and read-only locked-final pack; "
            "it has no source archive, development or calibration mount"
        ),
        (
            "evaluator emits aggregate metrics and a receipt only; "
            "it does not persist row-level predictions or labels"
        ),
        "any post-evaluation model change requires a new untouched independent set",
    }
    if not required_local_controls.issubset(set(local_evaluation_controls)):
        raise ValueError("local hackathon evaluation isolation controls are incomplete")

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
    training_authorized = str(plan["approval"]["training_authorized"]).lower()
    print(f"status={plan['status']}; training_authorized={training_authorized}")
    if plan["status"] == "APPROVED_LOCAL_HACKATHON_RESEARCH":
        print(
            "Scope=local hackathon research only; commercial/bank-decision use is not authorized."
        )
        print(
            "Locked-final is authorized once, only after candidate/calibrator freeze "
            "and in a separate read-only evaluator process."
        )
    else:
        print("No dataset files were opened. This command does not authorize model training.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
