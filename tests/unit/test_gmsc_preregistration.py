import hashlib
import json
from copy import deepcopy
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile

import pytest
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError as JsonSchemaValidationError

from creditshield.adapters.datasets import archive as archive_adapter
from creditshield.adapters.datasets import preregistration
from creditshield.adapters.datasets.archive import EXPECTED_MEMBERS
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


def test_current_user_pause_and_missing_evidence_keep_gmsc_access_disabled() -> None:
    plan = load_plan()

    assert plan["status"] == "PAUSED_BY_USER_PENDING_SOURCE_TERMS_AND_ISOLATION"
    assert plan["approval"]["training_authorized"] is False
    assert plan["approval"]["locked_final_evaluation_authorized"] is False
    assert plan["data_policy"]["terms_of_use"]["status"] == "UNCONFIRMED"
    assert plan["data_policy"]["physical_isolation"]["status"] == "NOT_VERIFIED"
    assert plan["data_policy"]["payload_access_status"] == (
        "BLOCKED_PENDING_SOURCE_TERMS_AND_ISOLATION"
    )
    assert plan["approval"]["model_owner"] == "PENDING_FIRST_ACCEPTED_MODEL"
    assert plan["approval"]["project_owner_authorization"]["status"] == "NOT_AUTHORIZED_USER_PAUSE"
    assert plan["approval"]["project_owner_authorization"]["evidence_ref"] is None
    with pytest.raises(PermissionError, match="confirmed terms-of-use"):
        require_gmsc_payload_access(plan)


def test_preregistration_rejects_missing_user_pause_status() -> None:
    plan = deepcopy(load_plan())
    plan["approval"].pop("project_owner_authorization")

    with pytest.raises(ValueError, match="authorization status is unsupported"):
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

    with pytest.raises(ValueError, match="separately unauthorized"):
        validate_plan(plan)


def test_project_continuation_is_not_accepted_as_data_use_consent() -> None:
    plan = deepcopy(load_plan())
    plan["approval"]["project_owner_authorization"]["status"] = "APPROVED_BY_USER"
    plan["approval"]["project_owner_authorization"]["evidence_ref"] = (
        "user-confirmed-hackathon-data-permission-2026-12-14"
    )

    with pytest.raises(ValueError, match="authorization status is unsupported"):
        validate_plan(plan)


def test_preregistration_rejects_external_model_owner_claim_in_local_scope() -> None:
    plan = deepcopy(load_plan())
    plan["approval"]["model_owner"] = "APPROVED"

    with pytest.raises(ValueError, match="first accepted model"):
        validate_plan(plan)


def test_paused_plan_rejects_execution_status_that_claims_training_is_authorized() -> None:
    plan = deepcopy(load_plan())
    plan["current_execution_status"]["training"] = "AUTHORIZED_LOCAL_HACKATHON_RESEARCH_ONLY"

    with pytest.raises(ValueError, match="execution status must keep training blocked"):
        validate_plan(plan)


def _write_evidence(root: Path, relative_path: str, payload: dict[str, object]) -> str:
    path = root / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    content = (json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n").encode()
    path.write_bytes(content)
    return "sha256:" + hashlib.sha256(content).hexdigest()


def _synthetic_isolation_evidence(root: Path) -> tuple[str, str, str, str, str]:
    environment_id = "docker:synthetic-test-engine"
    container_image = "python:3.12-slim-bookworm@sha256:" + "b" * 64
    git_sha = preregistration._current_git_sha()
    roles: dict[str, object] = {}
    for role, mounts in preregistration._ROLE_ALLOWED_MOUNTS.items():
        read_checks = preregistration._ROLE_POSITIVE_READ_CHECKS[role]
        write_checks = preregistration._ROLE_POSITIVE_WRITE_CHECKS[role]
        roles[role] = {
            "uid": preregistration._ROLE_UIDS[role],
            "container_image": container_image,
            "mounts": [
                {"zone": zone, "target": f"/zones/{zone}", "read_only": read_only}
                for zone, read_only in mounts.items()
            ],
            "positive_read_checks": read_checks,
            "positive_write_checks": write_checks,
            "read_only_write_denied_checks": {
                zone: True for zone, read_only in mounts.items() if read_only
            },
            "read_sha256": {zone: "1" * 64 for zone in read_checks},
            "write_sha256": {zone: "2" * 64 for zone in write_checks},
            "probe_stdout_sha256": "3" * 64,
            "status": "PASS",
        }
    report = {
        "schema_version": 1,
        "profile": "SYNTHETIC_ONLY",
        "status": "PASS",
        "environment_id": environment_id,
        "git_sha": git_sha,
        "container_image": container_image,
        "container_image_digest": "sha256:" + "b" * 64,
        "docker_server_version": "29.1.3",
        "image_inspect_sha256": "4" * 64,
        "harness_sha256": hashlib.sha256(
            (preregistration.ROOT / "scripts" / "check_data_isolation.py").read_bytes()
        ).hexdigest(),
        "implementation_sha256": {
            relative: hashlib.sha256((preregistration.ROOT / relative).read_bytes()).hexdigest()
            for relative in (
                "scripts/prepare_gmsc_data.py",
                "src/creditshield/adapters/datasets/preregistration.py",
            )
        },
        "tracked_diff_sha256": "5" * 64,
        "working_tree_dirty": False,
        "uids": preregistration._ROLE_UIDS,
        "real_data_accessed": False,
        "model_weights_accessed": False,
        "target_environment_verified": True,
        "evidence_scope": "target-environment-synthetic-sentinels",
        "target_environment_confirmation": {
            "method": "typed-docker-engine-id",
            "docker_engine_id": environment_id,
            "confirmed_at": "2026-12-15T00:00:00Z",
        },
        "roles": roles,
        "sentinel_sha256": {
            "raw": "6" * 64,
            "prepared": "7" * 64,
            "calibration": "8" * 64,
            "locked_final": "9" * 64,
        },
        "failures": [],
    }
    negative_checks = {check: True for check in preregistration._REQUIRED_NEGATIVE_CHECKS}
    negative_report = {
        "schema_version": 1,
        "status": "PASS",
        "environment_id": environment_id,
        "git_sha": git_sha,
        "checks": negative_checks,
    }
    negative_ref = _write_evidence(
        root, "artifacts/data-isolation/negative-checks.json", negative_report
    )
    report["negative_checks_path"] = "artifacts/data-isolation/negative-checks.json"
    report["negative_checks_sha256"] = negative_ref.removeprefix("sha256:")
    evidence_ref = _write_evidence(root, "artifacts/data-isolation/isolation-report.json", report)
    return (
        environment_id,
        "artifacts/data-isolation/isolation-report.json",
        evidence_ref,
        "artifacts/data-isolation/negative-checks.json",
        negative_ref,
    )


def _apply_local_research_evidence(
    plan: dict[str, object], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(preregistration, "EVIDENCE_ROOT", tmp_path / "artifacts" / "data-isolation")
    policy = plan["data_policy"]
    policy["source_provenance"]["source_record"] = {
        "publisher": "Kaggle",
        "reference": "https://www.kaggle.com/competitions/GiveMeSomeCredit/data",
        "archive_sha256": preregistration.EXPECTED_ARCHIVE_SHA256,
    }
    policy["source_provenance"]["source_record_status"] = "RECORDED"
    terms_path = "artifacts/data-isolation/kaggle-terms-capture.txt"
    terms_file = tmp_path / terms_path
    terms_file.parent.mkdir(parents=True, exist_ok=True)
    terms_file.write_text("Synthetic reviewed Kaggle terms snapshot.\n", encoding="utf-8")
    terms_digest = hashlib.sha256(terms_file.read_bytes()).hexdigest()
    policy["terms_of_use"].update(
        {
            "status": "CONFIRMED",
            "scope": "LOCAL_RESEARCH_ONLY",
            "permitted_purposes": sorted(preregistration.EXPECTED_TERMS_PURPOSES),
            "purpose_statement": (
                "Local research and model development on the GiveMeSomeCredit training member"
            ),
            "reviewer_id": "synthetic-reviewer",
            "reviewed_at": "2026-12-15T10:00:00Z",
            "terms_document_url": "https://www.kaggle.com/terms",
            "evidence_path": terms_path,
            "evidence_ref": f"sha256:{terms_digest}",
        }
    )
    environment_id, evidence_path, evidence_ref, negative_path, negative_ref = (
        _synthetic_isolation_evidence(tmp_path)
    )
    policy["physical_isolation"].update(
        {
            "status": "VERIFIED",
            "target_environment_id": environment_id,
            "evidence_path": evidence_path,
            "evidence_ref": evidence_ref,
            "negative_test_evidence_path": negative_path,
            "negative_test_evidence_ref": negative_ref,
        }
    )


def _authorized_local_research_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> dict[str, object]:
    monkeypatch.setattr(preregistration, "_working_tree_clean", lambda: True)
    plan = deepcopy(load_plan())
    _apply_local_research_evidence(plan, tmp_path, monkeypatch)
    plan["status"] = "AUTHORIZED_LOCAL_RESEARCH"
    approval = plan["approval"]
    approval["training_authorized"] = True
    approval["project_owner_authorization"].update(
        {
            "status": "AUTHORIZED_LOCAL_RESEARCH",
            "evidence_ref": "user-authorization-evidence:synthetic-test",
            "locked_final_evaluation": "NOT_AUTHORIZED_SEPARATE_APPROVAL_REQUIRED",
        }
    )
    policy = plan["data_policy"]
    policy["payload_access_status"] = "AUTHORIZED_LOCAL_RESEARCH_ONLY"
    policy["permitted_now"] = sorted(
        preregistration._DRAFT_PERMISSIONS
        | {"local training and development experiments on admitted training member only"}
    )
    policy["prohibited_now"] = [
        item
        for item in policy["prohibited_now"]
        if item
        not in {
            "reading or extracting any GiveMeSomeCredit ZIP member payload",
            "training, hyperparameter search, tuning, calibration, or any real-data experiment",
        }
    ]
    plan["current_execution_status"].update(
        {
            "training": "AUTHORIZED_LOCAL_RESEARCH_ONLY",
            "locked_final_evaluation": "NOT_AUTHORIZED_SEPARATE_APPROVAL_REQUIRED",
        }
    )
    return plan


def test_local_research_needs_no_signed_manifest_or_model_preapproval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = deepcopy(load_plan())
    _apply_local_research_evidence(plan, tmp_path, monkeypatch)

    preregistration.validate_local_research_preconditions(plan)
    assert plan["approval"]["model_owner"] == "PENDING_FIRST_ACCEPTED_MODEL"
    assert plan["approval"]["model_owner_approval_ref"] is None
    assert plan["approval"]["data_owner_admission_manifest_sha256"] is None
    assert plan["approval"]["training_authorized"] is False


def test_authorized_local_research_is_valid_but_locked_final_stays_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _authorized_local_research_plan(tmp_path, monkeypatch)

    validate_plan(plan)
    require_gmsc_payload_access(plan)

    assert plan["approval"]["training_authorized"] is True
    assert plan["approval"]["locked_final_evaluation_authorized"] is False


def test_authorized_local_research_rejects_synthetic_report_without_target_confirmation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _authorized_local_research_plan(tmp_path, monkeypatch)
    report_path = tmp_path / plan["data_policy"]["physical_isolation"]["evidence_path"]
    report = json.loads(report_path.read_text(encoding="utf-8"))
    report["target_environment_verified"] = False
    report["evidence_scope"] = "synthetic-test-only"
    report.pop("target_environment_confirmation")
    evidence_ref = _write_evidence(
        tmp_path,
        plan["data_policy"]["physical_isolation"]["evidence_path"],
        report,
    )
    plan["data_policy"]["physical_isolation"]["evidence_ref"] = evidence_ref

    with pytest.raises(
        PermissionError,
        match="explicit confirmation of the target Docker environment",
    ):
        require_gmsc_payload_access(plan)


def test_authorized_local_research_requires_terms_and_isolation_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _authorized_local_research_plan(tmp_path, monkeypatch)
    plan["data_policy"]["terms_of_use"].update({"status": "UNCONFIRMED", "evidence_ref": None})

    with pytest.raises(PermissionError, match="confirmed terms-of-use"):
        validate_plan(plan)

    plan = _authorized_local_research_plan(tmp_path, monkeypatch)
    plan["data_policy"]["physical_isolation"]["negative_test_evidence_ref"] = None
    with pytest.raises(PermissionError, match="negative-test evidence requires"):
        validate_plan(plan)


def test_authorized_local_research_requires_explicit_user_evidence_reference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _authorized_local_research_plan(tmp_path, monkeypatch)
    plan["approval"]["project_owner_authorization"]["evidence_ref"] = None

    with pytest.raises(ValueError, match="explicit authorization evidence reference"):
        validate_plan(plan)


def test_authorized_local_research_cannot_enable_locked_final_evaluation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _authorized_local_research_plan(tmp_path, monkeypatch)
    plan["approval"]["locked_final_evaluation_authorized"] = True

    with pytest.raises(ValueError, match="locked-final evaluation must remain unauthorized"):
        validate_plan(plan)


def test_authorized_local_research_rejects_fake_sha_even_when_evidence_file_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _authorized_local_research_plan(tmp_path, monkeypatch)
    plan["data_policy"]["physical_isolation"]["evidence_ref"] = "sha256:" + "0" * 64

    with pytest.raises(ValueError, match="SHA-256 does not match"):
        validate_plan(plan)


def test_authorized_local_research_rejects_missing_isolation_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _authorized_local_research_plan(tmp_path, monkeypatch)
    evidence_path = tmp_path / plan["data_policy"]["physical_isolation"]["evidence_path"]
    evidence_path.unlink()

    with pytest.raises(PermissionError, match="file is missing"):
        validate_plan(plan)


def test_authorized_local_research_rejects_missing_negative_test_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _authorized_local_research_plan(tmp_path, monkeypatch)
    evidence_path = (
        tmp_path / plan["data_policy"]["physical_isolation"]["negative_test_evidence_path"]
    )
    evidence_path.unlink()

    with pytest.raises(PermissionError, match="file is missing"):
        validate_plan(plan)


def test_authorized_local_research_rejects_symlink_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _authorized_local_research_plan(tmp_path, monkeypatch)
    isolation = plan["data_policy"]["physical_isolation"]
    evidence_path = tmp_path / isolation["evidence_path"]
    target = tmp_path / "outside.json"
    target.write_bytes(evidence_path.read_bytes())
    evidence_path.unlink()
    evidence_path.symlink_to(target)

    with pytest.raises(PermissionError, match="non-symlink"):
        validate_plan(plan)


def test_authorized_local_research_rejects_evidence_path_outside_data_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _authorized_local_research_plan(tmp_path, monkeypatch)
    plan["data_policy"]["physical_isolation"]["evidence_path"] = "artifacts/other/report.json"

    with pytest.raises(PermissionError, match="under artifacts/data-isolation"):
        validate_plan(plan)


def test_authorized_local_research_rejects_wrong_environment_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _authorized_local_research_plan(tmp_path, monkeypatch)
    isolation = plan["data_policy"]["physical_isolation"]
    report_path = tmp_path / isolation["evidence_path"]
    report = json.loads(report_path.read_text(encoding="utf-8"))
    report["environment_id"] = "docker:other-engine"
    isolation["evidence_ref"] = _write_evidence(tmp_path, isolation["evidence_path"], report)

    with pytest.raises(PermissionError, match="exactly match target_environment_id"):
        validate_plan(plan)


def test_authorized_local_research_rejects_failed_role_negative_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _authorized_local_research_plan(tmp_path, monkeypatch)
    isolation = plan["data_policy"]["physical_isolation"]
    negative_path = tmp_path / isolation["negative_test_evidence_path"]
    report = json.loads(negative_path.read_text(encoding="utf-8"))
    report["checks"]["training_cannot_read_raw"] = False
    isolation["negative_test_evidence_ref"] = _write_evidence(
        tmp_path, isolation["negative_test_evidence_path"], report
    )
    main_report_path = tmp_path / isolation["evidence_path"]
    main_report = json.loads(main_report_path.read_text(encoding="utf-8"))
    main_report["negative_checks_sha256"] = isolation["negative_test_evidence_ref"].removeprefix(
        "sha256:"
    )
    isolation["evidence_ref"] = _write_evidence(tmp_path, isolation["evidence_path"], main_report)

    with pytest.raises(PermissionError, match="every required role/mount negative check"):
        validate_plan(plan)


def test_authorized_local_research_requires_isolation_report_to_bind_negative_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _authorized_local_research_plan(tmp_path, monkeypatch)
    isolation = plan["data_policy"]["physical_isolation"]
    report_path = tmp_path / isolation["evidence_path"]
    report = json.loads(report_path.read_text(encoding="utf-8"))
    report["negative_checks_sha256"] = "0" * 64
    isolation["evidence_ref"] = _write_evidence(tmp_path, isolation["evidence_path"], report)

    with pytest.raises(PermissionError, match="bind the exact negative-check evidence"):
        validate_plan(plan)


def test_authorized_local_research_rejects_example_source_and_unreviewed_terms(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _authorized_local_research_plan(tmp_path, monkeypatch)
    plan["data_policy"]["source_provenance"]["source_record"]["reference"] = (
        "https://example.invalid/gmsc-source"
    )
    with pytest.raises(ValueError, match="official HTTPS Kaggle URL"):
        validate_plan(plan)

    plan = _authorized_local_research_plan(tmp_path, monkeypatch)
    plan["data_policy"]["terms_of_use"].pop("reviewer_id")
    with pytest.raises(PermissionError, match="reviewer identifier"):
        validate_plan(plan)

    plan = _authorized_local_research_plan(tmp_path, monkeypatch)
    plan["data_policy"]["terms_of_use"]["scope"] = "PRODUCTION"
    with pytest.raises(PermissionError, match="LOCAL_RESEARCH_ONLY"):
        validate_plan(plan)


def test_local_research_rejects_missing_or_ambiguous_terms_purpose(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _authorized_local_research_plan(tmp_path, monkeypatch)
    plan["data_policy"]["terms_of_use"].pop("permitted_purposes")
    with pytest.raises(PermissionError, match="explicitly permit local research"):
        validate_plan(plan)

    plan = _authorized_local_research_plan(tmp_path, monkeypatch)
    plan["data_policy"]["terms_of_use"]["permitted_purposes"] = ["RESEARCH"]
    with pytest.raises(PermissionError, match="explicitly permit local research"):
        validate_plan(plan)

    plan = _authorized_local_research_plan(tmp_path, monkeypatch)
    plan["data_policy"]["terms_of_use"]["purpose_statement"] = "General data use"
    with pytest.raises(PermissionError, match="does not match the declared processing purpose"):
        validate_plan(plan)


def test_local_research_rejects_unversioned_terms_url_without_captured_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _authorized_local_research_plan(tmp_path, monkeypatch)
    terms = plan["data_policy"]["terms_of_use"]
    terms["evidence_ref"] = terms["terms_document_url"]
    terms.pop("evidence_path")

    with pytest.raises(PermissionError, match="SHA-256 of the reviewed terms snapshot"):
        validate_plan(plan)


def test_local_research_rejects_source_archive_or_source_manifest_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _authorized_local_research_plan(tmp_path, monkeypatch)
    plan["data_policy"]["source_archive_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="pinned manifest"):
        validate_plan(plan)

    plan = _authorized_local_research_plan(tmp_path, monkeypatch)
    plan["data_policy"]["source_provenance"]["source_record"]["archive_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="bind the exact pinned archive SHA-256"):
        validate_plan(plan)


def test_authorized_local_research_accepts_captured_terms_only_after_hash_verification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _authorized_local_research_plan(tmp_path, monkeypatch)
    terms_path = "artifacts/data-isolation/kaggle-terms-capture.txt"
    terms_file = tmp_path / terms_path
    terms_file.write_text(
        "Synthetic captured terms document for validator tests.\n", encoding="utf-8"
    )
    terms_ref = "sha256:" + hashlib.sha256(terms_file.read_bytes()).hexdigest()
    plan["data_policy"]["terms_of_use"].update(
        {"evidence_ref": terms_ref, "evidence_path": terms_path}
    )

    validate_plan(plan)

    plan["data_policy"]["terms_of_use"]["evidence_ref"] = "sha256:" + "f" * 64
    with pytest.raises(ValueError, match="captured terms evidence SHA-256"):
        validate_plan(plan)


def test_authorized_local_research_rejects_non_strict_json_and_oversized_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _authorized_local_research_plan(tmp_path, monkeypatch)
    isolation = plan["data_policy"]["physical_isolation"]
    evidence_path = tmp_path / isolation["evidence_path"]
    evidence_path.write_text('{"status":"PASS","status":"PASS"}', encoding="utf-8")
    isolation["evidence_ref"] = "sha256:" + hashlib.sha256(evidence_path.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="duplicate keys"):
        validate_plan(plan)

    plan = _authorized_local_research_plan(tmp_path, monkeypatch)
    isolation = plan["data_policy"]["physical_isolation"]
    evidence_path = tmp_path / isolation["evidence_path"]
    evidence_path.write_bytes(b"x" * (preregistration._MAX_EVIDENCE_BYTES + 1))
    isolation["evidence_ref"] = "sha256:" + hashlib.sha256(evidence_path.read_bytes()).hexdigest()
    with pytest.raises(PermissionError, match="size cap"):
        validate_plan(plan)


def test_preregistration_rejects_changing_the_locked_split() -> None:
    plan = deepcopy(load_plan())
    plan["split"]["ratios"]["locked_final"] = 0.2

    with pytest.raises(ValueError, match="split ratios"):
        validate_plan(plan)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("split", "seed"), 42),
        (("split", "group_key"), "row index"),
        (("split", "require_zero_raw_and_canonical_cross_split_overlap"), False),
        (("split", "development_cv", "shuffle"), False),
        (("split", "development_cv", "seed"), 42),
    ],
)
def test_preregistration_rejects_changed_split_boundaries(
    path: tuple[str, ...], value: object
) -> None:
    plan = deepcopy(load_plan())
    target = plan
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value

    with pytest.raises(ValueError, match="split boundaries|development CV split boundaries"):
        validate_plan(plan)


def test_archive_metadata_verifier_checks_exact_bytes_and_central_directory_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive_path = tmp_path / "synthetic.zip"
    members = {name: b"synthetic metadata fixture" for name in EXPECTED_MEMBERS}
    with ZipFile(archive_path, "w", compression=ZIP_STORED) as archive:
        for name, payload in members.items():
            archive.writestr(name, payload)
    with ZipFile(archive_path) as archive:
        expected_members = {
            info.filename: (info.compress_size, info.file_size) for info in archive.infolist()
        }
        total_uncompressed = sum(info.file_size for info in archive.infolist())
    monkeypatch.setattr(
        preregistration,
        "EXPECTED_ARCHIVE_SHA256",
        hashlib.sha256(archive_path.read_bytes()).hexdigest(),
    )
    monkeypatch.setattr(preregistration, "EXPECTED_ARCHIVE_BYTES", archive_path.stat().st_size)
    monkeypatch.setattr(preregistration, "EXPECTED_TOTAL_UNCOMPRESSED_BYTES", total_uncompressed)
    monkeypatch.setattr(preregistration, "EXPECTED_ARCHIVE_MEMBERS", expected_members)

    def reject_member_read(*args: object, **kwargs: object) -> None:
        raise AssertionError("ZIP member payload access is forbidden during metadata verification")

    monkeypatch.setattr(archive_adapter.ZipFile, "open", reject_member_read)
    monkeypatch.setattr(archive_adapter.ZipFile, "read", reject_member_read)

    preregistration.validate_archive_metadata(archive_path)

    monkeypatch.setattr(preregistration, "EXPECTED_ARCHIVE_BYTES", archive_path.stat().st_size + 1)
    with pytest.raises(ValueError, match="byte size differs"):
        preregistration.validate_archive_metadata(archive_path)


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


def test_technical_specification_records_actual_authoritative_source_sha256() -> None:
    assert preregistration.validate_source_hash_provenance() == (
        preregistration.AUTHORITATIVE_SOURCE_SHA256
    )


def test_source_hash_provenance_rejects_a_stale_pinned_digest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(preregistration, "AUTHORITATIVE_SOURCE_SHA256", "0" * 64)
    with pytest.raises(ValueError, match="provenance is stale"):
        preregistration.validate_source_hash_provenance()


def test_source_hash_provenance_rejects_local_source_bytes_that_disagree_with_pin(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    digest = "0" * 64
    source_path = tmp_path / "CreditShield-Agent.md"
    source_path.write_text("different source bytes", encoding="utf-8")
    specification_path = tmp_path / "TECHNICAL_SPECIFICATION.md"
    specification_path.write_text(
        "**Исходный нормативный источник:** `CreditShield-Agent.md`, редакция 6, "
        f"SHA-256 `{digest}`",
        encoding="utf-8",
    )
    monkeypatch.setattr(preregistration, "AUTHORITATIVE_SOURCE_SHA256", digest)
    monkeypatch.setattr(preregistration, "SOURCE_PATH", source_path)
    monkeypatch.setattr(preregistration, "SPECIFICATION_PATH", specification_path)

    with pytest.raises(ValueError, match="source hash changed"):
        preregistration.validate_source_hash_provenance()


def test_source_hash_provenance_uses_pinned_digest_when_untracked_source_is_absent(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(preregistration, "SOURCE_PATH", tmp_path / "CreditShield-Agent.md")

    assert not preregistration.SOURCE_PATH.exists()
    assert preregistration.validate_source_hash_provenance() == (
        preregistration.AUTHORITATIVE_SOURCE_SHA256
    )
