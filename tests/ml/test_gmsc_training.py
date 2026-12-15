from __future__ import annotations

import hashlib
import json
import time

import numpy as np
import pytest

from creditshield.adapters.datasets.preregistration import load_plan
from creditshield.adapters.modeling import training
from creditshield.adapters.modeling.folds import create_development_fold_manifest
from creditshield.domain.features import FEATURE_KEYS
from creditshield.domain.gmsc_features import MODEL_FEATURE_KEYS


def _synthetic_data(rows: int = 320) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(7331)
    features = rng.normal(size=(rows, len(MODEL_FEATURE_KEYS)))
    features[rng.random(features.shape) < 0.04] = np.nan
    score = np.nan_to_num(features[:, 0]) + 0.35 * np.nan_to_num(features[:, 1])
    labels = (score + rng.normal(size=rows) > 0.1).astype(np.int8)
    if len(set(labels.tolist())) != 2:
        raise AssertionError("synthetic fixture must include both classes")
    return features, labels


@pytest.mark.parametrize(
    ("family", "params"),
    [
        ("logistic_regression", {"C": 1.0}),
        (
            "catboost",
            {
                "iterations": 50,
                "depth": 4,
                "learning_rate": 0.05,
                "l2_leaf_reg": 3.0,
                "random_strength": 0.1,
                "rsm": 0.8,
            },
        ),
        (
            "lightgbm",
            {
                "n_estimators": 50,
                "learning_rate": 0.05,
                "num_leaves": 15,
                "max_depth": 4,
                "min_child_samples": 10,
                "reg_alpha": 0.1,
                "reg_lambda": 1.0,
                "feature_fraction": 0.8,
                "bagging_fraction": 0.8,
            },
        ),
        (
            "xgboost",
            {
                "n_estimators": 50,
                "learning_rate": 0.05,
                "max_depth": 4,
                "min_child_weight": 2.0,
                "subsample": 0.8,
                "colsample_bytree": 0.8,
                "reg_alpha": 0.0,
                "reg_lambda": 1.0,
                "gamma": 0.0,
            },
        ),
        (
            "explainable_boosting_machine",
            {
                "max_bins": 64,
                "max_leaves": 2,
                "learning_rate": 0.05,
                "interactions": 0,
                "min_samples_leaf": 4,
            },
        ),
    ],
)
def test_each_tunable_model_family_smoke_fits_and_returns_probabilities(
    family: str, params: dict[str, int | float]
) -> None:
    features, labels = _synthetic_data()

    estimator = training._pipeline(family, params)
    estimator.fit(features, labels)
    probabilities = estimator.predict_proba(features[:32])[:, 1]

    assert probabilities.shape == (32,)
    assert np.isfinite(probabilities).all()
    assert ((probabilities >= 0.0) & (probabilities <= 1.0)).all()
    assert set(estimator.classes_.tolist()) == {0, 1}


def test_cv_fits_only_training_rows_and_returns_one_oof_prediction_per_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = 100
    labels = np.asarray([index % 2 for index in range(rows)], dtype=np.int8)
    group_ids = [hashlib.sha256(str(index).encode("ascii")).hexdigest() for index in range(rows)]
    folds_manifest = create_development_fold_manifest(labels.tolist(), group_ids)
    features = np.zeros((rows, len(MODEL_FEATURE_KEYS)), dtype=np.float64)
    features[:, 0] = np.arange(rows)
    seen_training_rows: list[set[int]] = []

    class SpyEstimator:
        def fit(self, X: np.ndarray, y: np.ndarray) -> SpyEstimator:
            del y
            seen_training_rows.append(set(X[:, 0].astype(int).tolist()))
            return self

        def predict_proba(self, X: np.ndarray) -> np.ndarray:
            probability = np.where(X[:, 0].astype(int) % 2 == 1, 0.8, 0.2)
            return np.column_stack((1.0 - probability, probability))

    monkeypatch.setattr(
        training,
        "_pipeline",
        lambda family, params, *, feature_keys=MODEL_FEATURE_KEYS: SpyEstimator(),
    )
    started = time.monotonic()
    oof, fold_ap, _ = training._cross_validate(
        "logistic_regression",
        {"C": 1.0},
        features,
        labels,
        folds_manifest.folds,
        started,
        started,
    )

    assert len(seen_training_rows) == 5
    assert len(fold_ap) == 5
    assert np.isfinite(oof).all()
    for seen, fold in zip(seen_training_rows, folds_manifest.folds, strict=True):
        validation = set(fold.validation_indices)
        assert seen.isdisjoint(validation)
        assert len(seen) == len(fold.train_indices)


def test_training_split_manifest_is_bound_to_exact_development_pack(tmp_path) -> None:
    development = tmp_path / "development.csv"
    development.write_text("synthetic development bytes\n", encoding="utf-8")
    development_hash = hashlib.sha256(development.read_bytes()).hexdigest()
    payload = _valid_split_manifest(development_hash)
    payload["manifest_sha256"] = hashlib.sha256(training._canonical_json(payload)).hexdigest()
    manifest_path = tmp_path / "split_manifest.json"
    manifest_path.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
    manifest_path.chmod(0o444)

    digest = training._validate_split_manifest(manifest_path, development_hash)

    assert digest == hashlib.sha256(manifest_path.read_bytes()).hexdigest()


def test_training_output_directory_must_be_fresh_and_private(tmp_path) -> None:
    output = tmp_path / "run-output"
    output.mkdir(mode=0o700)
    output.chmod(0o700)

    training._validate_output_directory(output)

    (output / "previous-run.json").write_text("{}", encoding="utf-8")
    with pytest.raises(FileExistsError, match="must be empty"):
        training._validate_output_directory(output)


def test_training_split_manifest_rejects_pack_hash_mismatch(tmp_path) -> None:
    manifest_path = tmp_path / "split_manifest.json"
    payload = _valid_split_manifest("0" * 64)
    payload["manifest_sha256"] = hashlib.sha256(training._canonical_json(payload)).hexdigest()
    manifest_path.write_text(json.dumps(payload), encoding="utf-8")
    manifest_path.chmod(0o444)

    with pytest.raises(ValueError, match="development pack SHA-256 differs"):
        training._validate_split_manifest(manifest_path, "1" * 64)


def _valid_split_manifest(development_hash: str) -> dict[str, object]:
    return {
        "schema_version": "gmsc-data-split-manifest.v1",
        "source_archive_sha256": "e7fab05b971f058cbf73df3839bae2e16ae366de41c142c55064344c0b9ccac8",
        "feature_keys": list(FEATURE_KEYS),
        "target_key": "SeriousDlqin2yrs",
        "seed": 7331,
        "ratios": {"development": 0.7, "calibration": 0.15, "locked_final": 0.15},
        "split_pack_sha256": {
            "development": development_hash,
            "calibration": "a" * 64,
            "final": "b" * 64,
        },
        "split_pack_paths": {
            "development": "training/development.csv",
            "calibration": "training/calibration.csv",
            "locked_final": "evaluator/locked_final.csv",
        },
        "split_statistics": {
            "development": {
                "rows": 105000,
                "positives": 7018,
                "negatives": 97982,
                "prevalence": 7018 / 105000,
            },
            "calibration": {
                "rows": 22500,
                "positives": 1504,
                "negatives": 20996,
                "prevalence": 1504 / 22500,
            },
            "final": {
                "rows": 22500,
                "positives": 1504,
                "negatives": 20996,
                "prevalence": 1504 / 22500,
            },
        },
        "leakage_check": {
            "raw_vectors_crossing_splits": 0,
            "canonical_vectors_crossing_splits": 0,
            "rows_missing_from_split": 0,
            "duplicate_row_assignments": 0,
        },
    }


def test_training_rejects_split_manifest_with_missing_holdout_hash(tmp_path) -> None:
    development = tmp_path / "development.csv"
    development.write_text("synthetic development bytes\n", encoding="utf-8")
    manifest_path = tmp_path / "split_manifest.json"
    payload = _valid_split_manifest(hashlib.sha256(development.read_bytes()).hexdigest())
    payload["split_pack_sha256"] = {"development": "0" * 64}
    payload["manifest_sha256"] = hashlib.sha256(training._canonical_json(payload)).hexdigest()
    manifest_path.write_text(json.dumps(payload), encoding="utf-8")
    manifest_path.chmod(0o444)

    with pytest.raises(ValueError, match="bind all three prepared pack hashes"):
        training._validate_split_manifest(
            manifest_path, hashlib.sha256(development.read_bytes()).hexdigest()
        )


def test_training_runner_fails_before_reading_any_pack_without_external_approvals(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    def forbidden_read(*args, **kwargs):
        raise AssertionError("the runner must reject the pending plan before reading a data pack")

    monkeypatch.setattr(training, "_read_development_pack", forbidden_read)
    plan = load_plan()
    assert plan["approval"]["training_authorized"] is False

    with pytest.raises(PermissionError, match="confirmed terms-of-use"):
        training.run_development_cv(
            tmp_path / "development.csv",
            tmp_path / "output",
            split_manifest=tmp_path / "split_manifest.json",
            access_evidence=tmp_path / "access-evidence.json",
            acl_evidence_ref="sha256:" + "a" * 64,
            expected_split_manifest_sha256="b" * 64,
            commit_sha="c" * 40,
        )


def test_training_access_evidence_validates_declared_dev_only_container_profile(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    development = tmp_path / "development.csv"
    manifest = tmp_path / "split_manifest.json"
    evidence_path = tmp_path / "access-evidence.json"
    development.write_text("dev-only\n", encoding="utf-8")
    manifest.write_text("metadata-only\n", encoding="utf-8")
    development.chmod(0o444)
    manifest.chmod(0o444)
    monkeypatch.setattr(training.os, "getuid", lambda: 65532)
    monkeypatch.setattr(training.os, "getgid", lambda: 65532)
    monkeypatch.setattr(training, "DEFAULT_PACK", development)
    dev_hash = hashlib.sha256(development.read_bytes()).hexdigest()
    manifest_hash = hashlib.sha256(manifest.read_bytes()).hexdigest()
    evidence = {
        "schema_version": "gmsc-training-access-evidence.v1",
        "container": {
            "user": "65532:65532",
            "network_mode": "none",
            "read_only_rootfs": True,
            "no_new_privileges": True,
            "cap_drop": ["ALL"],
            "memory_limit_bytes": training.MAX_RSS_BYTES,
            "nano_cpus": 2_000_000_000,
        },
        "mounts": [
            {
                "destination": "/development.csv",
                "role": "development_pack",
                "read_only": True,
                "sha256": dev_hash,
            },
            {
                "destination": "/split_manifest.json",
                "role": "split_manifest_metadata",
                "read_only": True,
                "sha256": manifest_hash,
            },
            {"destination": "/access-evidence.json", "read_only": True},
        ],
        "forbidden_mounts": {
            "/GiveMeSomeCredit.zip": False,
            "/calibration.csv": False,
            "/locked_final.csv": False,
            "/raw": False,
            "/evaluator": False,
        },
    }
    evidence_path.write_text(json.dumps(evidence, sort_keys=True), encoding="utf-8")
    evidence_path.chmod(0o444)
    evidence_hash = hashlib.sha256(evidence_path.read_bytes()).hexdigest()

    result = training._validate_access_evidence(
        evidence_path,
        expected_ref=f"sha256:{evidence_hash}",
        development_pack_sha256=dev_hash,
        split_manifest_sha256=manifest_hash,
    )

    assert result["schema_version"] == "gmsc-training-access-evidence.v1"


def test_training_access_evidence_rejects_locked_final_mount(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    development = tmp_path / "development.csv"
    evidence_path = tmp_path / "access-evidence.json"
    development.write_text("dev-only\n", encoding="utf-8")
    development.chmod(0o444)
    monkeypatch.setattr(training.os, "getuid", lambda: 65532)
    monkeypatch.setattr(training.os, "getgid", lambda: 65532)
    monkeypatch.setattr(training, "DEFAULT_PACK", development)
    evidence = {
        "schema_version": "gmsc-training-access-evidence.v1",
        "container": {
            "user": "65532:65532",
            "network_mode": "none",
            "read_only_rootfs": True,
            "no_new_privileges": True,
            "cap_drop": ["ALL"],
            "memory_limit_bytes": training.MAX_RSS_BYTES,
            "nano_cpus": 2_000_000_000,
        },
        "mounts": [
            {
                "destination": "/development.csv",
                "role": "development_pack",
                "read_only": True,
                "sha256": hashlib.sha256(development.read_bytes()).hexdigest(),
            },
            {
                "destination": "/split_manifest.json",
                "role": "split_manifest_metadata",
                "read_only": True,
                "sha256": "1" * 64,
            },
            {"destination": "/access-evidence.json", "read_only": True},
        ],
        "forbidden_mounts": {
            "/GiveMeSomeCredit.zip": False,
            "/calibration.csv": False,
            "/locked_final.csv": True,
            "/raw": False,
            "/evaluator": False,
        },
    }
    evidence_path.write_text(json.dumps(evidence, sort_keys=True), encoding="utf-8")
    evidence_path.chmod(0o444)
    evidence_hash = hashlib.sha256(evidence_path.read_bytes()).hexdigest()

    with pytest.raises(PermissionError, match="forbidden mounts"):
        training._validate_access_evidence(
            evidence_path,
            expected_ref=f"sha256:{evidence_hash}",
            development_pack_sha256=hashlib.sha256(development.read_bytes()).hexdigest(),
            split_manifest_sha256="1" * 64,
        )
