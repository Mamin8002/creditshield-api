from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from catboost import CatBoostClassifier
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    average_precision_score, balanced_accuracy_score, brier_score_loss,
    f1_score, precision_recall_curve, precision_score, recall_score, roc_auc_score,
)
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from model import FEATURES, clean_frame

ROOT = Path(__file__).resolve().parent
DATA_PATH = ROOT / "datasets" / "training.csv"
MODEL_DIR = ROOT / "models"
REPORT_DIR = ROOT / "reports"
SEED = 42


def metrics(y_true: np.ndarray, probability: np.ndarray, threshold: float = 0.5) -> dict:
    prediction = (probability >= threshold).astype(int)
    return {
        "roc_auc": float(roc_auc_score(y_true, probability)),
        "pr_auc": float(average_precision_score(y_true, probability)),
        "precision": float(precision_score(y_true, prediction, zero_division=0)),
        "recall": float(recall_score(y_true, prediction, zero_division=0)),
        "f1": float(f1_score(y_true, prediction, zero_division=0)),
        "balanced_accuracy": float(balanced_accuracy_score(y_true, prediction)),
        "brier_score": float(brier_score_loss(y_true, probability)),
    }


def choose_threshold(y: np.ndarray, probability: np.ndarray) -> float:
    precision, recall, thresholds = precision_recall_curve(y, probability)
    if len(thresholds) == 0:
        return 0.5
    f1 = 2 * precision[:-1] * recall[:-1] / np.maximum(precision[:-1] + recall[:-1], 1e-12)
    return float(thresholds[int(np.nanargmax(f1))])


def main() -> None:
    if not DATA_PATH.is_file():
        raise SystemExit(f"Не найден {DATA_PATH}. Положите размеченный training.csv в datasets/.")
    started = time.perf_counter()
    print(f"[1/6] Читаю {DATA_PATH.name}...")
    raw = pd.read_csv(DATA_PATH)
    if "SeriousDlqin2yrs" not in raw or not set(FEATURES).issubset(raw.columns):
        raise ValueError("В training.csv отсутствуют ожидаемые признаки или целевая колонка SeriousDlqin2yrs.")
    y_full = pd.to_numeric(raw["SeriousDlqin2yrs"], errors="raise").astype(int)
    if set(np.unique(y_full)) != {0, 1}:
        raise ValueError("Целевая переменная должна содержать только 0 и 1.")
    source_hash = hashlib.sha256(DATA_PATH.read_bytes()).hexdigest()
    original_features_full = raw[FEATURES].copy()
    duplicate_rows = int(raw.duplicated(subset=FEATURES + ["SeriousDlqin2yrs"]).sum())
    full_groups = pd.util.hash_pandas_object(original_features_full, index=False).to_numpy()
    full_group_labels = pd.DataFrame({"group": full_groups, "target": y_full.to_numpy()})
    group_target_counts = full_group_labels.groupby("group")["target"].nunique()
    conflict_groups = set(group_target_counts[group_target_counts > 1].index)
    conflicting_rows = int(full_group_labels["group"].isin(conflict_groups).sum())

    # Remove repeated (same nine predictors + same target) rows. The remaining
    # repeated feature vectors with conflicting labels are kept, but grouped
    # together so they cannot leak across train/validation/test.
    dedup = raw[FEATURES + ["SeriousDlqin2yrs"]].drop_duplicates().reset_index(drop=True)
    original_features = dedup[FEATURES].copy()
    y = dedup["SeriousDlqin2yrs"].astype(int).to_numpy()
    groups = pd.util.hash_pandas_object(original_features, index=False).to_numpy()
    missing_counts = original_features_full.isna().sum().to_dict()
    feature_diagnostics = {}
    for col in FEATURES:
        series = pd.to_numeric(original_features_full[col], errors="coerce")
        feature_diagnostics[col] = {
            "missing": int(series.isna().sum()),
            "min": None if series.notna().sum() == 0 else float(series.min()),
            "median": None if series.notna().sum() == 0 else float(series.median()),
            "p99": None if series.notna().sum() == 0 else float(series.quantile(0.99)),
            "p999": None if series.notna().sum() == 0 else float(series.quantile(0.999)),
            "max": None if series.notna().sum() == 0 else float(series.max()),
            "zero_values": int((series == 0).sum()),
            "negative_values": int((series < 0).sum()),
            "sentinel_96_or_98": int(series.isin([96, 98]).sum()),
        }
    test_path = ROOT / "datasets" / "test.csv"
    sample_path = ROOT / "datasets" / "sampleentry.csv"
    test_audit = {"present": test_path.is_file(), "used_for_metrics": False}
    sample_audit = {"present": sample_path.is_file(), "used_for_metrics": False}
    if test_path.is_file():
        test_frame = pd.read_csv(test_path)
        target_missing = int(test_frame["SeriousDlqin2yrs"].isna().sum()) if "SeriousDlqin2yrs" in test_frame else None
        test_audit.update({"rows": int(len(test_frame)), "target_column": "SeriousDlqin2yrs" if "SeriousDlqin2yrs" in test_frame else None,
                           "target_missing": target_missing, "target_is_unlabelled": bool(target_missing == len(test_frame)),
                           "features_compatible": set(FEATURES).issubset(test_frame.columns)})
    if sample_path.is_file():
        sample_frame = pd.read_csv(sample_path)
        sample_audit.update({"rows": int(len(sample_frame)), "columns": list(sample_frame.columns),
                             "id_min": int(sample_frame.iloc[:, 0].min()), "id_max": int(sample_frame.iloc[:, 0].max())})
    if test_audit.get("rows") is not None and sample_audit.get("rows") is not None:
        sample_audit["row_count_matches_test"] = sample_audit["rows"] == test_audit["rows"]
    audit = {
        "file": str(DATA_PATH.relative_to(ROOT)),
        "sha256": source_hash,
        "rows": int(len(raw)),
        "rows_after_exact_feature_target_deduplication": int(len(dedup)),
        "duplicate_handling": {
            "exact_feature_target_duplicates_removed": duplicate_rows,
            "feature_groups_with_conflicting_targets": int(len(conflict_groups)),
            "conflicting_label_rows_kept_together": conflicting_rows,
            "group_split_prevents_profile_overlap": True,
        },
        "features": FEATURES,
        "excluded_features": {
            "age": "deliberately excluded from prediction; legacy API input is accepted but discarded before scoring/storage",
        },
        "target": "SeriousDlqin2yrs",
        "target_counts_original": {str(k): int(v) for k, v in y_full.value_counts().sort_index().items()},
        "target_counts_after_deduplication": {str(k): int(v) for k, v in pd.Series(y).value_counts().sort_index().items()},
        "missing_by_feature": {k: int(v) for k, v in missing_counts.items()},
        "feature_diagnostics": feature_diagnostics,
        "duplicate_full_rows": int(raw.duplicated().sum()),
        "duplicate_feature_target_rows_removed": duplicate_rows,
        "duplicate_feature_vectors_before_deduplication": int(len(raw) - pd.Series(full_groups).nunique()),
        "feature_groups_with_conflicting_targets": int(len(conflict_groups)),
        "rows_in_conflicting_feature_groups_before_deduplication": conflicting_rows,
        "duplicate_feature_vectors_after_deduplication": int(len(dedup) - pd.Series(groups).nunique()),
        "dropped_columns": [c for c in raw.columns if c not in FEATURES + ["SeriousDlqin2yrs"]],
        "test_csv": test_audit,
        "sampleentry_csv": sample_audit,
        "identifier_policy": "Unnamed: 0 is an identifier, not a predictor; excluded from all model features.",
        "test_csv_used_for_training_or_evaluation": False,
    }
    REPORT_DIR.mkdir(exist_ok=True)
    (REPORT_DIR / "dataset_audit.json").write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")

    print("[2/6] Удаляю точные повторы; разбиваю уникальные профили группами без пересечения (70/15/15)...")
    splitter = StratifiedGroupKFold(n_splits=20, shuffle=True, random_state=SEED)
    fold_indices = [test_indices for _, test_indices in splitter.split(original_features, y, groups)]
    test_idx = np.sort(np.concatenate(fold_indices[:3]))
    val_idx = np.sort(np.concatenate(fold_indices[3:6]))
    train_idx = np.sort(np.concatenate(fold_indices[6:]))

    train_groups = set(groups[train_idx])
    val_groups = set(groups[val_idx])
    test_groups = set(groups[test_idx])
    if (train_groups & val_groups) or (train_groups & test_groups) or (val_groups & test_groups):
        raise RuntimeError("Data leakage detected: duplicate feature profiles cross dataset splits.")

    X_train_raw = original_features.iloc[train_idx].reset_index(drop=True)
    X_val_raw = original_features.iloc[val_idx].reset_index(drop=True)
    X_test_raw = original_features.iloc[test_idx].reset_index(drop=True)
    y_train, y_val, y_test = y[train_idx], y[val_idx], y[test_idx]
    X_train = clean_frame(X_train_raw)
    X_val = clean_frame(X_val_raw)
    X_test = clean_frame(X_test_raw)
    lower_caps = {c: float(X_train[c].quantile(0.001)) for c in FEATURES}
    upper_caps = {c: float(X_train[c].quantile(0.999)) for c in FEATURES}
    for frame in (X_train, X_val, X_test):
        for col in FEATURES:
            frame[col] = frame[col].clip(lower=lower_caps[col], upper=upper_caps[col])

    print("[3/6] Обучаю Logistic Regression...")
    logistic = Pipeline([
        ("imputer", SimpleImputer(strategy="median")),
        ("scaler", StandardScaler()),
        ("classifier", LogisticRegression(C=0.5, max_iter=1200, solver="lbfgs", random_state=SEED)),
    ])
    logistic.fit(X_train, y_train)

    print("[4/6] Обучаю HistGradientBoosting...")
    hist = HistGradientBoostingClassifier(
        learning_rate=0.08, max_iter=350, max_leaf_nodes=31,
        l2_regularization=1.0, early_stopping=True, validation_fraction=0.12,
        random_state=SEED,
    )
    hist.fit(X_train, y_train)

    print("[5/6] Обучаю CatBoost (CPU, early stopping)...")
    catboost = CatBoostClassifier(
        iterations=900, depth=6, learning_rate=0.045, loss_function="Logloss",
        eval_metric="AUC", random_seed=SEED, thread_count=min(8, __import__("os").cpu_count() or 4),
        l2_leaf_reg=5.0, random_strength=0.5, allow_writing_files=False,
        verbose=100,
    )
    catboost.fit(X_train, y_train, eval_set=(X_val, y_val), early_stopping_rounds=90, use_best_model=True)

    candidates = {
        "LogisticRegressionPipeline": logistic,
        "HistGradientBoostingClassifier": hist,
        "CatBoostClassifier": catboost,
    }
    comparison = {}
    val_probabilities = {}
    for name, estimator in candidates.items():
        prob = estimator.predict_proba(X_val)[:, 1]
        val_probabilities[name] = prob
        comparison[name] = metrics(y_val, prob)
    winner = max(candidates, key=lambda n: (comparison[n]["pr_auc"], comparison[n]["roc_auc"]))
    selected = candidates[winner]
    raw_val = np.clip(val_probabilities[winner], 1e-6, 1 - 1e-6)

    # Monotonic sigmoid calibration is fitted only on validation, never on the final test partition.
    val_logits = np.log(raw_val / (1 - raw_val)).reshape(-1, 1)
    calibrator_model = LogisticRegression(C=1e6, max_iter=1000, random_state=SEED)
    calibrator_model.fit(val_logits, y_val)
    calibrator = (float(calibrator_model.intercept_[0]), float(calibrator_model.coef_[0, 0]))

    def calibrate(prob: np.ndarray) -> np.ndarray:
        p = np.clip(prob, 1e-6, 1 - 1e-6)
        logits = np.log(p / (1 - p))
        z = np.clip(calibrator[0] + calibrator[1] * logits, -30, 30)
        return 1 / (1 + np.exp(-z))

    threshold = choose_threshold(y_val, calibrate(raw_val))
    train_raw_prob = selected.predict_proba(X_train)[:, 1]
    test_raw_prob = selected.predict_proba(X_test)[:, 1]
    train_metrics = metrics(y_train, calibrate(train_raw_prob), threshold)
    validation_metrics = metrics(y_val, calibrate(raw_val), threshold)
    test_metrics = metrics(y_test, calibrate(test_raw_prob), threshold)

    parameters = selected.get_params()
    if winner == "CatBoostClassifier":
        parameters["effective_iterations"] = int(selected.tree_count_)
        parameters["best_iteration"] = int(selected.get_best_iteration())
    elif winner == "HistGradientBoostingClassifier":
        parameters["effective_iterations"] = int(selected.n_iter_)
    version = "creditshield-risk-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    bundle = {
        "model": selected,
        "model_type": winner,
        "feature_names": FEATURES,
        "lower_caps": lower_caps,
        "upper_caps": upper_caps,
        "calibrator": calibrator,
        "threshold": threshold,
        "model_version": version,
        "training_dataset_sha256": source_hash,
        "training_rows": int(len(X_train)),
        "validation_rows": int(len(X_val)),
        "test_rows": int(len(X_test)),
        "seed": SEED,
        "selected_parameters": parameters,
        "trained_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    MODEL_DIR.mkdir(exist_ok=True)
    joblib.dump(bundle, MODEL_DIR / "model_bundle.joblib", compress=3)

    report = {
        "model_version": version,
        "selected_model": winner,
        "selected_parameters": parameters,
        "validation_model_comparison": comparison,
        "calibration": {"method": "sigmoid_logit", "intercept": calibrator[0], "slope": calibrator[1]},
        "threshold_for_binary_metric_reporting_only": threshold,
        "splits": {
            "train": len(X_train), "validation": len(X_val), "test": len(X_test),
            "method": "StratifiedGroupKFold(n_splits=20), folds 7-20 train, 4-6 validation, 1-3 test",
            "target_distribution": {
                "train_positive_rate": float(np.mean(y_train)),
                "validation_positive_rate": float(np.mean(y_val)),
                "test_positive_rate": float(np.mean(y_test)),
            },
            "duplicate_feature_groups_disjoint": True,
            "group_count": {"train": len(train_groups), "validation": len(val_groups), "test": len(test_groups)},
        },
        "metric_notes": {
            "pr_auc": "Average Precision (sklearn average_precision_score)",
            "precision_recall_f1_balanced_accuracy": "reported at F1-maximizing threshold selected on validation only",
            "roc_auc_pr_auc_brier_score": "threshold-independent or probability metrics computed on the held-out split",
            "candidate_comparison_classification_metrics": "threshold 0.5; compare ranking primarily by PR-AUC and ROC-AUC",
        },
        "train_metrics": train_metrics,
        "validation_metrics": validation_metrics,
        "test_metrics": test_metrics,
        "overfit_gap_roc_auc_train_minus_test": train_metrics["roc_auc"] - test_metrics["roc_auc"],
        "training_dataset_sha256": source_hash,
        "duplicate_handling": {
            "identical_feature_target_rows_removed": duplicate_rows,
            "conflicting_target_feature_groups_kept_in_one_split": len(conflict_groups),
            "train_validation_test_group_overlap": 0,
        },
        "feature_preprocessing": {
            "excluded_predictors": {"age": "not used by the model"},
            "delinquency_counts_96_or_98": "treated as missing sentinel values",
            "missing_values": "CatBoost/HGB native or median imputation in Logistic Regression",
            "outliers": "per-feature clipping to 0.1%-99.9% quantiles fitted on train split only",
        },
        "pr_auc_method": "average_precision_score",
        "test_csv": "not used because target SeriousDlqin2yrs is absent",
        "elapsed_seconds": round(time.perf_counter() - started, 2),
        "caution": "Risk of SeriousDlqin2yrs event in this dataset, not probability of bank rejection. Decision-support only.",
    }
    (REPORT_DIR / "model_metrics.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print("\n=== MODEL SELECTED ===")
    print(winner)
    print("=== HOLDOUT TEST METRICS ===")
    print(json.dumps(test_metrics, indent=2))
    print(f"Saved: {MODEL_DIR / 'model_bundle.joblib'}")
    print(f"Report: {REPORT_DIR / 'model_metrics.json'}")
    print(f"Effective model trees/iterations: {parameters.get('effective_iterations', 'n/a')}")
    print(f"Group split sizes: train={len(X_train)}, validation={len(X_val)}, test={len(X_test)}")
    print("Duplicate feature groups overlap: 0")
    print(f"Elapsed: {report['elapsed_seconds']} sec")


if __name__ == "__main__":
    main()
