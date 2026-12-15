"""Reproducible, development-only GMSC cross-validation runner.

This module intentionally has no path to the archive, calibration split, or
locked-final split. The runtime receives a single development pack by mount.
All learned preprocessing is fitted inside each training fold.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import resource
import stat
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import optuna
import pandas as pd  # type: ignore[import-untyped]
from catboost import CatBoostClassifier  # type: ignore[import-untyped]
from interpret.glassbox import ExplainableBoostingClassifier  # type: ignore[import-untyped]
from lightgbm import LGBMClassifier
from optuna.samplers import TPESampler
from sklearn.impute import SimpleImputer  # type: ignore[import-untyped]
from sklearn.linear_model import LogisticRegression  # type: ignore[import-untyped]
from sklearn.metrics import average_precision_score  # type: ignore[import-untyped]
from sklearn.pipeline import Pipeline  # type: ignore[import-untyped]
from sklearn.preprocessing import StandardScaler  # type: ignore[import-untyped]
from threadpoolctl import threadpool_limits  # type: ignore[import-untyped]
from xgboost import XGBClassifier

from creditshield.adapters.datasets.preregistration import (
    load_plan,
    require_gmsc_payload_access,
)
from creditshield.adapters.modeling.calibration import cross_fitted_calibration
from creditshield.adapters.modeling.folds import (
    create_development_fold_manifest,
    write_private_fold_manifest,
)
from creditshield.adapters.modeling.metrics import compute_binary_metrics
from creditshield.adapters.modeling.registry import append_registry_record
from creditshield.domain.features import FEATURE_KEYS
from creditshield.domain.gmsc_features import (
    COUNT_FEATURES,
    MODEL_FEATURE_KEYS,
    transform_gmsc_features,
)

APP_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_PACK = Path("/development.csv")
DEFAULT_OUTPUT = Path("/out")
DEFAULT_SPLIT_MANIFEST = Path("/split_manifest.json")
DEFAULT_ACCESS_EVIDENCE = Path("/access-evidence.json")
THREADS = 2
MAX_RSS_BYTES = 3 * 1024**3
MAX_FAMILY_SECONDS = 30 * 60
MAX_TOTAL_SECONDS = 150 * 60
TUNED_FAMILIES = (
    "logistic_regression",
    "catboost",
    "lightgbm",
    "xgboost",
    "explainable_boosting_machine",
)


class ResourceBudgetExceeded(RuntimeError):
    """Raised when a pre-registered CPU, memory, or wall-time budget is exceeded."""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _strict_json_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _validate_split_manifest(path: Path, development_pack_sha256: str) -> str:
    if path.is_symlink() or not path.is_file():
        raise ValueError("split manifest must be a regular, non-symlink file")
    if os.access(path, os.W_OK) or stat.S_IMODE(path.stat().st_mode) & 0o222:
        raise PermissionError("split manifest must be mounted read-only")
    payload = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_strict_json_pairs)
    if (
        not isinstance(payload, dict)
        or payload.get("schema_version") != "gmsc-data-split-manifest.v1"
    ):
        raise ValueError("unsupported GMSC split manifest schema")
    digest_payload = dict(payload)
    recorded_digest = digest_payload.pop("manifest_sha256", None)
    actual_digest = hashlib.sha256(_canonical_json(digest_payload)).hexdigest()
    if recorded_digest != actual_digest:
        raise ValueError("GMSC split manifest internal SHA-256 mismatch")
    if payload.get("source_archive_sha256") != (
        "e7fab05b971f058cbf73df3839bae2e16ae366de41c142c55064344c0b9ccac8"
    ):
        raise ValueError("split manifest is bound to an unexpected source archive")
    if payload.get("feature_keys") != list(FEATURE_KEYS) or payload.get("target_key") != (
        "SeriousDlqin2yrs"
    ):
        raise ValueError("split manifest feature/target contract differs from the preregistration")
    if payload.get("seed") != 7331 or payload.get("ratios") != {
        "development": 0.7,
        "calibration": 0.15,
        "locked_final": 0.15,
    }:
        raise ValueError("split manifest seed or 70/15/15 ratios differ from the preregistration")
    split_hashes = payload.get("split_pack_sha256", {})
    expected_split_names = {"development", "calibration", "final"}
    if not isinstance(split_hashes, dict) or set(split_hashes) != expected_split_names:
        raise ValueError("split manifest must bind all three prepared pack hashes")
    if any(
        not isinstance(value, str)
        or len(value) != 64
        or any(char not in "0123456789abcdef" for char in value)
        for value in split_hashes.values()
    ):
        raise ValueError("split manifest contains an invalid prepared pack SHA-256")
    if split_hashes.get("development") != development_pack_sha256:
        raise ValueError("development pack SHA-256 differs from the split manifest")
    expected_paths = {
        "development": "training/development.csv",
        "calibration": "training/calibration.csv",
        "locked_final": "evaluator/locked_final.csv",
    }
    if payload.get("split_pack_paths") != expected_paths:
        raise ValueError("split manifest prepared pack paths differ from the trust-zone contract")
    split_statistics = payload.get("split_statistics", {})
    if not isinstance(split_statistics, dict) or set(split_statistics) != {
        "development",
        "calibration",
        "final",
    }:
        raise ValueError("split manifest must include aggregate statistics for all three packs")
    totals = {"rows": 0, "positives": 0, "negatives": 0}
    for split_name, stats in split_statistics.items():
        if not isinstance(stats, dict):
            raise ValueError(f"split statistics for {split_name} are invalid")
        rows = stats.get("rows")
        positives = stats.get("positives")
        negatives = stats.get("negatives")
        prevalence = stats.get("prevalence")
        if (
            isinstance(rows, bool)
            or not isinstance(rows, int)
            or isinstance(positives, bool)
            or not isinstance(positives, int)
            or isinstance(negatives, bool)
            or not isinstance(negatives, int)
        ):
            raise ValueError(f"split statistics for {split_name} are inconsistent")
        if (
            rows <= 0
            or positives <= 0
            or negatives <= 0
            or positives + negatives != rows
            or isinstance(prevalence, bool)
            or not isinstance(prevalence, int | float)
            or not np.isfinite(prevalence)
            or abs(float(prevalence) - positives / rows) > 1e-12
        ):
            raise ValueError(f"split statistics for {split_name} are inconsistent")
        totals["rows"] += rows
        totals["positives"] += positives
        totals["negatives"] += negatives
    if totals != {"rows": 150000, "positives": 10026, "negatives": 139974}:
        raise ValueError("split statistics do not reconcile to the admitted training member totals")
    leakage = payload.get("leakage_check", {})
    if any(
        leakage.get(key) != 0
        for key in (
            "raw_vectors_crossing_splits",
            "canonical_vectors_crossing_splits",
            "rows_missing_from_split",
            "duplicate_row_assignments",
        )
    ):
        raise ValueError("split manifest reports duplicate, missing, or leaking rows")
    return _sha256_file(path)


def _validate_access_evidence(
    path: Path,
    *,
    expected_ref: str,
    development_pack_sha256: str,
    split_manifest_sha256: str,
) -> dict[str, Any]:
    """Validate the hash-bound declared container profile for this run.

    The JSON is declarative input; this function does not inspect the host's
    mount table, credentials or independent evaluator ACLs. It cannot satisfy
    BLK-005 without external verification and negative tests on the target host.
    """

    if path.is_symlink() or not path.is_file():
        raise ValueError("container access evidence must be a regular, non-symlink file")
    if stat.S_IMODE(path.stat().st_mode) & 0o222 or os.access(path, os.W_OK):
        raise PermissionError("container access evidence must be mounted read-only")
    actual_sha = _sha256_file(path)
    if expected_ref != f"sha256:{actual_sha}":
        raise ValueError("container access evidence SHA-256 does not match the registry reference")
    if os.getuid() != 65532 or os.getgid() != 65532:
        raise PermissionError("training runner must execute as unprivileged UID/GID 65532")
    evidence = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_strict_json_pairs)
    if not isinstance(evidence, dict) or evidence.get("schema_version") != (
        "gmsc-training-access-evidence.v1"
    ):
        raise ValueError("unsupported training access evidence schema")
    container = evidence.get("container", {})
    if (
        container.get("user") != "65532:65532"
        or container.get("network_mode") != "none"
        or container.get("read_only_rootfs") is not True
        or container.get("no_new_privileges") is not True
        or "ALL" not in container.get("cap_drop", [])
        or container.get("memory_limit_bytes") != MAX_RSS_BYTES
        or container.get("nano_cpus") != 2_000_000_000
    ):
        raise PermissionError("training container security/resource profile differs from plan")
    mounts = {
        mount.get("destination"): mount
        for mount in evidence.get("mounts", [])
        if isinstance(mount, dict)
    }
    development_mount = mounts.get("/development.csv", {})
    manifest_mount = mounts.get("/split_manifest.json", {})
    access_mount = mounts.get("/access-evidence.json", {})
    if set(mounts) != {
        "/development.csv",
        "/split_manifest.json",
        "/access-evidence.json",
    }:
        raise PermissionError(
            "training container must expose exactly the three approved read-only mounts"
        )
    if (
        development_mount.get("read_only") is not True
        or development_mount.get("sha256") != development_pack_sha256
        or development_mount.get("role") != "development_pack"
        or manifest_mount.get("read_only") is not True
        or manifest_mount.get("sha256") != split_manifest_sha256
        or manifest_mount.get("role") != "split_manifest_metadata"
        or access_mount.get("read_only") is not True
    ):
        raise PermissionError("required development/manifest/evidence mounts are not read-only")
    forbidden_mounts = evidence.get("forbidden_mounts", {})
    if any(
        forbidden_mounts.get(path_name) is not False
        for path_name in (
            "/GiveMeSomeCredit.zip",
            "/calibration.csv",
            "/locked_final.csv",
            "/raw",
            "/evaluator",
        )
    ):
        raise PermissionError("training access evidence does not prove forbidden mounts are absent")
    if stat.S_IMODE(DEFAULT_PACK.stat().st_mode) & 0o222 or os.access(DEFAULT_PACK, os.W_OK):
        raise PermissionError("development pack must be mounted read-only")
    return evidence


def _validate_output_directory(output: Path) -> None:
    """Require a fresh private directory so a run cannot overwrite prior evidence."""

    if output.is_symlink() or not output.is_dir():
        raise ValueError("the output path must be a pre-created private directory")
    output_stat = output.stat()
    if stat.S_IMODE(output_stat.st_mode) != 0o700 or output_stat.st_uid != os.getuid():
        raise PermissionError("training output directory must be private (0700)")
    if next(output.iterdir(), None) is not None:
        raise FileExistsError("training output directory must be empty for a new immutable run")


def _canonical_json(payload: object) -> bytes:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _write_json(path: Path, payload: object) -> None:
    encoded = (
        json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
            allow_nan=False,
        ).encode("utf-8")
        + b"\n"
    )
    temporary = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(encoded)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)
    os.chmod(path, 0o600)


def _current_rss_bytes() -> int:
    for line in Path("/proc/self/status").read_text(encoding="ascii").splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1]) * 1024
    return 0


def _peak_rss_bytes() -> int:
    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(usage if os.uname().sysname == "Darwin" else usage * 1024)


def _check_budget(started: float, family_started: float | None = None) -> None:
    if _current_rss_bytes() > MAX_RSS_BYTES:
        raise ResourceBudgetExceeded("process RSS exceeded the preregistered 3 GiB limit")
    if time.monotonic() - started > MAX_TOTAL_SECONDS:
        raise ResourceBudgetExceeded(
            "total model search exceeded the preregistered 150 minute limit"
        )
    if family_started is not None and time.monotonic() - family_started > MAX_FAMILY_SECONDS:
        raise ResourceBudgetExceeded("model family exceeded the preregistered 30 minute limit")


def _read_development_pack(path: Path) -> tuple[pd.DataFrame, np.ndarray, list[str], np.ndarray]:
    if path.is_symlink() or not path.is_file():
        raise ValueError("development pack must be a regular, non-symlink file")
    frame = pd.read_csv(path, dtype={"__group_id": "string"})
    expected_columns = {*FEATURE_KEYS, "SeriousDlqin2yrs", "__group_id"}
    if set(frame.columns) != expected_columns or len(frame.columns) != len(expected_columns):
        raise ValueError("development pack columns do not match the preregistered contract")
    labels_series = pd.to_numeric(frame["SeriousDlqin2yrs"], errors="raise")
    if labels_series.isna().any() or not labels_series.isin([0, 1]).all():
        raise ValueError("development target must contain binary 0/1 labels only")
    labels = labels_series.to_numpy(dtype=np.int8)
    groups = frame["__group_id"].astype(str).tolist()
    feature_rows = frame.loc[:, list(FEATURE_KEYS)].to_dict(orient="records")
    transformed_rows: list[tuple[float | None, ...]] = []
    for row in feature_rows:
        parsed: dict[str, int | float | None] = {}
        for name in FEATURE_KEYS:
            value = row[name]
            if pd.isna(value):
                parsed[name] = None
                continue
            numeric = float(value)
            if name in COUNT_FEATURES:
                if not numeric.is_integer() or numeric < 0:
                    raise ValueError(f"{name} contains a non-integer or negative count")
                parsed[name] = int(numeric)
            else:
                parsed[name] = numeric
        transformed = transform_gmsc_features(parsed)
        transformed_rows.append(
            tuple(None if value is None else float(value) for value in transformed.values)
        )
    matrix = np.asarray(transformed_rows, dtype=np.float64)
    if matrix.shape != (len(frame), len(MODEL_FEATURE_KEYS)):
        raise AssertionError("transformed development matrix has an unexpected shape")
    if not groups or any(
        len(group) != 64 or any(char not in "0123456789abcdef" for char in group)
        for group in groups
    ):
        raise ValueError("development pack group identifiers are missing or invalid")
    return frame, labels, groups, matrix


def _pipeline(
    family: str,
    params: Mapping[str, Any],
    *,
    feature_keys: tuple[str, ...] = MODEL_FEATURE_KEYS,
) -> Pipeline:
    if family == "logistic_regression":
        estimator: Any = LogisticRegression(
            alpha=1.0 / float(params["C"]),
            l1_ratio=0.0,
            class_weight=None,
            solver="lbfgs",
            max_iter=2000,
            random_state=7331,
        )
    elif family == "catboost":
        estimator = CatBoostClassifier(
            iterations=int(params["iterations"]),
            depth=int(params["depth"]),
            learning_rate=float(params["learning_rate"]),
            l2_leaf_reg=float(params["l2_leaf_reg"]),
            random_strength=float(params["random_strength"]),
            rsm=float(params["rsm"]),
            loss_function="Logloss",
            eval_metric="PRAUC",
            random_seed=7331,
            thread_count=THREADS,
            verbose=False,
            allow_writing_files=False,
        )
    elif family == "lightgbm":
        estimator = LGBMClassifier(
            n_estimators=int(params["n_estimators"]),
            learning_rate=float(params["learning_rate"]),
            num_leaves=int(params["num_leaves"]),
            max_depth=int(params["max_depth"]),
            min_child_samples=int(params["min_child_samples"]),
            reg_alpha=float(params["reg_alpha"]),
            reg_lambda=float(params["reg_lambda"]),
            feature_fraction=float(params["feature_fraction"]),
            bagging_fraction=float(params["bagging_fraction"]),
            bagging_freq=1,
            max_bin=63,
            class_weight=None,
            objective="binary",
            random_state=7331,
            n_jobs=THREADS,
            verbosity=-1,
        )
    elif family == "xgboost":
        estimator = XGBClassifier(
            n_estimators=int(params["n_estimators"]),
            learning_rate=float(params["learning_rate"]),
            max_depth=int(params["max_depth"]),
            min_child_weight=float(params["min_child_weight"]),
            subsample=float(params["subsample"]),
            colsample_bytree=float(params["colsample_bytree"]),
            reg_alpha=float(params["reg_alpha"]),
            reg_lambda=float(params["reg_lambda"]),
            gamma=float(params["gamma"]),
            tree_method="hist",
            scale_pos_weight=1,
            objective="binary:logistic",
            eval_metric="logloss",
            random_state=7331,
            n_jobs=THREADS,
        )
    elif family == "explainable_boosting_machine":
        estimator = ExplainableBoostingClassifier(
            feature_names=feature_keys,
            max_bins=int(params["max_bins"]),
            max_leaves=int(params["max_leaves"]),
            learning_rate=float(params["learning_rate"]),
            interactions=int(params["interactions"]),
            outer_bags=1,
            min_samples_leaf=int(params["min_samples_leaf"]),
            validation_size=0,
            max_rounds=500,
            early_stopping_rounds=0,
            n_jobs=THREADS,
            random_state=7331,
        )
    else:
        raise ValueError(f"unsupported model family: {family}")

    scaler: Any = StandardScaler() if family == "logistic_regression" else "passthrough"
    return Pipeline(
        steps=[
            ("imputer", SimpleImputer(strategy="median", keep_empty_features=True)),
            ("scaler", scaler),
            ("model", estimator),
        ]
    )


def _suggest_params(trial: optuna.Trial, family: str) -> dict[str, int | float]:
    if family == "logistic_regression":
        return {"C": trial.suggest_float("C", 0.0001, 100.0, log=True)}
    if family == "catboost":
        return {
            "iterations": trial.suggest_int("iterations", 300, 1000),
            "depth": trial.suggest_int("depth", 4, 8),
            "learning_rate": trial.suggest_float("learning_rate", 0.015, 0.12, log=True),
            "l2_leaf_reg": trial.suggest_float("l2_leaf_reg", 1.0, 20.0, log=True),
            "random_strength": trial.suggest_float("random_strength", 0.0, 1.0),
            "rsm": trial.suggest_float("rsm", 0.7, 1.0),
        }
    if family == "lightgbm":
        return {
            "n_estimators": trial.suggest_int("n_estimators", 300, 1000),
            "learning_rate": trial.suggest_float("learning_rate", 0.01, 0.08, log=True),
            "num_leaves": trial.suggest_int("num_leaves", 7, 31),
            "max_depth": trial.suggest_int("max_depth", 3, 8),
            "min_child_samples": trial.suggest_int("min_child_samples", 40, 300),
            "reg_alpha": trial.suggest_float("reg_alpha", 0.0, 5.0),
            "reg_lambda": trial.suggest_float("reg_lambda", 1.0, 20.0, log=True),
            "feature_fraction": trial.suggest_float("feature_fraction", 0.7, 1.0),
            "bagging_fraction": trial.suggest_float("bagging_fraction", 0.7, 1.0),
        }
    if family == "xgboost":
        return {
            "n_estimators": trial.suggest_int("n_estimators", 300, 1000),
            "learning_rate": trial.suggest_float("learning_rate", 0.01, 0.08, log=True),
            "max_depth": trial.suggest_int("max_depth", 2, 6),
            "min_child_weight": trial.suggest_float("min_child_weight", 1.0, 20.0, log=True),
            "subsample": trial.suggest_float("subsample", 0.7, 1.0),
            "colsample_bytree": trial.suggest_float("colsample_bytree", 0.7, 1.0),
            "reg_alpha": trial.suggest_float("reg_alpha", 0.0, 5.0),
            "reg_lambda": trial.suggest_float("reg_lambda", 1.0, 20.0, log=True),
            "gamma": trial.suggest_float("gamma", 0.0, 5.0),
        }
    if family == "explainable_boosting_machine":
        return {
            "max_bins": trial.suggest_int("max_bins", 64, 256),
            "max_leaves": trial.suggest_int("max_leaves", 2, 4),
            "learning_rate": trial.suggest_float("learning_rate", 0.01, 0.1, log=True),
            "interactions": trial.suggest_int("interactions", 0, 8),
            "min_samples_leaf": trial.suggest_int("min_samples_leaf", 2, 10),
        }
    raise ValueError(f"no search space for {family}")


def _evaluate_oof(
    labels: np.ndarray,
    probabilities: np.ndarray,
    fold_ids: np.ndarray,
) -> tuple[dict[str, float | None], list[dict[str, float | int | None]]]:
    overall = compute_binary_metrics(labels.astype(int).tolist(), probabilities.tolist())
    fold_scores: list[dict[str, float | int | None]] = []
    for fold_number in range(5):
        mask = fold_ids == fold_number
        metrics = compute_binary_metrics(
            labels[mask].astype(int).tolist(), probabilities[mask].tolist()
        )
        fold_scores.append({"fold": fold_number + 1, **metrics.numeric_values()})
    return overall.numeric_values(), fold_scores


def _cross_validate(
    family: str,
    params: Mapping[str, Any],
    features: np.ndarray,
    labels: np.ndarray,
    folds: tuple[Any, ...],
    started_total: float,
    family_started: float,
    *,
    feature_keys: tuple[str, ...] = MODEL_FEATURE_KEYS,
) -> tuple[np.ndarray, list[float], list[dict[str, float | int | None]]]:
    oof = np.full(len(labels), np.nan, dtype=np.float64)
    fold_ap: list[float] = []
    fold_rows: list[dict[str, float | int | None]] = []
    for fold in folds:
        _check_budget(started_total, family_started)
        train_indices = np.asarray(fold.train_indices, dtype=np.int64)
        validation_indices = np.asarray(fold.validation_indices, dtype=np.int64)
        estimator = _pipeline(family, params, feature_keys=feature_keys)
        with threadpool_limits(limits=THREADS):
            estimator.fit(features[train_indices], labels[train_indices])
            probabilities = estimator.predict_proba(features[validation_indices])[:, 1]
        _check_budget(started_total, family_started)
        oof[validation_indices] = probabilities
        score = float(average_precision_score(labels[validation_indices], probabilities))
        metrics = compute_binary_metrics(
            labels[validation_indices].astype(int).tolist(), probabilities.tolist()
        )
        fold_ap.append(score)
        fold_rows.append({"fold": fold.fold_index, **metrics.numeric_values()})
        del estimator, probabilities
    if np.isnan(oof).any():
        raise AssertionError("OOF predictions do not cover each development row exactly once")
    return oof, fold_ap, fold_rows


def _suggested_trial_count(plan: Mapping[str, Any], family: str) -> int:
    candidates = {model["id"]: model for model in plan["candidate_models"]}
    expected = candidates[family]["tuning_trials"]
    if expected != 20:
        raise ValueError(f"unexpected trial budget for {family}: {expected}")
    return int(expected)


def _select_development_candidate(
    family_results: Mapping[str, Mapping[str, Any]],
    plan: Mapping[str, Any],
) -> dict[str, Any]:
    """Apply the frozen candidate-selection gates to development-only metrics."""

    selection_rule = plan["selection_rule"]
    baseline = family_results.get("constant_prevalence", {})
    baseline_ap = baseline.get("cv_ap_mean")
    if baseline.get("status") != "SUCCESS" or not isinstance(baseline_ap, int | float):
        return {
            "status": "NO_RELEASE_CANDIDATE",
            "selected_model": None,
            "reason": "constant-prevalence development baseline is unavailable",
            "candidates": {},
        }

    successful = {
        family: value
        for family, value in family_results.items()
        if family in TUNED_FAMILIES and value.get("status") == "SUCCESS"
    }
    logistic = successful.get("logistic_regression", {})
    logistic_metrics = (
        logistic.get("calibration", {})
        .get("methods", {})
        .get(logistic.get("calibration", {}).get("selected_method"), {})
        .get("metrics")
    )
    logistic_ap = logistic.get("cv_ap_mean_calibrated")
    logistic_brier = (
        logistic_metrics.get("brier_score") if isinstance(logistic_metrics, Mapping) else None
    )
    logistic_log_loss = (
        logistic_metrics.get("log_loss") if isinstance(logistic_metrics, Mapping) else None
    )

    auc_values = [
        float(value["calibrated_cv_metrics"]["roc_auc"])
        for value in successful.values()
        if isinstance(value.get("calibrated_cv_metrics"), Mapping)
        and isinstance(value["calibrated_cv_metrics"].get("roc_auc"), int | float)
    ]
    best_auc = max(auc_values) if auc_values else None

    candidate_reports: dict[str, dict[str, Any]] = {}
    eligible: list[tuple[str, float]] = []
    for family in TUNED_FAMILIES:
        value = successful.get(family)
        if value is None:
            candidate_reports[family] = {
                "eligible": False,
                "reasons": ["full 20-trial search did not complete successfully"],
            }
            continue
        calibration = value.get("calibration", {})
        method = calibration.get("selected_method")
        method_report = calibration.get("methods", {}).get(method, {})
        metrics = method_report.get("metrics")
        ap = value.get("cv_ap_mean_calibrated")
        ap_std = value.get("cv_ap_std_calibrated")
        reasons: list[str] = []
        if not method_report.get("eligible") or not isinstance(metrics, Mapping):
            reasons.append("no eligible cross-fitted calibration method")
        if not isinstance(ap, int | float):
            reasons.append("calibrated development AP is unavailable")
        if not isinstance(ap_std, int | float):
            reasons.append("calibrated fold AP dispersion is unavailable")
        elif float(ap_std) > float(selection_rule["maximum_cv_fold_ap_standard_deviation"]):
            reasons.append("CV fold AP standard deviation exceeds the preregistered maximum")
        if isinstance(ap, int | float) and float(ap) < (
            float(baseline_ap)
            + float(selection_rule["minimum_improvement_over_constant_ap_absolute"])
        ):
            reasons.append("minimum AP improvement over constant prevalence was not reached")
        auc = metrics.get("roc_auc") if isinstance(metrics, Mapping) else None
        if best_auc is None or not isinstance(auc, int | float):
            reasons.append("ROC-AUC comparison is unavailable")
        elif float(auc) < best_auc - float(
            selection_rule["maximum_roc_auc_shortfall_from_best_absolute"]
        ):
            reasons.append("ROC-AUC shortfall from the best candidate exceeds tolerance")
        brier = metrics.get("brier_score") if isinstance(metrics, Mapping) else None
        if not isinstance(logistic_brier, int | float) or not isinstance(brier, int | float):
            reasons.append("calibrated Logistic Regression Brier reference is unavailable")
        elif float(brier) > float(logistic_brier) + float(
            selection_rule["maximum_brier_shortfall_vs_calibrated_logistic_absolute"]
        ):
            reasons.append("Brier score is worse than the Logistic Regression tolerance")
        log_loss = metrics.get("log_loss") if isinstance(metrics, Mapping) else None
        if not isinstance(logistic_log_loss, int | float) or not isinstance(log_loss, int | float):
            reasons.append("calibrated Logistic Regression Log Loss reference is unavailable")
        elif float(log_loss) > float(logistic_log_loss) + float(
            selection_rule["maximum_log_loss_shortfall_vs_calibrated_logistic_absolute"]
        ):
            reasons.append("Log Loss is worse than the Logistic Regression tolerance")
        ece = metrics.get("ece") if isinstance(metrics, Mapping) else None
        if not isinstance(ece, int | float) or float(ece) > float(selection_rule["maximum_ece"]):
            reasons.append("ECE exceeds the preregistered maximum or is unavailable")
        if family != "logistic_regression":
            if not isinstance(logistic_ap, int | float) or not isinstance(ap, int | float):
                reasons.append(
                    "complex-model AP comparison with Logistic Regression is unavailable"
                )
            elif float(ap) < float(logistic_ap) + float(
                selection_rule["minimum_improvement_over_logistic_ap_absolute_for_complex_model"]
            ):
                reasons.append("complex model does not beat Logistic Regression by the required AP")

        is_eligible = not reasons
        candidate_reports[family] = {
            "eligible": is_eligible,
            "calibration_method": method,
            "cv_ap_mean": ap,
            "cv_ap_std": ap_std,
            "roc_auc": auc,
            "brier_score": brier,
            "log_loss": log_loss,
            "ece": ece,
            "reasons": reasons,
        }
        if is_eligible and isinstance(ap, int | float):
            eligible.append((family, float(ap)))

    if not eligible:
        return {
            "status": "NO_RELEASE_CANDIDATE",
            "selected_model": None,
            "reason": "no model passed all preregistered development CV and calibration gates",
            "constant_prevalence_cv_ap": float(baseline_ap),
            "calibrated_logistic_cv_ap": logistic_ap,
            "best_candidate_roc_auc": best_auc,
            "candidates": candidate_reports,
            "selection_rule": selection_rule["rule"],
        }

    best_ap = max(score for _, score in eligible)
    tie_band = float(selection_rule["ap_tie_band_absolute"])
    tied = {family for family, score in eligible if best_ap - score <= tie_band + 1e-12}
    complexity_order = list(selection_rule["tie_break_complexity_order"])
    selected_family = next(family for family in complexity_order if family in tied)
    return {
        "status": "SELECTED_FOR_POST_CV_ANALYSIS",
        "selected_model": selected_family,
        "selected_calibration_method": candidate_reports[selected_family]["calibration_method"],
        "selected_cv_ap": candidate_reports[selected_family]["cv_ap_mean"],
        "best_cv_ap": best_ap,
        "ap_tie_band": tie_band,
        "tie_candidates": [family for family in complexity_order if family in tied],
        "constant_prevalence_cv_ap": float(baseline_ap),
        "calibrated_logistic_cv_ap": logistic_ap,
        "best_candidate_roc_auc": best_auc,
        "candidates": candidate_reports,
        "selection_rule": selection_rule["rule"],
        "limitation": "Stability/explainability and locked-final evaluation are pending.",
    }


def _trial_payload(study: optuna.Study) -> list[dict[str, Any]]:
    payload: list[dict[str, Any]] = []
    for trial in study.trials:
        payload.append(
            {
                "number": trial.number,
                "state": trial.state.name,
                "value": trial.value,
                "params": trial.params,
                "duration_seconds": (
                    trial.duration.total_seconds() if trial.duration is not None else None
                ),
                "user_attrs": trial.user_attrs,
            }
        )
    return payload


def _build_registry_record(
    *,
    run_id: str,
    family: str,
    metrics: Mapping[str, float | None],
    fold_hash: str,
    plan_sha: str,
    pack_sha: str,
    split_sha: str,
    lock_sha: str,
    commit_sha: str,
    acl_evidence_ref: str,
    started_at: str,
    completed_at: str,
    wall_seconds: float,
    status: str,
    calibration_method: str = "none",
) -> dict[str, Any]:
    scaler_name = "standard" if family == "logistic_regression" else "none"
    return {
        "schema_version": "gmsc-experiment-record.v1",
        "experiment_id": f"{run_id}-devcv-{family}-{plan_sha[:8]}",
        "plan_id": "creditshield-gmsc-risk-v1",
        "plan_sha256": plan_sha,
        "status": status,
        "model_id": family,
        "run_goal": "development_cv",
        "commit_sha": commit_sha,
        "source_archive_sha256": "e7fab05b971f058cbf73df3839bae2e16ae366de41c142c55064344c0b9ccac8",
        "prepared_pack_sha256": pack_sha,
        "split_manifest_sha256": split_sha,
        "config_sha256": plan_sha,
        "dependency_lock_sha256": lock_sha,
        "runner_identity": "creditshield-ml-training-container-uid-65532",
        "started_at": started_at,
        "completed_at": completed_at,
        "seed": 7331,
        "cv": {
            "algorithm": "StratifiedGroupKFold",
            "fold_count": 5,
            "fold_hash": fold_hash,
            "grouping_policy": "canonical_full_feature_vector",
            "fit_scope": "training_fold_only",
        },
        "preprocessing": {
            "transform_version": "gmsc-feature-pipeline-v1",
            "fit_scope": "training_fold_only",
            "imputer": "median",
            "scaler": scaler_name,
        },
        "metrics": dict(metrics),
        "calibration": {
            "method": calibration_method,
            "fit_split": "development_crossfit",
            "ece_bins": 15,
        },
        "explainability": {
            "method": "pending_post_search_stability_analysis",
            "reference_population": "development_only",
            "additivity_max_abs_error": None,
            "top_group_jaccard": None,
            "sign_consistency": None,
        },
        "resources": {
            "wall_seconds": max(0.0, wall_seconds),
            "peak_rss_bytes": _peak_rss_bytes(),
            "threads": THREADS,
            "artifact_bytes": 0,
        },
        "data_access": {
            "data_zone": "training_development",
            "holdout_labels_read": False,
            "raw_archive_read": False,
            "acl_evidence_ref": acl_evidence_ref,
        },
    }


def _record_result(
    *,
    output: Path,
    result: dict[str, Any],
    family: str,
    study: optuna.Study | None,
    trials_payload: dict[str, Any],
    oof_arrays: dict[str, np.ndarray],
    labels: np.ndarray,
    groups: list[str],
    fold_ids: np.ndarray,
    registry_record: dict[str, Any] | None,
    schema_path: Path,
) -> None:
    if study is not None:
        trials_payload[family] = _trial_payload(study)
    _write_json(output / "cv_results.json", result)
    _write_json(output / "trials.json", trials_payload)
    if registry_record is not None:
        append_registry_record(
            registry_record,
            registry_path=output / "registry.jsonl",
            schema_path=schema_path,
        )
    np.savez_compressed(
        output / "oof_predictions.npz",
        labels=labels,
        groups=np.asarray(groups, dtype="U64"),
        fold_ids=fold_ids,
        **oof_arrays,  # type: ignore[arg-type]
    )
    os.chmod(output / "oof_predictions.npz", 0o600)


def run_development_cv(
    development_pack: Path,
    output: Path,
    *,
    split_manifest: Path,
    access_evidence: Path,
    acl_evidence_ref: str,
    expected_split_manifest_sha256: str,
    commit_sha: str,
) -> dict[str, Any]:
    plan = load_plan()
    require_gmsc_payload_access(plan)
    if acl_evidence_ref != plan["approval"]["security_owner_acl_evidence_ref"]:
        raise PermissionError(
            "training ACL evidence differs from the approved Security Owner record"
        )
    if not acl_evidence_ref.startswith("sha256:") or len(acl_evidence_ref) != 71:
        raise ValueError("a SHA-256 reference to the training-container mount evidence is required")
    if len(expected_split_manifest_sha256) != 64 or any(
        char not in "0123456789abcdef" for char in expected_split_manifest_sha256
    ):
        raise ValueError("split manifest SHA-256 must be a full lowercase digest")
    if len(commit_sha) != 40 or any(char not in "0123456789abcdef" for char in commit_sha):
        raise ValueError("commit SHA must be a full lowercase Git SHA-1")
    if development_pack != DEFAULT_PACK:
        raise ValueError("training accepts only the fixed /development.csv mount")
    if split_manifest != DEFAULT_SPLIT_MANIFEST:
        raise ValueError("training accepts only the fixed /split_manifest.json mount")
    if access_evidence != DEFAULT_ACCESS_EVIDENCE:
        raise ValueError("training accepts only the fixed /access-evidence.json mount")
    _validate_output_directory(output)

    # Negative access checks: the training namespace must not contain any
    # calibration, raw source, or locked-final path/mount.
    forbidden_paths = (
        Path("/GiveMeSomeCredit.zip"),
        Path("/calibration.csv"),
        Path("/locked_final.csv"),
        Path("/raw"),
        Path("/evaluator"),
    )
    if any(path.exists() for path in forbidden_paths):
        raise PermissionError("training container exposes a forbidden source or evaluation path")
    if (
        development_pack.is_symlink()
        or not development_pack.is_file()
        or not os.access(development_pack, os.R_OK)
    ):
        raise PermissionError("development pack is not mounted read-only and readable")
    if stat.S_IMODE(development_pack.stat().st_mode) & 0o222 or os.access(
        development_pack, os.W_OK
    ):
        raise PermissionError("development pack must be mounted read-only")

    started_total = time.monotonic()
    started_at = datetime.now(UTC).isoformat()
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
    plan_path = APP_ROOT / "configs" / "ml" / "gmsc_preregistration.json"
    lock_path = APP_ROOT / "uv.lock"
    plan_sha = _sha256_file(plan_path)
    lock_sha = _sha256_file(lock_path)
    pack_sha = _sha256_file(development_pack)
    split_manifest_sha256 = _validate_split_manifest(split_manifest, pack_sha)
    if split_manifest_sha256 != expected_split_manifest_sha256:
        raise ValueError("split manifest SHA-256 differs from the approved run reference")
    _validate_access_evidence(
        access_evidence,
        expected_ref=acl_evidence_ref,
        development_pack_sha256=pack_sha,
        split_manifest_sha256=split_manifest_sha256,
    )
    frame, labels, groups, features = _read_development_pack(development_pack)
    fold_manifest = create_development_fold_manifest(labels.tolist(), groups, seed=7331, n_splits=5)
    write_private_fold_manifest(fold_manifest, output / "folds.json")
    folds = fold_manifest.folds
    fold_ids = np.full(len(labels), -1, dtype=np.int8)
    for fold in folds:
        fold_ids[np.asarray(fold.validation_indices, dtype=np.int64)] = fold.fold_index - 1
    if np.any(fold_ids < 0):
        raise AssertionError("development CV validation fold assignment is incomplete")

    result: dict[str, Any] = {
        "schema_version": "gmsc-development-cv-report.v1",
        "status": "IN_PROGRESS",
        "plan_id": plan["plan_id"],
        "plan_sha256": plan_sha,
        "commit_sha": commit_sha,
        "source_archive_sha256": plan["data_policy"]["source_archive_sha256"],
        "development_pack_sha256": pack_sha,
        "split_manifest_sha256": split_manifest_sha256,
        "fold_manifest_sha256": fold_manifest.manifest_sha256,
        "dependency_lock_sha256": lock_sha,
        "runner_identity": "creditshield-ml-training-container-uid-65532",
        "run_id": run_id,
        "rows": int(len(labels)),
        "positive_rows": int(labels.sum()),
        "negative_rows": int(len(labels) - labels.sum()),
        "group_count": fold_manifest.group_count,
        "fold_count": 5,
        "seed": 7331,
        "trial_budget_per_family": 20,
        "max_cv_model_fits": 500,
        "threads_per_fit": THREADS,
        "family_results": {},
        "data_access": {
            "mounted_inputs": ["/development.csv", "/split_manifest.json"],
            "split_manifest_is_metadata_only": True,
            "raw_archive_mounted": False,
            "calibration_mounted": False,
            "locked_final_mounted": False,
        },
    }
    trials_payload: dict[str, Any] = {}
    oof_arrays: dict[str, np.ndarray] = {}
    prior_oof = np.full(len(labels), np.nan, dtype=np.float64)
    prior_fold_metrics: list[dict[str, float | int | None]] = []
    for fold in folds:
        train_idx = np.asarray(fold.train_indices, dtype=np.int64)
        valid_idx = np.asarray(fold.validation_indices, dtype=np.int64)
        prior_probability = float(labels[train_idx].mean())
        prior_oof[valid_idx] = prior_probability
        score = float(average_precision_score(labels[valid_idx], prior_oof[valid_idx]))
        metrics = compute_binary_metrics(
            labels[valid_idx].astype(int).tolist(), prior_oof[valid_idx].tolist()
        )
        prior_fold_metrics.append({"fold": fold.fold_index, **metrics.numeric_values()})
        if not np.isfinite(score):
            raise AssertionError("constant-prior baseline returned a non-finite AP")
    prior_metrics = compute_binary_metrics(labels.astype(int).tolist(), prior_oof.tolist())
    prior_values, _ = _evaluate_oof(labels, prior_oof, fold_ids)
    result["family_results"]["constant_prevalence"] = {
        "status": "SUCCESS",
        "tuning_trials": 0,
        "cv_ap_mean": float(np.mean([row["average_precision"] for row in prior_fold_metrics])),
        "cv_ap_std": float(np.std([row["average_precision"] for row in prior_fold_metrics])),
        "oof_metrics": prior_values,
        "fold_metrics": prior_fold_metrics,
        "best_params": {},
    }
    oof_arrays["oof_constant_prevalence"] = prior_oof
    family_run_metadata: dict[str, dict[str, Any]] = {
        "constant_prevalence": {
            "started_at": started_at,
            "completed_at": datetime.now(UTC).isoformat(),
            "wall_seconds": 0.0,
        }
    }
    _record_result(
        output=output,
        result=result,
        family="constant_prevalence",
        study=None,
        trials_payload=trials_payload,
        oof_arrays=oof_arrays,
        labels=labels,
        groups=groups,
        fold_ids=fold_ids,
        registry_record=None,
        schema_path=APP_ROOT / "schemas" / "gmsc_experiment_record.schema.json",
    )
    del prior_metrics

    for family in TUNED_FAMILIES:
        try:
            _check_budget(started_total)
        except ResourceBudgetExceeded as exc:
            result["family_results"][family] = {
                "status": "BUDGET_EXCEEDED",
                "completed_trials": 0,
                "successful_trials": 0,
                "reason": str(exc),
            }
            break
        family_started = time.monotonic()
        family_started_at = datetime.now(UTC).isoformat()
        best_state: dict[str, Any] = {"score": float("-inf")}
        budget_state: dict[str, str | None] = {"reason": None}
        study = optuna.create_study(
            study_name=f"creditshield-gmsc-risk-v1-{family}",
            direction="maximize",
            sampler=TPESampler(seed=7331, n_startup_trials=8),
            pruner=optuna.pruners.NopPruner(),
        )

        def objective(
            trial: optuna.Trial,
            model_family: str = family,
            family_started_at_monotonic: float = family_started,
            best: dict[str, Any] = best_state,
            budget: dict[str, str | None] = budget_state,
            active_study: optuna.Study = study,
        ) -> float:
            try:
                _check_budget(started_total, family_started_at_monotonic)
                params = _suggest_params(trial, model_family)
                oof, fold_ap, fold_metrics = _cross_validate(
                    model_family,
                    params,
                    features,
                    labels,
                    folds,
                    started_total,
                    family_started_at_monotonic,
                )
            except ResourceBudgetExceeded as exc:
                trial.set_user_attr("budget_exceeded", True)
                trial.set_user_attr("failure", f"{type(exc).__name__}: {str(exc)[:240]}")
                budget["reason"] = str(exc)
                active_study.stop()
                return -1.0e12
            except Exception as exc:
                trial.set_user_attr("failure", f"{type(exc).__name__}: {str(exc)[:240]}")
                raise
            score = float(np.mean(fold_ap))
            trial.set_user_attr("fold_average_precision", fold_ap)
            trial.set_user_attr("fold_ap_standard_deviation", float(np.std(fold_ap)))
            if score > best["score"]:
                best.update(
                    {
                        "score": score,
                        "params": dict(params),
                        "oof": oof,
                        "fold_ap": list(fold_ap),
                        "fold_metrics": fold_metrics,
                        "trial_number": trial.number,
                    }
                )
            return score

        remaining_family_seconds = max(1.0, MAX_FAMILY_SECONDS)
        with threadpool_limits(limits=THREADS):
            study.optimize(
                objective,
                n_trials=_suggested_trial_count(plan, family),
                timeout=remaining_family_seconds,
                n_jobs=1,
                catch=(Exception,),
                show_progress_bar=False,
            )
        elapsed = time.monotonic() - family_started
        successful_trials = [
            trial
            for trial in study.trials
            if trial.value is not None and not trial.user_attrs.get("budget_exceeded", False)
        ]
        failed_trials = [trial for trial in study.trials if trial.state.name == "FAIL"]
        completed_trials = len(study.trials)
        expected_trials = _suggested_trial_count(plan, family)
        status = "SUCCESS"
        reason = None
        if budget_state["reason"] is not None or elapsed >= MAX_FAMILY_SECONDS:
            status = "BUDGET_EXCEEDED"
            reason = (
                budget_state["reason"] or "wall-time budget reached before completing all trials"
            )
        elif len(successful_trials) != expected_trials:
            status = "FAILED"
            reason = (
                "the full declared search did not contain 20 successful trials; "
                "failed slots were not replaced"
            )
        if best_state["score"] == float("-inf") and status == "SUCCESS":
            status = "FAILED"
            reason = "all tuning trials failed"
        if status == "SUCCESS":
            oof_values = np.asarray(best_state["oof"], dtype=np.float64)
            oof_metrics, fold_metrics = _evaluate_oof(labels, oof_values, fold_ids)
            oof_arrays[f"oof_{family}"] = oof_values
            result["family_results"][family] = {
                "status": "SUCCESS",
                "completed_trials": completed_trials,
                "successful_trials": len(successful_trials),
                "failed_trials": len(failed_trials),
                "best_trial_number": best_state["trial_number"],
                "best_params": best_state["params"],
                "cv_ap_mean": best_state["score"],
                "cv_ap_std": float(np.std(best_state["fold_ap"])),
                "oof_metrics": oof_metrics,
                "fold_metrics": fold_metrics,
                "search_fold_metrics": best_state["fold_metrics"],
            }
        else:
            result["family_results"].setdefault(
                family,
                {
                    "status": status,
                    "completed_trials": completed_trials,
                    "successful_trials": len(successful_trials),
                    "failed_trials": len(failed_trials),
                    "reason": reason,
                },
            )

        registry_record: dict[str, Any] | None = None
        if status in {"SUCCESS", "FAILED", "BUDGET_EXCEEDED"}:
            family_run_metadata[family] = {
                "started_at": family_started_at,
                "completed_at": datetime.now(UTC).isoformat(),
                "wall_seconds": elapsed,
            }
        else:
            family_run_metadata[family] = {
                "started_at": family_started_at,
                "completed_at": datetime.now(UTC).isoformat(),
                "wall_seconds": elapsed,
            }
        _record_result(
            output=output,
            result=result,
            family=family,
            study=study,
            trials_payload=trials_payload,
            oof_arrays=oof_arrays,
            labels=labels,
            groups=groups,
            fold_ids=fold_ids,
            registry_record=None,
            schema_path=APP_ROOT / "schemas" / "gmsc_experiment_record.schema.json",
        )
        if status == "BUDGET_EXCEEDED":
            break

    # Evaluate calibration methods from development-only OOF predictions.
    # Each calibrator is fitted on four folds and scored only on the held fold.
    for family in TUNED_FAMILIES:
        family_result = result["family_results"].get(family)
        if family_result is None or family_result.get("status") != "SUCCESS":
            continue
        candidate_oof = oof_arrays.get(f"oof_{family}")
        if candidate_oof is None:
            raise AssertionError(f"missing development OOF predictions for {family}")
        calibration_result = cross_fitted_calibration(labels, candidate_oof, fold_ids)
        calibrated_oof = np.asarray(
            calibration_result["selected_oof_probabilities"], dtype=np.float64
        )
        oof_arrays[f"oof_calibrated_{family}"] = calibrated_oof
        selected_method = str(calibration_result["selected_method"])
        method_metrics = calibration_result["methods"][selected_method]["metrics"]
        if method_metrics is None:
            raise AssertionError(f"selected calibration method for {family} has no metrics")
        raw_oof_metrics, _ = _evaluate_oof(labels, candidate_oof, fold_ids)
        calibrated_oof_metrics, calibrated_fold_metrics = _evaluate_oof(
            labels, calibrated_oof, fold_ids
        )
        family_result["uncalibrated_oof_metrics"] = raw_oof_metrics
        family_result["calibration"] = {
            "selected_method": selected_method,
            "selection_rule_trace": calibration_result["selection_rule_trace"],
            "methods": calibration_result["methods"],
        }
        family_result["calibrated_oof_metrics"] = calibrated_oof_metrics
        family_result["calibrated_fold_metrics"] = calibrated_fold_metrics
        family_result["calibrated_cv_metrics"] = method_metrics
        family_result["cv_ap_mean_calibrated"] = float(method_metrics["average_precision"])
        family_result["cv_ap_std_calibrated"] = float(
            np.std([fold["average_precision"] for fold in calibrated_fold_metrics])
        )

    for family in TUNED_FAMILIES:
        if family not in result["family_results"]:
            result["family_results"][family] = {
                "status": "NOT_RUN",
                "completed_trials": 0,
                "successful_trials": 0,
                "failed_trials": 0,
                "reason": "the global preregistered wall-time/resource budget stopped the search",
            }

    # Apply the pre-registered candidate gates using development-only CV and
    # cross-fitted calibration metrics. No calibration or locked-final rows
    # have been mounted in this process.
    selection = _select_development_candidate(result["family_results"], plan)
    result["candidate_selection"] = selection

    # Append immutable per-family records only after OOF calibration metrics
    # are known, so the registry does not silently record "none" for a chosen
    # calibrated candidate.
    for family, family_result in result["family_results"].items():
        metadata = family_run_metadata.get(
            family,
            {
                "started_at": started_at,
                "completed_at": datetime.now(UTC).isoformat(),
                "wall_seconds": 0.0,
            },
        )
        family_status = str(family_result["status"])
        metrics_for_record: Mapping[str, float | None] = {}
        calibration_method = "none"
        if family_status == "SUCCESS":
            metric_source = family_result.get("calibrated_oof_metrics") or family_result.get(
                "oof_metrics", {}
            )
            metrics_for_record = metric_source
            calibration_method = str(
                family_result.get("calibration", {}).get("selected_method", "none")
            )
        registry_record = _build_registry_record(
            run_id=run_id,
            family=family,
            metrics=metrics_for_record,
            fold_hash=fold_manifest.manifest_sha256,
            plan_sha=plan_sha,
            pack_sha=pack_sha,
            split_sha=split_manifest_sha256,
            lock_sha=lock_sha,
            commit_sha=commit_sha,
            acl_evidence_ref=acl_evidence_ref,
            started_at=str(metadata["started_at"]),
            completed_at=str(metadata["completed_at"]),
            wall_seconds=float(metadata["wall_seconds"]),
            status=family_status,
            calibration_method=calibration_method,
        )
        append_registry_record(
            registry_record,
            registry_path=output / "registry.jsonl",
            schema_path=APP_ROOT / "schemas" / "gmsc_experiment_record.schema.json",
        )

    family_statuses = [value["status"] for value in result["family_results"].values()]
    result["status"] = (
        "SUCCESS" if all(value == "SUCCESS" for value in family_statuses) else "PARTIAL"
    )
    result["completed_at"] = datetime.now(UTC).isoformat()
    result["wall_seconds_total"] = time.monotonic() - started_total
    result["peak_rss_bytes"] = _peak_rss_bytes()
    _write_json(output / "cv_results.json", result)
    _write_json(output / "trials.json", trials_payload)
    np.savez_compressed(
        output / "oof_predictions.npz",
        labels=labels,
        groups=np.asarray(groups, dtype="U64"),
        fold_ids=fold_ids,
        **oof_arrays,  # type: ignore[arg-type]
    )
    os.chmod(output / "oof_predictions.npz", 0o600)
    _record_result(
        output=output,
        result=result,
        family="final",
        study=None,
        trials_payload=trials_payload,
        oof_arrays=oof_arrays,
        labels=labels,
        groups=groups,
        fold_ids=fold_ids,
        registry_record=None,
        schema_path=APP_ROOT / "schemas" / "gmsc_experiment_record.schema.json",
    )
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--development-pack", type=Path, default=DEFAULT_PACK)
    parser.add_argument("--split-manifest", type=Path, default=DEFAULT_SPLIT_MANIFEST)
    parser.add_argument("--access-evidence", type=Path, default=DEFAULT_ACCESS_EVIDENCE)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--acl-evidence-ref", required=True)
    parser.add_argument("--commit-sha", required=True)
    parser.add_argument("--split-manifest-sha256", required=True)
    args = parser.parse_args()
    try:
        report = run_development_cv(
            args.development_pack,
            args.output,
            split_manifest=args.split_manifest,
            access_evidence=args.access_evidence,
            acl_evidence_ref=args.acl_evidence_ref,
            expected_split_manifest_sha256=args.split_manifest_sha256,
            commit_sha=args.commit_sha,
        )
    except (OSError, ValueError, PermissionError, ResourceBudgetExceeded, KeyError) as exc:
        print(json.dumps({"status": "REJECTED", "detail": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "SUCCESS" else 3


if __name__ == "__main__":
    raise SystemExit(main())
