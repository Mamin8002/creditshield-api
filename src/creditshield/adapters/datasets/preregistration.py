"""Validate the frozen GMSC model preregistration without accessing data."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import tomllib
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from creditshield.adapters.datasets.archive import audit_archive

ROOT = Path(__file__).resolve().parents[4]
PLAN_PATH = ROOT / "configs" / "ml" / "gmsc_preregistration.json"
EVIDENCE_ROOT = ROOT / "artifacts" / "data-isolation"
SOURCE_PATH = ROOT / "CreditShield-Agent.md"
SPECIFICATION_PATH = ROOT / "docs" / "TECHNICAL_SPECIFICATION.md"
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
_MAX_EVIDENCE_BYTES = 256 * 1024
_ROLE_ALLOWED_MOUNTS = {
    "preparation": {
        "raw": True,
        "prepared": False,
        "calibration": False,
        "locked_final": False,
    },
    "training": {"prepared": True, "training_output": False},
    "calibration": {
        "prepared": True,
        "training_output": True,
        "calibration": True,
        "frozen_bundle": False,
    },
    "evaluator": {"frozen_bundle": True, "locked_final": True},
    "api": {"frozen_bundle": True},
    "worker": {"frozen_bundle": True},
}
_ROLE_UIDS = {
    "preparation": 21001,
    "training": 21002,
    "calibration": 21003,
    "evaluator": 21004,
    "api": 21005,
    "worker": 21006,
}
_ROLE_POSITIVE_READ_CHECKS = {
    "preparation": {"raw": True},
    "training": {"prepared": True},
    "calibration": {"prepared": True, "training_output": True, "calibration": True},
    "evaluator": {"frozen_bundle": True, "locked_final": True},
    "api": {"frozen_bundle": True},
    "worker": {"frozen_bundle": True},
}
_ROLE_POSITIVE_WRITE_CHECKS = {
    "preparation": {"prepared": True, "calibration": True, "locked_final": True},
    "training": {"training_output": True},
    "calibration": {"frozen_bundle": True},
    "evaluator": {},
    "api": {},
    "worker": {},
}
_REQUIRED_NEGATIVE_CHECKS = {
    "all_containers_use_distinct_unprivileged_uids",
    "all_read_only_mounts_reject_writes",
    "api_cannot_read_locked_final",
    "api_cannot_read_raw",
    "calibration_cannot_read_locked_final",
    "evaluator_can_read_only_frozen_bundle_and_locked_final",
    "evaluator_cannot_read_calibration",
    "evaluator_cannot_read_development",
    "evaluator_cannot_read_raw",
    "only_synthetic_sentinel_zones_are_mounted",
    "preparation_can_read_raw",
    "preparation_can_write_output_zones",
    "training_cannot_read_raw",
    "training_cannot_read_calibration",
    "training_cannot_read_locked_final",
    "worker_cannot_read_locked_final",
    "worker_cannot_read_raw",
}
AUTHORITATIVE_SOURCE_SHA256 = "809ed56538680fc20f55fcf23dba66983b6c6ae7c99ed29d05cd7519599b9ed3"
_DRAFT_PERMISSIONS = {
    "archive SHA-256 and ZIP central-directory metadata",
    "synthetic fixtures for tests",
    "code and preregistration review",
}
EXPECTED_ARCHIVE_SHA256 = "e7fab05b971f058cbf73df3839bae2e16ae366de41c142c55064344c0b9ccac8"
EXPECTED_ARCHIVE_BYTES = 5_408_918
EXPECTED_TOTAL_UNCOMPRESSED_BYTES = 14_470_368
EXPECTED_ARCHIVE_MEMBERS = {
    "Data Dictionary.xls": (2_164, 14_848),
    "cs-test.csv": (1_880_528, 4_983_329),
    "cs-training.csv": (2_791_369, 7_564_965),
    "sampleEntry.csv": (734_251, 1_907_226),
}
EXPECTED_TERMS_PURPOSES = {
    "LOCAL_RESEARCH",
    "MODEL_TRAINING",
    "HYPERPARAMETER_SEARCH",
    "CALIBRATION",
}


def load_plan() -> dict[str, Any]:
    payload = json.loads(PLAN_PATH.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("preregistration root must be a JSON object")
    return payload


def require_gmsc_payload_access(plan: dict[str, Any]) -> None:
    """Fail closed unless the plan explicitly enables an admitted local training run.

    Local research does not require production signing or Model Owner preapproval.
    It does require confirmed terms and real isolation evidence. This function
    verifies bounded, hash-bound isolation reports. A synthetic CI report alone
    cannot authorize access: the report must include an explicit confirmation
    that this Docker engine is the target data-processing environment.
    """

    validate_plan(plan)
    approval = plan["approval"]
    validate_local_research_preconditions(plan, require_target_environment=True)
    if approval["training_authorized"] is not True:
        raise PermissionError("GMSC training remains paused; explicit authorization is still false")


def validate_source_hash_provenance() -> str:
    """Verify pinned provenance, and source bytes when the local source is present.

    The authoritative source is intentionally untracked, so CI may only have the
    pinned digest in the technical specification. A local checkout that includes
    the source gets the additional byte-for-byte verification.
    """

    specification = SPECIFICATION_PATH.read_text(encoding="utf-8")
    expected_line = (
        f"**Исходный нормативный источник:** `CreditShield-Agent.md`, редакция 6, "
        f"SHA-256 `{AUTHORITATIVE_SOURCE_SHA256}`"
    )
    if expected_line not in specification.splitlines():
        raise ValueError("technical specification source SHA-256 provenance is stale")
    if SOURCE_PATH.is_file():
        actual = hashlib.sha256(SOURCE_PATH.read_bytes()).hexdigest()
        if actual != AUTHORITATIVE_SOURCE_SHA256:
            raise ValueError("authoritative CreditShield-Agent.md source hash changed")
    return AUTHORITATIVE_SOURCE_SHA256


def validate_local_research_preconditions(
    plan: dict[str, Any], *, require_target_environment: bool = False
) -> None:
    """Validate local-research prerequisites without granting payload access.

    A signed Data Owner manifest and Model Owner preapproval are deliberately not
    prerequisites for local research under r6 §6/A10/R14 and §5.3. Confirmed
    source/terms and independently evidenced physical isolation remain required.
    """

    policy = plan.get("data_policy", {})
    provenance = policy.get("source_provenance", {})
    terms = policy.get("terms_of_use", {})
    isolation = policy.get("physical_isolation", {})
    if policy.get("source_archive_sha256") != EXPECTED_ARCHIVE_SHA256:
        raise ValueError("local research requires the pinned source archive SHA-256")
    _validate_terms_evidence(terms)
    if provenance.get("source_record_status") != "RECORDED":
        raise ValueError("local research requires a recorded source provenance status")
    source_record = provenance.get("source_record")
    _validate_kaggle_source_record(source_record)
    _validate_isolation_evidence(
        isolation,
        require_target_environment=require_target_environment,
    )


def _is_https_official_url(value: Any, hosts: set[str]) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        parsed = urlsplit(value)
        return (
            parsed.scheme == "https"
            and parsed.hostname is not None
            and parsed.hostname.lower() in hosts
            and parsed.username is None
            and parsed.password is None
            and parsed.port in (None, 443)
            and bool(parsed.path)
            and not parsed.fragment
        )
    except ValueError:
        return False


def _validate_kaggle_source_record(source_record: Any) -> None:
    if not isinstance(source_record, dict):
        raise ValueError("local research requires a recorded official Kaggle source URL")
    reference = source_record.get("reference")
    if source_record.get("publisher") != "Kaggle":
        raise ValueError("source record publisher must be Kaggle")
    if source_record.get("archive_sha256") != EXPECTED_ARCHIVE_SHA256:
        raise ValueError("source record must bind the exact pinned archive SHA-256")
    if not isinstance(reference, str):
        raise ValueError("source reference must be an official HTTPS Kaggle URL")
    if not _is_https_official_url(reference, {"kaggle.com", "www.kaggle.com"}):
        raise ValueError("source reference must be an official HTTPS Kaggle URL")
    parsed = urlsplit(reference)
    if parsed.hostname not in {"kaggle.com", "www.kaggle.com"} or not re.match(
        r"^/competitions/givemesomecredit/data/?$", parsed.path, re.IGNORECASE
    ):
        raise ValueError("source reference must identify the GiveMeSomeCredit Kaggle data page")


def _validate_terms_evidence(terms: Any) -> None:
    """Validate a recorded reviewer attestation; this is not a legal assessment."""

    if not isinstance(terms, dict) or terms.get("status") != "CONFIRMED":
        raise PermissionError("local research requires confirmed terms-of-use evidence")
    if terms.get("scope") != "LOCAL_RESEARCH_ONLY":
        raise PermissionError("terms-of-use evidence must be scoped to LOCAL_RESEARCH_ONLY")
    purposes = terms.get("permitted_purposes")
    if (
        not isinstance(purposes, list)
        or any(not isinstance(purpose, str) for purpose in purposes)
        or set(purposes) != EXPECTED_TERMS_PURPOSES
    ):
        raise PermissionError(
            "terms-of-use evidence must explicitly permit local research, model training, "
            "hyperparameter search and calibration"
        )
    if len(purposes) != len(EXPECTED_TERMS_PURPOSES):
        raise PermissionError("terms-of-use permitted_purposes must not contain duplicates")
    if terms.get("purpose_statement") != (
        "Local research and model development on the GiveMeSomeCredit training member"
    ):
        raise PermissionError(
            "terms-of-use evidence does not match the declared processing purpose"
        )
    reviewer = terms.get("reviewer_id")
    if not isinstance(reviewer, str) or not reviewer.strip():
        raise PermissionError("terms-of-use evidence requires a reviewer identifier")
    reviewed_at = terms.get("reviewed_at")
    if not isinstance(reviewed_at, str) or not reviewed_at.strip():
        raise PermissionError("terms-of-use evidence requires reviewed_at")
    try:
        reviewed = datetime.fromisoformat(reviewed_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise PermissionError("terms-of-use reviewed_at must be an ISO-8601 timestamp") from exc
    if reviewed.tzinfo is None or reviewed.utcoffset() is None:
        raise PermissionError("terms-of-use reviewed_at must include a timezone")
    terms_url = terms.get("terms_document_url")
    if not _is_https_official_url(terms_url, {"kaggle.com", "www.kaggle.com"}):
        raise PermissionError("terms evidence requires an official HTTPS Kaggle terms URL")
    assert isinstance(terms_url, str)
    if not re.fullmatch(r"/(terms|policies)/?", urlsplit(terms_url).path, re.IGNORECASE):
        raise PermissionError(
            "terms document URL must point to an official Kaggle terms/policies page"
        )
    evidence_ref = terms.get("evidence_ref")
    if not isinstance(evidence_ref, str) or not _SHA256_REFERENCE_RE.fullmatch(evidence_ref):
        raise PermissionError("terms evidence_ref must be a SHA-256 of the reviewed terms snapshot")
    data = _read_bounded_evidence_file(terms.get("evidence_path"), "terms evidence")
    if hashlib.sha256(data).hexdigest() != evidence_ref.removeprefix("sha256:"):
        raise ValueError("captured terms evidence SHA-256 does not match evidence_ref")


def _read_bounded_evidence_file(relative_path: Any, label: str) -> bytes:
    if not isinstance(relative_path, str) or not relative_path.strip():
        raise PermissionError(f"{label} requires an evidence_path")
    candidate = Path(relative_path)
    if (
        candidate.is_absolute()
        or ".." in candidate.parts
        or candidate.parts[:2]
        != (
            "artifacts",
            "data-isolation",
        )
    ):
        raise PermissionError(f"{label} path must be under artifacts/data-isolation/")
    relative_file = Path(*candidate.parts[2:])
    directories = (
        EVIDENCE_ROOT.parent,
        EVIDENCE_ROOT,
        *(
            EVIDENCE_ROOT.joinpath(*relative_file.parts[:index])
            for index in range(1, len(relative_file.parts))
        ),
    )
    for directory in directories:
        try:
            mode = directory.lstat().st_mode
            if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
                raise PermissionError(f"{label} parent directories must be real directories")
        except OSError as exc:
            raise PermissionError(f"{label} parent directory is missing") from exc
    try:
        evidence_root = EVIDENCE_ROOT.resolve(strict=True)
    except OSError as exc:
        raise PermissionError(f"{label} evidence directory is missing") from exc
    path = evidence_root / relative_file
    try:
        if stat.S_ISLNK(path.lstat().st_mode):
            raise PermissionError(f"{label} must be a regular non-symlink file")
        resolved = path.resolve(strict=True)
        resolved.relative_to(evidence_root)
    except PermissionError:
        raise
    except (OSError, ValueError) as exc:
        raise PermissionError(
            f"{label} file is missing or escapes artifacts/data-isolation/"
        ) from exc
    flags = os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as exc:
        raise PermissionError(f"{label} must be a regular non-symlink file") from exc
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > _MAX_EVIDENCE_BYTES:
            raise PermissionError(
                f"{label} must be a regular file within the {_MAX_EVIDENCE_BYTES}-byte size cap"
            )
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            data = stream.read(_MAX_EVIDENCE_BYTES + 1)
        if len(data) > _MAX_EVIDENCE_BYTES:
            raise PermissionError(f"{label} exceeds the {_MAX_EVIDENCE_BYTES}-byte size cap")
        return data
    finally:
        os.close(descriptor)


def _strict_json_object(data: bytes, label: str) -> dict[str, Any]:
    def reject_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"{label} JSON contains duplicate keys")
            result[key] = value
        return result

    try:
        decoded = data.decode("utf-8", errors="strict")
        value = json.loads(
            decoded,
            object_pairs_hook=reject_duplicates,
            parse_constant=lambda token: _reject_json_constant(token, label),
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{label} must be strict UTF-8 JSON") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} JSON root must be an object")
    return value


def _reject_json_constant(token: str, label: str) -> None:
    raise ValueError(f"{label} JSON contains invalid constant {token}")


def _validate_isolation_evidence(
    isolation: Any, *, require_target_environment: bool = False
) -> None:
    if not isinstance(isolation, dict) or isolation.get("status") != "VERIFIED":
        raise PermissionError("local research requires verified physical isolation evidence")
    environment_id = isolation.get("target_environment_id")
    if not isinstance(environment_id, str) or not environment_id.strip():
        raise PermissionError("physical isolation requires target_environment_id")
    evidence_specs = (
        ("evidence_path", "evidence_ref", "isolation evidence"),
        ("negative_test_evidence_path", "negative_test_evidence_ref", "negative-test evidence"),
    )
    reports: list[dict[str, Any]] = []
    report_bytes: list[bytes] = []
    for path_field, hash_field, label in evidence_specs:
        reference = isolation.get(hash_field)
        if not isinstance(reference, str) or not _SHA256_REFERENCE_RE.fullmatch(reference):
            raise PermissionError(f"{label} requires a SHA-256 evidence_ref")
        data = _read_bounded_evidence_file(isolation.get(path_field), label)
        if hashlib.sha256(data).hexdigest() != reference.removeprefix("sha256:"):
            raise ValueError(f"{label} SHA-256 does not match its evidence_ref")
        report_bytes.append(data)
        reports.append(_strict_json_object(data, label))
    for report in reports:
        if report.get("schema_version") != 1 or report.get("status") != "PASS":
            raise PermissionError("physical isolation evidence report status must be PASS")
        if report.get("environment_id") != environment_id:
            raise PermissionError(
                "isolation evidence environment_id must exactly match target_environment_id"
            )
        if report is reports[0] and report.get("profile") not in {
            "SYNTHETIC_ONLY",
            "synthetic-only",
        }:
            raise PermissionError(
                "isolation evidence must be a synthetic-only report with no real data access"
            )
    if (
        reports[0].get("real_data_accessed") is not False
        or reports[0].get("model_weights_accessed") is not False
    ):
        raise PermissionError(
            "isolation report must explicitly state no real data or model weights were accessed"
        )
    if require_target_environment:
        confirmation = reports[0].get("target_environment_confirmation")
        if (
            reports[0].get("target_environment_verified") is not True
            or reports[0].get("evidence_scope") != "target-environment-synthetic-sentinels"
            or not isinstance(confirmation, dict)
            or confirmation.get("method") != "typed-docker-engine-id"
            or confirmation.get("docker_engine_id") != environment_id
        ):
            raise PermissionError(
                "local training requires explicit confirmation of the target Docker environment"
            )
        confirmed_at = confirmation.get("confirmed_at")
        if not isinstance(confirmed_at, str):
            raise PermissionError("target environment confirmation requires confirmed_at")
        try:
            confirmed = datetime.fromisoformat(confirmed_at.replace("Z", "+00:00"))
        except ValueError as exc:
            raise PermissionError(
                "target environment confirmation timestamp must be ISO-8601"
            ) from exc
        if confirmed.tzinfo is None or confirmed.utcoffset() is None:
            raise PermissionError(
                "target environment confirmation timestamp must include a timezone"
            )
        if reports[0].get("working_tree_dirty") is not False:
            raise PermissionError(
                "target environment evidence requires a clean tracked working tree"
            )
        if reports[0].get("git_sha") != _current_git_sha() or not _working_tree_clean():
            raise PermissionError(
                "target environment evidence must match the current clean Git revision"
            )
    if (
        reports[0].get("negative_checks_path") != isolation.get("negative_test_evidence_path")
        or reports[0].get("negative_checks_sha256") != hashlib.sha256(report_bytes[1]).hexdigest()
    ):
        raise PermissionError(
            "isolation report must bind the exact negative-check evidence file and hash"
        )
    if reports[0].get("git_sha") != reports[1].get("git_sha"):
        raise PermissionError(
            "isolation and negative-check reports must identify the same Git revision"
        )
    _validate_isolation_role_report(reports[0])
    _validate_role_negative_checks(reports[1])


def _validate_isolation_role_report(report: dict[str, Any]) -> None:
    _validate_report_metadata(report)
    roles = report.get("roles")
    if not isinstance(roles, dict) or set(roles) != set(_ROLE_ALLOWED_MOUNTS):
        raise PermissionError("isolation report must contain exactly the six declared roles")
    uids = report.get("uids")
    if not isinstance(uids, dict) or uids != _ROLE_UIDS:
        raise PermissionError("isolation report UID map differs from the declared identities")
    observed_uids: set[int] = set()
    for role, allowed_mounts in _ROLE_ALLOWED_MOUNTS.items():
        result = roles.get(role)
        if not isinstance(result, dict) or result.get("status") != "PASS":
            raise PermissionError(f"isolation report role {role} did not PASS")
        uid = result.get("uid")
        if uid != _ROLE_UIDS[role] or uid in observed_uids:
            raise PermissionError(
                f"isolation report role {role} UID differs from the harness identity"
            )
        observed_uids.add(uid)
        if result.get("container_image") != report.get("container_image"):
            raise PermissionError(f"isolation report role {role} used an unexpected image")
        mounts = result.get("mounts")
        if not isinstance(mounts, list):
            raise PermissionError(f"isolation report role {role} has no mount inventory")
        observed_mounts: dict[str, bool] = {}
        for item in mounts:
            if not isinstance(item, dict):
                raise PermissionError(f"isolation report role {role} has an invalid mount record")
            zone = item.get("zone")
            if not isinstance(zone, str) or zone in observed_mounts:
                raise PermissionError(
                    f"isolation report role {role} has duplicate/invalid mount zones"
                )
            if item.get("target") != f"/zones/{zone}" or not isinstance(
                item.get("read_only"), bool
            ):
                raise PermissionError(f"isolation report role {role} has invalid mount target/mode")
            observed_mounts[zone] = item["read_only"]
        if observed_mounts != allowed_mounts:
            raise PermissionError(
                f"isolation report role {role} mount inventory differs from policy"
            )
        positive_reads = result.get("positive_read_checks")
        expected_reads = _ROLE_POSITIVE_READ_CHECKS[role]
        if positive_reads != expected_reads:
            raise PermissionError(
                f"isolation report role {role} positive read checks differ from policy"
            )
        positive_writes = result.get("positive_write_checks")
        expected_writes = _ROLE_POSITIVE_WRITE_CHECKS[role]
        if positive_writes != expected_writes:
            raise PermissionError(
                f"isolation report role {role} positive write checks differ from policy"
            )
        denied_writes = result.get("read_only_write_denied_checks")
        expected_denied = {zone: True for zone, read_only in allowed_mounts.items() if read_only}
        if denied_writes != expected_denied:
            raise PermissionError(
                f"isolation report role {role} read-only write checks differ from policy"
            )
        _validate_digest_map(result.get("read_sha256"), set(expected_reads), f"{role} read hashes")
        _validate_digest_map(
            result.get("write_sha256"), set(expected_writes), f"{role} write hashes"
        )
        _require_sha256(result.get("probe_stdout_sha256"), f"{role} probe output hash")


def _validate_report_metadata(report: dict[str, Any]) -> None:
    git_sha = report.get("git_sha")
    if not isinstance(git_sha, str) or re.fullmatch(r"[0-9a-f]{40}", git_sha) is None:
        raise PermissionError("isolation report requires a full lowercase Git SHA")
    container_image = report.get("container_image")
    container_digest = report.get("container_image_digest")
    if (
        not isinstance(container_image, str)
        or not isinstance(container_digest, str)
        or not _SHA256_REFERENCE_RE.fullmatch(container_digest)
        or not container_image.endswith(f"@{container_digest}")
    ):
        raise PermissionError("isolation report requires a digest-pinned container image")
    for field in ("harness_sha256", "image_inspect_sha256", "tracked_diff_sha256"):
        _require_sha256(report.get(field), f"isolation report {field}")
    if (
        not isinstance(report.get("docker_server_version"), str)
        or not report["docker_server_version"]
    ):
        raise PermissionError("isolation report requires the Docker server version")
    if not isinstance(report.get("working_tree_dirty"), bool):
        raise PermissionError("isolation report requires a working_tree_dirty boolean")
    if not isinstance(report.get("target_environment_verified"), bool):
        raise PermissionError("isolation report requires a target_environment_verified boolean")
    if not isinstance(report.get("evidence_scope"), str) or not report["evidence_scope"]:
        raise PermissionError("isolation report requires an evidence_scope")
    if report.get("failures") != []:
        raise PermissionError("isolation report must contain an empty failures list")
    sentinel_hashes = report.get("sentinel_sha256")
    _validate_digest_map(
        sentinel_hashes,
        {"raw", "prepared", "calibration", "locked_final"},
        "sentinel hashes",
    )
    implementation_hashes = report.get("implementation_sha256")
    if not isinstance(implementation_hashes, dict) or not implementation_hashes:
        raise PermissionError("isolation report requires implementation file hashes")
    for relative_path, expected_hash in implementation_hashes.items():
        _require_sha256(expected_hash, f"implementation hash for {relative_path}")
        candidate = ROOT / relative_path
        path = candidate.resolve()
        if candidate.is_symlink() or not path.is_relative_to(ROOT) or not path.is_file():
            raise PermissionError(f"isolation implementation path is unavailable: {relative_path}")
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected_hash:
            raise PermissionError(f"isolation implementation changed: {relative_path}")
    harness_path = ROOT / "scripts" / "check_data_isolation.py"
    if (
        not harness_path.is_file()
        or harness_path.is_symlink()
        or hashlib.sha256(harness_path.read_bytes()).hexdigest() != report["harness_sha256"]
    ):
        raise PermissionError("isolation harness hash does not match the current implementation")


def _validate_digest_map(value: Any, expected_keys: set[str], label: str) -> None:
    if not isinstance(value, dict) or set(value) != expected_keys:
        raise PermissionError(f"{label} must contain exactly the expected entries")
    for key, digest in value.items():
        _require_sha256(digest, f"{label} entry {key}")


def _require_sha256(value: Any, label: str) -> None:
    if not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
        raise PermissionError(f"{label} must be a lowercase SHA-256 digest")


def _current_git_sha() -> str:
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _working_tree_clean() -> bool:
    result = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    entries = [line for line in result.stdout.splitlines() if line[3:] != "CreditShield-Agent.md"]
    return not entries


def _validate_role_negative_checks(report: dict[str, Any]) -> None:
    checks = report.get("checks")
    if not isinstance(checks, dict) or set(checks) != _REQUIRED_NEGATIVE_CHECKS:
        raise PermissionError("negative-test report must contain the exact required role checks")
    if any(value is not True for value in checks.values()):
        raise PermissionError("every required role/mount negative check must pass")


def validate_archive_metadata(path: Path) -> None:
    """Verify the pinned ZIP bytes and central-directory metadata only."""

    audit = audit_archive(path, expected_sha256=EXPECTED_ARCHIVE_SHA256)
    if audit.archive_bytes != EXPECTED_ARCHIVE_BYTES:
        raise ValueError("GMSC archive byte size differs from the pinned metadata")
    if audit.total_uncompressed_bytes != EXPECTED_TOTAL_UNCOMPRESSED_BYTES:
        raise ValueError("GMSC archive total uncompressed size differs from the pinned metadata")
    observed = {
        member.name: (member.compressed_bytes, member.uncompressed_bytes)
        for member in audit.members
    }
    if observed != EXPECTED_ARCHIVE_MEMBERS:
        raise ValueError("GMSC ZIP central-directory member metadata differs from the pinned set")
    if audit.payload_read:
        raise PermissionError("archive metadata verifier must never read member payloads")


def _validate_archive_manifest(policy: dict[str, Any]) -> None:
    if policy.get("source_archive_sha256") != EXPECTED_ARCHIVE_SHA256:
        raise ValueError("preregistration source archive SHA-256 differs from the pinned manifest")
    if policy.get("source_archive_bytes") != EXPECTED_ARCHIVE_BYTES:
        raise ValueError(
            "preregistration source archive byte size differs from the pinned manifest"
        )
    if policy.get("source_archive_total_uncompressed_bytes") != EXPECTED_TOTAL_UNCOMPRESSED_BYTES:
        raise ValueError(
            "preregistration source archive expanded size differs from the pinned manifest"
        )
    expected_members = [
        {"name": name, "compressed_bytes": sizes[0], "uncompressed_bytes": sizes[1]}
        for name, sizes in sorted(EXPECTED_ARCHIVE_MEMBERS.items())
    ]
    if policy.get("source_archive_members") != expected_members:
        raise ValueError("preregistration ZIP member metadata differs from the pinned manifest")


def validate_plan(plan: dict[str, Any]) -> None:
    validate_source_hash_provenance()
    status = plan.get("status")
    approval = plan.get("approval", {})
    data_policy = plan.get("data_policy", {})
    _validate_archive_manifest(data_policy)
    local_authorization = approval.get("project_owner_authorization", {})
    if local_authorization.get("status") not in {
        "NOT_AUTHORIZED_USER_PAUSE",
        "AUTHORIZED_LOCAL_RESEARCH",
    }:
        raise ValueError("project data-use authorization status is unsupported")
    if local_authorization.get("scope") != "LOCAL_HACKATHON_RESEARCH_ONLY":
        raise ValueError("local hackathon approval must be narrowly scoped")
    if local_authorization.get("commercial_use") is not False:
        raise ValueError("local hackathon approval must not authorize commercial use")
    if local_authorization.get("bank_decision_use") is not False:
        raise ValueError("local hackathon approval must not authorize bank decisions")
    if local_authorization.get("locked_final_evaluation") not in {
        "NOT_AUTHORIZED_USER_PAUSE",
        "NOT_AUTHORIZED_SEPARATE_APPROVAL_REQUIRED",
    }:
        raise ValueError("locked-final evaluation must remain separately unauthorized")
    model_acceptance = plan.get("model_acceptance", {})
    if (
        model_acceptance.get("model_owner_status") != "PENDING_FIRST_ACCEPTED_MODEL"
        or model_acceptance.get("approval_required_for")
        != "the first accepted/activated model only"
        or model_acceptance.get("approval_not_required_for")
        != "individual local research experiments"
        or model_acceptance.get("criteria_freeze") != "before the first experiment under r6 §5.3"
    ):
        raise ValueError("Model Owner approval scope must be limited to the first accepted model")
    if status == "PAUSED_BY_USER_PENDING_SOURCE_TERMS_AND_ISOLATION":
        if local_authorization.get("status") != "NOT_AUTHORIZED_USER_PAUSE":
            raise ValueError("paused plan must retain the current user-pause authorization status")
        if approval.get("training_authorized") is not False:
            raise ValueError("training must remain disabled while the plan is pending")
        if approval.get("locked_final_evaluation_authorized") is not False:
            raise ValueError("locked final evaluation must remain disabled in a draft plan")
        if data_policy.get("payload_access_status") != "BLOCKED_PENDING_SOURCE_TERMS_AND_ISOLATION":
            raise ValueError("paused plan must keep real GMSC payload access blocked")
        if approval.get("model_owner") != "PENDING_FIRST_ACCEPTED_MODEL":
            raise ValueError(
                "Model Owner approval must remain pending for the first accepted model"
            )
        if approval.get("model_owner_approval_ref") is not None:
            raise ValueError("no Model Owner approval exists before the first accepted model")
        if approval.get("data_owner_admission_manifest_sha256") is not None:
            raise ValueError(
                "local research must not require or claim a production Data Owner manifest"
            )
        if approval.get("security_owner_acl_evidence_ref") is not None:
            raise ValueError("current paused plan cannot claim unverified physical isolation")
        if set(data_policy.get("permitted_now", [])) != _DRAFT_PERMISSIONS:
            raise ValueError("paused plan may permit metadata audit and synthetic work only")
        # A local research plan must be structurally capable of recording source,
        # terms and physical-isolation evidence, but missing evidence keeps it paused.
        if not isinstance(data_policy.get("source_provenance"), dict):
            raise ValueError("local research plan must record source provenance state")
        if not isinstance(data_policy.get("terms_of_use"), dict):
            raise ValueError("local research plan must record terms-of-use state")
        if not isinstance(data_policy.get("physical_isolation"), dict):
            raise ValueError("local research plan must record physical-isolation state")
    elif status == "AUTHORIZED_LOCAL_RESEARCH":
        if local_authorization.get("status") != "AUTHORIZED_LOCAL_RESEARCH":
            raise ValueError(
                "authorized local research requires explicit project-owner authorization"
            )
        evidence_ref = local_authorization.get("evidence_ref")
        if not isinstance(evidence_ref, str) or not evidence_ref.strip():
            raise ValueError(
                "authorized local research requires an explicit authorization evidence reference"
            )
        if approval.get("training_authorized") is not True:
            raise ValueError("authorized local research must explicitly enable training")
        if approval.get("locked_final_evaluation_authorized") is not False:
            raise ValueError("locked-final evaluation must remain unauthorized")
        if local_authorization.get("locked_final_evaluation") != (
            "NOT_AUTHORIZED_SEPARATE_APPROVAL_REQUIRED"
        ):
            raise ValueError("locked-final evaluation requires a separate authorization")
        if data_policy.get("payload_access_status") != "AUTHORIZED_LOCAL_RESEARCH_ONLY":
            raise ValueError("authorized plan must be scoped to local research payload access")
        if approval.get("data_owner_admission_manifest_sha256") is not None:
            raise ValueError("local research must not claim a production Data Owner manifest")
        if set(data_policy.get("permitted_now", [])) != (
            _DRAFT_PERMISSIONS
            | {"local training and development experiments on admitted training member only"}
        ):
            raise ValueError(
                "authorized plan permissions must remain limited to local training research"
            )
        prohibited_now = set(data_policy.get("prohibited_now", []))
        if {
            "reading or extracting any GiveMeSomeCredit ZIP member payload",
            "training, hyperparameter search, tuning, calibration, or any real-data experiment",
        } & prohibited_now:
            raise ValueError(
                "authorized local research plan still prohibits its admitted training scope"
            )
        validate_local_research_preconditions(plan, require_target_environment=True)
    else:
        raise ValueError("unsupported GMSC preregistration approval status")

    execution_status = plan.get("current_execution_status", {})
    if status == "PAUSED_BY_USER_PENDING_SOURCE_TERMS_AND_ISOLATION":
        if execution_status.get("training") != "PAUSED_BY_USER_NOT_AUTHORIZED":
            raise ValueError("paused plan execution status must keep training blocked")
        if execution_status.get("locked_final_evaluation") != (
            "NOT_AUTHORIZED_USER_PAUSE_AND_LOCKED_FINAL_R07"
        ):
            raise ValueError("draft plan execution status must keep locked-final unauthorized")
    elif status == "AUTHORIZED_LOCAL_RESEARCH":
        if execution_status.get("training") != "AUTHORIZED_LOCAL_RESEARCH_ONLY":
            raise ValueError(
                "authorized plan execution status must explicitly scope local training"
            )
        if execution_status.get("locked_final_evaluation") != (
            "NOT_AUTHORIZED_SEPARATE_APPROVAL_REQUIRED"
        ):
            raise ValueError("authorized local research must keep locked-final unauthorized")
    if execution_status.get("hyperparameter_search") != "NOT_STARTED":
        raise ValueError("hyperparameter search must remain not started before the first run")
    if execution_status.get("calibration") != "NOT_STARTED":
        raise ValueError("calibration must remain not started before the first run")

    split = plan.get("split", {})
    ratios = split.get("ratios", {})
    if ratios != {"development": 0.7, "calibration": 0.15, "locked_final": 0.15}:
        raise ValueError("split ratios must stay 70/15/15")
    if (
        split.get("seed") != 7331
        or split.get("group_key")
        != "canonical numeric representation of the complete ten-feature vector"
        or split.get("raw_and_canonical_duplicate_metrics") is not True
        or split.get("require_zero_raw_and_canonical_cross_split_overlap") is not True
        or split.get("grouping_sensitivity_analysis_required_before_freeze") is not True
        or split.get("borrower_or_temporal_independence_claim") is not False
        or set(split.get("fail_closed", []))
        != {
            "no row-level fallback if group splitting fails",
            "fail if any split is empty or lacks either class",
            "fail if any raw or canonical duplicate vector crosses splits",
            "fail if target, index, or split indicator enters the feature matrix",
        }
    ):
        raise ValueError("split boundaries and leakage controls differ from the frozen plan")
    cv = split.get("development_cv", {})
    if cv.get("algorithm") != "StratifiedGroupKFold" or cv.get("n_splits") != 5:
        raise ValueError("development CV must remain five-fold grouped stratified")
    if cv.get("training_preprocessing_fit_scope") != "training fold only":
        raise ValueError("preprocessing must be fitted inside each training fold")
    if (
        cv.get("shuffle") is not True
        or cv.get("seed") != 7331
        or cv.get("same_fold_assignments_for_all_model_families") is not True
        or cv.get("validation_prevalence")
        != "natural; no resampling or reweighting of validation folds"
    ):
        raise ValueError("development CV split boundaries differ from the frozen plan")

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
            "locked-final remains unauthorized during the current user pause; "
            "any later opening requires separate explicit user authorization after freeze"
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--archive",
        type=Path,
        help="optional local ZIP path for exact SHA/size/central-directory verification",
    )
    try:
        args = parser.parse_args(argv)
        plan = load_plan()
        validate_plan(plan)
        if args.archive is not None:
            validate_archive_metadata(args.archive)
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        print(f"GMSC preregistration invalid: {exc}")
        return 2
    digest = hashlib.sha256(PLAN_PATH.read_bytes()).hexdigest()
    print(f"GMSC preregistration valid; sha256={digest}")
    lock_digest = hashlib.sha256((ROOT / "uv.lock").read_bytes()).hexdigest()
    print(f"ML dependency lock sha256={lock_digest}")
    training_authorized = str(plan["approval"]["training_authorized"]).lower()
    print(f"status={plan['status']}; training_authorized={training_authorized}")
    print(
        "Local research prerequisites are source/terms and physical isolation; "
        "this validation does not grant payload access or authorize training."
    )
    if args.archive is not None:
        print(
            "Archive SHA-256, byte size and ZIP central-directory metadata verified; "
            "no member payload read."
        )
    else:
        print("Archive metadata not rechecked (no --archive supplied).")
    print("No dataset member payloads were opened. Current user pause remains in force.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
