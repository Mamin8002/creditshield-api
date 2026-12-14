import json
from copy import deepcopy
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError as JsonSchemaValidationError

from creditshield.adapters.datasets import preregistration
from creditshield.adapters.datasets.preregistration import (
    load_plan,
    require_gmsc_payload_access,
    validate_plan,
)


def test_preregistration_has_frozen_model_set_and_equal_search_budgets() -> None:
    plan = load_plan()

    validate_plan(plan)

    assert plan["search"]["maximum_cv_model_fits"] == 500
    assert plan["split"]["development_cv"]["n_splits"] == 5


def test_project_owner_consent_does_not_replace_external_data_security_or_model_approval() -> None:
    plan = load_plan()

    assert plan["status"] == "DRAFT_PENDING_MODEL_OWNER_APPROVAL"
    assert plan["approval"]["training_authorized"] is False
    assert plan["approval"]["locked_final_evaluation_authorized"] is False
    assert plan["data_policy"]["payload_access_status"] == "BLOCKED_BY_BLK_004_AND_BLK_005"
    assert plan["approval"]["model_owner"] == "PENDING_EXTERNAL_MODEL_OWNER"
    assert plan["approval"]["project_owner_authorization"]["status"] == "APPROVED_BY_USER"
    with pytest.raises(PermissionError, match="blocked by BLK-004/005/011"):
        require_gmsc_payload_access(plan)


def test_preregistration_rejects_training_without_explicit_local_project_approval() -> None:
    plan = deepcopy(load_plan())
    plan["approval"].pop("project_owner_authorization")

    with pytest.raises(ValueError, match="explicit project-owner approval"):
        validate_plan(plan)


def test_preregistration_rejects_broadening_local_authorization_to_commercial_use() -> None:
    plan = deepcopy(load_plan())
    plan["approval"]["project_owner_authorization"]["commercial_use"] = True

    with pytest.raises(ValueError, match="must not authorize commercial use"):
        validate_plan(plan)


def test_preregistration_rejects_locked_final_without_explicit_user_scope() -> None:
    plan = deepcopy(load_plan())
    plan["approval"]["project_owner_authorization"]["locked_final_evaluation"] = (
        "SEPARATE_FREEZE_AND_EVALUATOR_REQUIRED"
    )

    with pytest.raises(ValueError, match="requires explicit user authorization"):
        validate_plan(plan)


def test_preregistration_rejects_external_model_owner_claim_in_local_scope() -> None:
    plan = deepcopy(load_plan())
    plan["approval"]["model_owner"] = "APPROVED"

    with pytest.raises(ValueError, match="pending external Model Owner"):
        validate_plan(plan)


def test_draft_plan_rejects_execution_status_that_claims_training_is_authorized() -> None:
    plan = deepcopy(load_plan())
    plan["current_execution_status"]["training"] = "AUTHORIZED_LOCAL_HACKATHON_RESEARCH_ONLY"

    with pytest.raises(ValueError, match="execution status must keep training blocked"):
        validate_plan(plan)


def test_approved_plan_must_reference_all_three_external_evidence_objects() -> None:
    plan = deepcopy(load_plan())
    plan["status"] = "APPROVED_LOCAL_HACKATHON_RESEARCH"
    approval = plan["approval"]
    approval.update(
        {
            "model_owner": "APPROVED",
            "model_owner_approval_ref": "sha256:" + "1" * 64,
            "data_owner_admission_manifest_sha256": "2" * 64,
            "security_owner_acl_evidence_ref": "sha256:" + "3" * 64,
            "training_authorized": True,
            "locked_final_evaluation_authorized": True,
        }
    )
    # Synthetic hash references prove schema handling only; they are not real approvals.
    plan["data_policy"]["payload_access_status"] = "AUTHORIZED_LOCAL_HACKATHON_RESEARCH_ONLY"
    plan["current_execution_status"]["training"] = "AUTHORIZED_LOCAL_HACKATHON_RESEARCH_ONLY"
    plan["current_execution_status"]["locked_final_evaluation"] = (
        "AUTHORIZED_ONCE_AFTER_FROZEN_CANDIDATE_AND_CALIBRATOR"
    )

    validate_plan(plan)
    require_gmsc_payload_access(plan)

    for field in (
        "model_owner_approval_ref",
        "data_owner_admission_manifest_sha256",
        "security_owner_acl_evidence_ref",
    ):
        incomplete = deepcopy(plan)
        incomplete["approval"][field] = None
        with pytest.raises(ValueError, match="requires"):
            validate_plan(incomplete)


def test_preregistration_rejects_changing_the_locked_split() -> None:
    plan = deepcopy(load_plan())
    plan["split"]["ratios"]["locked_final"] = 0.2

    with pytest.raises(ValueError, match="split ratios"):
        validate_plan(plan)


def test_preregistration_rejects_dropping_a_candidate_model() -> None:
    plan = deepcopy(load_plan())
    plan["candidate_models"] = plan["candidate_models"][:-1]

    with pytest.raises(ValueError, match="candidate model set"):
        validate_plan(plan)


def test_experiment_record_json_schema_is_valid() -> None:
    schema_path = (
        Path(__file__).resolve().parents[2] / "schemas" / "gmsc_experiment_record.schema.json"
    )
    schema = json.loads(schema_path.read_text(encoding="utf-8"))

    Draft202012Validator.check_schema(schema)


def test_experiment_record_schema_accepts_development_run_without_locked_access() -> None:
    schema_path = (
        Path(__file__).resolve().parents[2] / "schemas" / "gmsc_experiment_record.schema.json"
    )
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    digest = "0" * 64
    record = {
        "schema_version": "gmsc-experiment-record.v1",
        "experiment_id": "synthetic-schema-fixture",
        "plan_id": "creditshield-gmsc-risk-v1",
        "plan_sha256": digest,
        "status": "SUCCESS",
        "model_id": "logistic_regression",
        "run_goal": "development_cv",
        "commit_sha": "1" * 40,
        "source_archive_sha256": digest,
        "prepared_pack_sha256": digest,
        "split_manifest_sha256": digest,
        "config_sha256": digest,
        "dependency_lock_sha256": digest,
        "runner_identity": "synthetic-ci-fixture",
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
            "scaler": "standard",
        },
        "metrics": {"average_precision": None},
        "calibration": {
            "method": "none",
            "fit_split": "development_crossfit",
            "ece_bins": 15,
        },
        "explainability": {
            "method": "linear_logit_contributions",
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
            "acl_evidence_ref": "synthetic-fixture-only",
        },
    }

    Draft202012Validator(schema).validate(record)


def test_experiment_record_schema_rejects_training_holdout_access() -> None:
    schema_path = (
        Path(__file__).resolve().parents[2] / "schemas" / "gmsc_experiment_record.schema.json"
    )
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    digest = "0" * 64
    record = {
        "schema_version": "gmsc-experiment-record.v1",
        "experiment_id": "synthetic-schema-negative-fixture",
        "plan_id": "creditshield-gmsc-risk-v1",
        "plan_sha256": digest,
        "status": "SUCCESS",
        "model_id": "logistic_regression",
        "run_goal": "development_cv",
        "commit_sha": "1" * 40,
        "source_archive_sha256": digest,
        "prepared_pack_sha256": digest,
        "split_manifest_sha256": digest,
        "config_sha256": digest,
        "dependency_lock_sha256": digest,
        "runner_identity": "synthetic-ci-fixture",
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
            "scaler": "standard",
        },
        "metrics": {},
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
            "holdout_labels_read": True,
            "raw_archive_read": False,
            "acl_evidence_ref": "synthetic-fixture-only",
        },
    }

    with pytest.raises(JsonSchemaValidationError):
        Draft202012Validator(schema).validate(record)


def test_preregistration_plan_path_is_repository_rooted() -> None:
    assert preregistration.PLAN_PATH.is_file()
    assert preregistration.PLAN_PATH.name == "gmsc_preregistration.json"
    validate_plan(load_plan())
