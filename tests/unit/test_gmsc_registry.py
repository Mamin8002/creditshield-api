import json
import os
import stat
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError as JsonSchemaValidationError

from creditshield.adapters.modeling.registry import append_registry_record, verify_registry


def _record(experiment_id: str) -> dict[str, object]:
    digest = "0" * 64
    return {
        "schema_version": "gmsc-experiment-record.v1",
        "experiment_id": experiment_id,
        "plan_id": "creditshield-gmsc-risk-v1",
        "plan_sha256": digest,
        "status": "NOT_RUN",
        "model_id": "constant_prevalence",
        "run_goal": "development_cv",
        "commit_sha": "1" * 40,
        "source_archive_sha256": digest,
        "prepared_pack_sha256": digest,
        "split_manifest_sha256": digest,
        "config_sha256": digest,
        "dependency_lock_sha256": digest,
        "runner_identity": "synthetic-test-only",
        "seed": 7331,
        "cv": {
            "algorithm": "StratifiedGroupKFold",
            "fold_count": 5,
            "fold_hash": digest,
            "grouping_policy": "canonical_full_feature_vector",
            "fit_scope": "training_fold_only",
        },
        "preprocessing": {
            "transform_version": "gmsc-feature-pipeline-v1",
            "fit_scope": "training_fold_only",
            "imputer": "median",
            "scaler": "none",
        },
        "metrics": {"average_precision": None},
        "calibration": {
            "method": "none",
            "fit_split": "development_crossfit",
            "ece_bins": 15,
        },
        "explainability": {
            "method": "not-run",
            "reference_population": "development_only",
            "additivity_max_abs_error": None,
            "top_group_jaccard": None,
            "sign_consistency": None,
        },
        "resources": {
            "wall_seconds": 0,
            "peak_rss_bytes": 0,
            "threads": 1,
            "artifact_bytes": 0,
        },
        "data_access": {
            "data_zone": "training_development",
            "holdout_labels_read": False,
            "raw_archive_read": False,
            "acl_evidence_ref": "synthetic-test-only",
        },
    }


def test_registry_is_append_only_private_and_hash_chained(tmp_path: Path) -> None:
    registry = tmp_path / "private" / "registry.jsonl"
    first = append_registry_record(_record("run-001"), registry_path=registry)
    second = append_registry_record(_record("run-002"), registry_path=registry)

    assert first.position == 1
    assert first.previous_record_sha256 is None
    assert second.position == 2
    assert second.previous_record_sha256 == first.record_sha256
    assert verify_registry(registry) == (2, second.record_sha256)
    assert stat.S_IMODE(registry.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(registry.stat().st_mode) == 0o600


def test_registry_rejects_duplicate_experiment_ids(tmp_path: Path) -> None:
    registry = tmp_path / "private" / "registry.jsonl"
    append_registry_record(_record("same-run"), registry_path=registry)

    with pytest.raises(ValueError, match="already exists"):
        append_registry_record(_record("same-run"), registry_path=registry)
    assert verify_registry(registry)[0] == 1


def test_registry_detects_record_hash_tampering(tmp_path: Path) -> None:
    registry = tmp_path / "private" / "registry.jsonl"
    append_registry_record(_record("run-001"), registry_path=registry)
    envelope = json.loads(registry.read_text(encoding="utf-8"))
    envelope["record"]["metrics"]["average_precision"] = 0.9
    registry.write_text(json.dumps(envelope) + "\n", encoding="utf-8")
    os.chmod(registry, 0o600)

    with pytest.raises(ValueError, match="hash mismatch"):
        verify_registry(registry)


def test_registry_refuses_truncated_tail(tmp_path: Path) -> None:
    registry = tmp_path / "private" / "registry.jsonl"
    append_registry_record(_record("run-001"), registry_path=registry)
    with registry.open("ab") as stream:
        stream.write(b'{"partial":')

    with pytest.raises(ValueError, match="truncated final line"):
        append_registry_record(_record("run-002"), registry_path=registry)


def test_registry_rejects_development_run_that_claims_holdout_access(tmp_path: Path) -> None:
    registry = tmp_path / "private" / "registry.jsonl"
    record = _record("bad-run")
    record["data_access"] = {
        "data_zone": "training_development",
        "holdout_labels_read": True,
        "raw_archive_read": False,
        "acl_evidence_ref": "synthetic-test-only",
    }

    with pytest.raises(ValueError, match="fails schema"):
        append_registry_record(record, registry_path=registry)
    assert verify_registry(registry) == (0, None)


def test_registry_refuses_a_symbolic_link(tmp_path: Path) -> None:
    target = tmp_path / "target.jsonl"
    link = tmp_path / "private" / "registry.jsonl"
    link.parent.mkdir(mode=0o700)
    target.write_text("", encoding="utf-8")
    link.symlink_to(target)

    with pytest.raises(OSError):
        append_registry_record(_record("run-001"), registry_path=link)


def test_locked_final_record_requires_distinct_evaluator_zone_and_receipt() -> None:
    schema_path = (
        Path(__file__).resolve().parents[2] / "schemas" / "gmsc_experiment_record.schema.json"
    )
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    record = _record("locked-final-fixture")
    record["status"] = "SUCCESS"
    record["run_goal"] = "independent_locked_evaluation"
    record["model_bundle_sha256"] = "2" * 64
    record["evaluator_receipt_sha256"] = "3" * 64
    record["data_access"] = {
        "data_zone": "independent_locked_evaluator",
        "holdout_labels_read": True,
        "raw_archive_read": False,
        "acl_evidence_ref": "synthetic-only-evaluator-fixture",
    }

    Draft202012Validator(schema).validate(record)

    record["data_access"]["data_zone"] = "training_development"
    record["data_access"]["holdout_labels_read"] = False
    with pytest.raises(JsonSchemaValidationError):
        Draft202012Validator(schema).validate(record)


def test_registry_rejects_duplicate_json_object_keys(tmp_path: Path) -> None:
    registry = tmp_path / "private" / "registry.jsonl"
    append_registry_record(_record("run-001"), registry_path=registry)
    line = registry.read_text(encoding="utf-8").rstrip("\n")
    envelope = json.loads(line)
    # Keep valid data but introduce a duplicate key in the serialized envelope.
    duplicate_line = line.replace(
        '"record_sha256":', '"record_sha256":"' + envelope["record_sha256"] + '","record_sha256":'
    )
    registry.write_text(duplicate_line + "\n", encoding="utf-8")
    os.chmod(registry, 0o600)

    with pytest.raises(ValueError, match="invalid JSON"):
        verify_registry(registry)
