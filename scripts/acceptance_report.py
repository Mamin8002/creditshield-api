"""Build and validate SHA-bound acceptance evidence reports.

The immutable ID set is intentionally held in code so deleting an ID from the
Markdown registry cannot also delete it from the expected report.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
REPORT_SCHEMA = "creditshield-acceptance-report-v1"
REGISTRY_VERSION = "creditshield-acceptance-ids-v1"
BASELINE_MANIFEST_SHA256 = "8872fc7479e0f6d4dfb2e427fe792f207595fa759573027e02db9e1087ab8c6c"
BASELINE_IDS = {
    *(f"A{i:02d}" for i in range(1, 11)),
    *(f"R{i:02d}" for i in range(1, 17)),
    *(f"V5-{i:02d}" for i in range(1, 13)),
    *(f"E2E-{i:02d}" for i in range(1, 12)),
    *(f"SCN-{i:02d}" for i in range(1, 17)),
}
SUPPLEMENTARY_IDS = {f"SUP-{i:03d}" for i in range(1, 13)}
EXPECTED_IDS = BASELINE_IDS | SUPPLEMENTARY_IDS
ALLOWED_PROFILES = {
    "SYNTHETIC",
    "FACTS_ONLY",
    "GMSC_RESEARCH",
    "BANK_VALIDATED",
    "QWEN_CPU",
    "LOCAL_OPS",
    "RESTORE_LAB",
    "PRODUCTION",
}
STATUSES = {"PASS", "FAIL", "PARTIAL", "BLOCKED", "NOT_TESTED"}

ENGINEERING_REQUIRED = BASELINE_IDS | {
    *(f"SUP-{i:03d}" for i in range(1, 11)),
    "SUP-012",
}
PILOT_REQUIRED = {
    "A01",
    "A02",
    "A03",
    "A04",
    "A06",
    "A07",
    "R01",
    "R02",
    "R03",
    "R04",
    "R12",
    "V5-01",
    "V5-02",
    "V5-05",
    "V5-07",
    "E2E-01",
    "E2E-02",
    "E2E-04",
    "E2E-05",
    "E2E-06",
    "E2E-07",
    "E2E-08",
    "E2E-09",
    "SCN-02",
    "SCN-03",
    "SCN-06",
    "SCN-09",
    "SCN-11",
    "SUP-011",
}
PRODUCTION_REQUIRED = {
    "A04",
    "A08",
    "A09",
    "A10",
    "R10",
    "R11",
    "R14",
    "V5-10",
    "E2E-10",
    "SUP-006",
    "SUP-008",
    "SUP-011",
}

ENGINEERING_GATES = {
    "gmsc_training_verified",
    "contributions_verified",
    "http_path_verified",
    "postgres_tenant_verified",
    "lab_restore_verified",
    "qwen_gguf_verified",
    "qwen_memory_verified",
}
PILOT_GATES = {
    "bank_profile_approved",
    "reason_catalog_approved",
    "local_validation_verified",
    "bank_joint_acceptance_verified",
}
PRODUCTION_GATES = {
    "production_trust_roots_verified",
    "target_restore_verified",
    "legal_review_verified",
    "external_owner_signoffs_verified",
    "target_capacity_verified",
}
ALLOWED_GATES = (
    ENGINEERING_GATES
    | PILOT_GATES
    | PRODUCTION_GATES
    | {"commercial_metering_enabled", "metering_policy_approved"}
)

# These are intentionally focused regression suites, not full acceptance
# implementations. A successful focused run therefore yields PARTIAL only.
FOCUSED_SUITES: dict[str, tuple[str, ...]] = {
    "A01": (
        "tests/unit/test_core_explanations.py",
        "tests/unit/test_core_verification.py",
        "tests/unit/test_disclosure_policy_model.py",
    ),
    "A02": (
        "tests/contracts/test_feature_schema.py",
        "tests/unit/test_api_decisions.py",
        "tests/unit/test_application_decisions.py",
        "tests/unit/test_authorization_context_scope.py",
    ),
    "A03": (
        "tests/unit/test_outbox_dispatch.py",
        "tests/unit/test_worker.py",
        "tests/unit/test_workflow_api_routes.py",
        "tests/unit/test_workflow_application_contracts.py",
        "tests/unit/test_workflow_persistence_guards.py",
    ),
    "A04": (
        "tests/unit/test_data_isolation.py",
        "tests/unit/test_authorization_resource_scope.py",
        "tests/unit/test_authorization_context_scope.py",
    ),
    "A05": (
        "tests/unit/test_qwen_adapter.py",
        "tests/unit/test_qwen_supervisor.py",
        "tests/unit/test_worker_qwen_executor.py",
        "tests/unit/test_qwen_benchmark.py",
    ),
    "A06": ("tests/unit/test_gmsc_model_bundle.py", "tests/unit/test_core_explanations.py"),
    "A07": (
        "tests/unit/test_api_resources.py",
        "tests/unit/test_application_resource_gateway.py",
        "tests/unit/test_workflow_api_routes.py",
        "tests/unit/test_workflow_application_contracts.py",
        "tests/unit/test_workflow_persistence_guards.py",
    ),
    "A08": (
        "tests/unit/test_worker.py",
        "tests/unit/test_ops_recovery.py",
        "tests/unit/test_ops_schema.py",
        "tests/unit/test_smoke_recovery_init.py",
    ),
    "A09": ("tests/unit/test_ops_telemetry.py", "tests/unit/test_logging.py"),
    "A10": (
        "tests/unit/test_security_check.py",
        "tests/unit/test_retention.py",
        "tests/unit/test_ops_recovery.py",
    ),
    "R02": (
        "tests/unit/test_canonical_json.py",
        "tests/unit/test_idempotency.py",
        "tests/unit/test_authorization_hashes.py",
        "tests/unit/test_workflow_application_contracts.py",
        "tests/unit/test_workflow_persistence_guards.py",
    ),
    "R03": ("tests/unit/test_application_decisions.py", "tests/unit/test_api_decisions.py"),
    "R04": (
        "tests/unit/test_core_explanations.py",
        "tests/unit/test_core_verification.py",
        "tests/unit/test_disclosure_policy_model.py",
    ),
    "R05": (
        "tests/unit/test_qwen_adapter.py",
        "tests/unit/test_worker_qwen_executor.py",
        "tests/unit/test_qwen_benchmark.py",
    ),
    "R06": (
        "tests/unit/test_gmsc_features.py",
        "tests/unit/test_gmsc_folds.py",
        "tests/unit/test_grouped_split.py",
    ),
    "R07": (
        "tests/ml/test_gmsc_selection.py",
        "tests/ml/test_gmsc_calibration.py",
        "tests/ml/test_gmsc_evaluation.py",
        "tests/ml/test_gmsc_training.py",
    ),
    "R08": ("tests/unit/test_gmsc_model_bundle.py", "tests/unit/test_gmsc_registry.py"),
    "R09": (
        "tests/unit/test_qwen_adapter.py",
        "tests/unit/test_qwen_supervisor.py",
        "tests/unit/test_qwen_benchmark.py",
    ),
    "R10": (
        "tests/unit/test_api_health.py",
        "tests/unit/test_ops_schema.py",
        "tests/unit/test_ops_recovery.py",
    ),
    "R12": (
        "tests/unit/test_api_resources.py",
        "tests/unit/test_application_resource_gateway.py",
        "tests/unit/test_workflow_api_routes.py",
        "tests/unit/test_workflow_application_contracts.py",
        "tests/unit/test_workflow_persistence_guards.py",
    ),
    "R14": ("tests/unit/test_gmsc_archive_audit.py", "tests/unit/test_gmsc_preregistration.py"),
    "V5-01": (
        "tests/unit/test_core_explanations.py",
        "tests/unit/test_outbox_dispatch.py",
        "tests/unit/test_workflow_api_routes.py",
        "tests/unit/test_workflow_application_contracts.py",
        "tests/unit/test_workflow_persistence_guards.py",
    ),
    "V5-02": (
        "tests/unit/test_api_resources.py",
        "tests/unit/test_authorization_resource_scope.py",
        "tests/unit/test_idempotency.py",
        "tests/unit/test_workflow_api_routes.py",
        "tests/unit/test_workflow_application_contracts.py",
        "tests/unit/test_workflow_persistence_guards.py",
    ),
    "V5-03": ("tests/contracts/test_openapi_contract.py", "tests/unit/test_api_decisions.py"),
    "V5-04": ("tests/unit/test_canonical_json.py",),
    "V5-05": ("tests/unit/test_outbox_dispatch.py", "tests/unit/test_worker.py"),
    "V5-06": ("tests/unit/test_core_explanations.py", "tests/unit/test_worker_qwen_executor.py"),
    "V5-07": (
        "tests/unit/test_api_resources.py",
        "tests/unit/test_idempotency.py",
        "tests/unit/test_workflow_api_routes.py",
        "tests/unit/test_workflow_application_contracts.py",
        "tests/unit/test_workflow_persistence_guards.py",
    ),
    "V5-08": (
        "tests/unit/test_gmsc_preregistration.py",
        "tests/unit/test_qwen_adapter.py",
        "tests/unit/test_qwen_benchmark.py",
    ),
    "V5-09": ("tests/unit/test_data_isolation.py", "tests/unit/test_gmsc_folds.py"),
    "V5-10": ("tests/unit/test_ops_recovery.py", "tests/unit/test_smoke_recovery_init.py"),
    "V5-12": ("tests/unit/test_acceptance_report.py", "tests/unit/test_security_check.py"),
    "SCN-04": ("tests/contracts/test_feature_schema.py", "tests/unit/test_gmsc_features.py"),
    "SCN-05": ("tests/unit/test_core_verification.py", "tests/unit/test_core_explanations.py"),
    "SCN-07": ("tests/unit/test_canonical_json.py",),
    "SCN-09": (
        "tests/unit/test_data_isolation.py",
        "tests/unit/test_authorization_resource_scope.py",
    ),
    "SCN-10": ("tests/unit/test_api_health.py", "tests/unit/test_ops_telemetry.py"),
    "SCN-11": ("tests/unit/test_api_resources.py", "tests/unit/test_retention.py"),
    "SCN-13": ("tests/contracts/test_feature_schema.py", "tests/unit/test_gmsc_features.py"),
    "SCN-14": (
        "tests/unit/test_gmsc_folds.py",
        "tests/unit/test_grouped_split.py",
        "tests/unit/test_data_isolation.py",
    ),
    "SCN-16": ("tests/unit/test_gmsc_model_bundle.py", "tests/unit/test_gmsc_registry.py"),
    "SUP-001": ("tests/unit/test_acceptance_report.py",),
    "SUP-002": (
        "tests/contracts/test_openapi_contract.py",
        "tests/contracts/test_feature_schema.py",
    ),
    "SUP-003": ("tests/unit/test_import_boundaries.py", "tests/unit/test_core_boundaries.py"),
    "SUP-006": ("tests/unit/test_acceptance_report.py",),
    "SUP-008": ("tests/unit/test_security_check.py",),
    # Additional diagnostics for end-to-end criteria. These suites exercise
    # existing components, but do not perform the complete normative scenario.
    "R01": (
        "tests/unit/test_workflow_api_routes.py",
        "tests/unit/test_workflow_application_contracts.py",
        "tests/unit/test_workflow_persistence_guards.py",
        "tests/integration/test_delivery_question_review_workflows.py",
    ),
    "R11": (
        "tests/unit/test_ops_recovery.py",
        "tests/unit/test_retention.py",
        "tests/unit/test_smoke_recovery_init.py",
        "tests/integration/test_ops_readiness.py",
    ),
    "R13": (
        "tests/unit/test_ops_telemetry.py",
        "tests/unit/test_outbox_dispatch.py",
        "tests/unit/test_api_health.py",
        "tests/unit/test_load_test.py",
    ),
    "R15": (
        "tests/unit/test_acceptance_report.py",
        "tests/contracts/test_openapi_contract.py",
        "tests/unit/test_import_boundaries.py",
    ),
    "R16": (
        "tests/unit/test_acceptance_report.py",
        "tests/unit/test_ops_recovery.py",
        "tests/unit/test_gmsc_preregistration.py",
    ),
    "V5-11": (
        "tests/unit/test_ops_telemetry.py",
        "tests/unit/test_outbox_dispatch.py",
        "tests/unit/test_qwen_adapter.py",
        "tests/unit/test_load_test.py",
    ),
    "E2E-01": (
        "tests/unit/test_idempotency.py",
        "tests/unit/test_authorization_context_scope.py",
        "tests/integration/test_api_context_scope.py",
    ),
    "E2E-02": (
        "tests/unit/test_api_decisions.py",
        "tests/unit/test_application_decisions.py",
        "tests/unit/test_idempotency.py",
        "tests/integration/test_api_decision_flow.py",
    ),
    "E2E-03": (
        "tests/unit/test_worker.py",
        "tests/unit/test_outbox_dispatch.py",
        "tests/integration/test_job_final_attempt_recovery.py",
    ),
    "E2E-04": (
        "tests/unit/test_application_decisions.py",
        "tests/unit/test_worker.py",
        "tests/integration/test_api_decision_flow.py",
    ),
    "E2E-05": (
        "tests/unit/test_core_explanations.py",
        "tests/unit/test_disclosure_policy_model.py",
        "tests/integration/test_api_context_scope.py",
    ),
    "E2E-06": (
        "tests/unit/test_core_explanations.py",
        "tests/unit/test_core_verification.py",
        "tests/unit/test_disclosure_policy_model.py",
        "tests/integration/test_api_context_scope.py",
    ),
    "E2E-07": (
        "tests/unit/test_workflow_api_routes.py",
        "tests/unit/test_idempotency.py",
        "tests/integration/test_delivery_question_review_workflows.py",
    ),
    "E2E-08": (
        "tests/unit/test_outbox_dispatch.py",
        "tests/unit/test_worker.py",
        "tests/integration/test_outbox_dispatch.py",
        "tests/integration/test_outbox_producer.py",
    ),
    "E2E-09": (
        "tests/unit/test_core_explanations.py",
        "tests/unit/test_authorization_resource_scope.py",
        "tests/unit/test_disclosure_policy_model.py",
        "tests/integration/test_api_context_scope.py",
    ),
    "E2E-10": (
        "tests/unit/test_ops_recovery.py",
        "tests/unit/test_smoke_recovery_init.py",
        "tests/integration/test_ops_readiness.py",
    ),
    "E2E-11": ("tests/unit/test_acceptance_report.py",),
    "SCN-01": (
        "tests/unit/test_gmsc_features.py",
        "tests/unit/test_gmsc_folds.py",
        "tests/ml/test_gmsc_training.py",
        "tests/unit/test_api_decisions.py",
    ),
    "SCN-02": (
        "tests/unit/test_core_explanations.py",
        "tests/unit/test_core_verification.py",
        "tests/unit/test_api_decisions.py",
    ),
    "SCN-03": (
        "tests/unit/test_core_explanations.py",
        "tests/unit/test_core_verification.py",
        "tests/unit/test_disclosure_policy_model.py",
    ),
    "SCN-06": (
        "tests/unit/test_core_explanations.py",
        "tests/unit/test_authorization_resource_scope.py",
        "tests/unit/test_disclosure_policy_model.py",
        "tests/integration/test_api_context_scope.py",
    ),
    "SCN-08": (
        "tests/unit/test_idempotency.py",
        "tests/unit/test_application_decisions.py",
        "tests/integration/test_api_decision_flow.py",
    ),
    "SCN-12": (
        "tests/unit/test_core_simulation.py",
        "tests/unit/test_api_resources.py",
        "tests/integration/test_api_decision_flow.py",
        "tests/integration/test_delivery_question_review_workflows.py",
    ),
    "SCN-15": (
        "tests/unit/test_core_simulation.py",
        "tests/unit/test_core_explanations.py",
        "tests/ml/test_gmsc_explainability.py",
    ),
    "SUP-004": (
        "tests/unit/test_postgres_runner.py",
        "tests/unit/test_ops_schema.py",
        "tests/integration/test_postgres.py",
        "tests/integration/test_delivery_question_review_workflows.py",
    ),
    "SUP-005": (
        "tests/unit/test_gmsc_model_bundle.py",
        "tests/unit/test_gmsc_registry.py",
        "tests/ml/test_gmsc_evaluation.py",
    ),
    "SUP-007": (
        "tests/unit/test_api_health.py",
        "tests/unit/test_worker.py",
        "tests/integration/test_api_decision_flow.py",
        "tests/integration/test_outbox_dispatch.py",
    ),
    "SUP-009": (
        "tests/unit/test_qwen_adapter.py",
        "tests/unit/test_qwen_supervisor.py",
        "tests/unit/test_worker_qwen_executor.py",
        "tests/unit/test_qwen_benchmark.py",
    ),
    "SUP-010": ("tests/unit/test_load_test.py",),
    "SUP-011": ("tests/unit/test_acceptance_report.py",),
    "SUP-012": ("tests/unit/test_handoff_check.py",),
}


class AcceptanceError(ValueError):
    """The registry or its evidence report is incomplete or inconsistent."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _git_value(root: Path, *args: str) -> str:
    try:
        return subprocess.check_output(
            ["git", *args], cwd=root, text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def focused_suite_coverage(root: Path) -> dict[str, Any]:
    mapped_ids = set(FOCUSED_SUITES).intersection(EXPECTED_IDS)
    unmapped_ids = sorted(EXPECTED_IDS - mapped_ids)
    missing_suite_files = {
        criterion_id: sorted(relative for relative in suite if not (root / relative).is_file())
        for criterion_id, suite in FOCUSED_SUITES.items()
        if criterion_id in EXPECTED_IDS
        and any(not (root / relative).is_file() for relative in suite)
    }
    return {
        "expected_count": len(EXPECTED_IDS),
        "mapped_count": len(mapped_ids),
        "unmapped_ids": unmapped_ids,
        "missing_suite_files": missing_suite_files,
        "diagnostic_only": True,
    }


def collect_focused_runs(
    root: Path,
    tested_sha: str,
    *,
    exclude_artifact: Path | None = None,
) -> list[dict[str, Any]]:
    """Inventory focused diagnostic runs without promoting them to full acceptance."""

    directory = root / "artifacts/acceptance"
    if not directory.is_dir():
        return []
    collected: list[dict[str, Any]] = []
    excluded = exclude_artifact.resolve() if exclude_artifact is not None else None
    for artifact in sorted(directory.glob("*.json")):
        if excluded is not None and artifact.resolve() == excluded:
            continue
        try:
            run_report = json.loads(artifact.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(run_report, dict) or run_report.get("schema") != REPORT_SCHEMA:
            continue
        if run_report.get("tested_sha") != tested_sha:
            continue
        records = run_report.get("results")
        if not isinstance(records, list):
            continue
        selected = [
            item
            for item in records
            if isinstance(item, dict)
            and item.get("profile") is not None
            and isinstance(item.get("command"), str)
            and item["command"].startswith(f"{sys.executable} -m pytest")
        ]
        if len(selected) != 1:
            continue
        record = selected[0]
        if record.get("id") not in EXPECTED_IDS or record.get("status") not in {
            "PARTIAL",
            "FAIL",
            "NOT_TESTED",
        }:
            raise AcceptanceError(f"{artifact.name}: focused run status or ID is invalid")
        evidence = _resolve_evidence(root, record.get("evidence"), str(record["id"]))
        if not evidence:
            raise AcceptanceError(f"{artifact.name}: focused run must retain its diagnostic log")
        collected.append(
            {
                "id": record["id"],
                "status": record["status"],
                "profile": record["profile"],
                "tested_sha": tested_sha,
                "command": record["command"],
                "artifact_path": artifact.relative_to(root).as_posix(),
                "artifact_sha256": sha256_file(artifact),
                "evidence": evidence,
            }
        )
    return collected


def parse_registry(path: Path) -> dict[str, dict[str, Any]]:
    content = path.read_text(encoding="utf-8")
    if REGISTRY_VERSION not in content:
        raise AcceptanceError("registry version does not match the frozen acceptance baseline")
    if BASELINE_MANIFEST_SHA256 not in content:
        raise AcceptanceError("frozen 65-ID baseline manifest hash is missing")

    criteria: dict[str, dict[str, Any]] = {}
    for line in content.splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if not cells or not re.fullmatch(
            r"(?:A\d{2}|R\d{2}|V5-\d{2}|E2E-\d{2}|SCN-\d{2}|SUP-\d{3})", cells[0]
        ):
            continue
        criterion_id = cells[0]
        if criterion_id in criteria:
            raise AcceptanceError(f"duplicate criterion ID in registry: {criterion_id}")
        is_supplementary = criterion_id.startswith("SUP-")
        expected_columns = 9 if is_supplementary else 10
        if len(cells) != expected_columns:
            raise AcceptanceError(f"{criterion_id}: expected {expected_columns} registry columns")
        profile_index = 3
        mandatory_index = 4
        owner_index = 5
        command_index = 6 if is_supplementary else 7
        baseline_index = 8 if is_supplementary else 9
        profiles = [value.strip() for value in cells[profile_index].split(",")]
        if not profiles or any(profile not in ALLOWED_PROFILES for profile in profiles):
            raise AcceptanceError(f"{criterion_id}: invalid or empty profile list")
        if cells[mandatory_index] != "Да":
            raise AcceptanceError(f"{criterion_id}: mandatory criteria cannot be downgraded")
        if not cells[2] or not cells[owner_index] or not cells[command_index]:
            raise AcceptanceError(f"{criterion_id}: stage, owner and test command are required")
        if cells[baseline_index] != "NOT_TESTED":
            raise AcceptanceError(f"{criterion_id}: registry baseline must remain NOT_TESTED")
        criteria[criterion_id] = {
            "stage": cells[2],
            "profiles": profiles,
            "owner": cells[owner_index],
            "command": cells[command_index].strip("`").strip(),
            "mandatory": True,
        }

    missing = EXPECTED_IDS - criteria.keys()
    extra = criteria.keys() - EXPECTED_IDS
    if missing or extra:
        raise AcceptanceError(
            f"registry ID set mismatch; missing={sorted(missing)}, extra={sorted(extra)}"
        )
    return criteria


def _resolve_evidence(root: Path, evidence: Any, criterion_id: str) -> list[dict[str, str]]:
    if not isinstance(evidence, list):
        raise AcceptanceError(f"{criterion_id}: evidence must be a list")
    checked: list[dict[str, str]] = []
    for item in evidence:
        if not isinstance(item, dict) or set(item) != {"path", "sha256"}:
            raise AcceptanceError(f"{criterion_id}: each evidence entry needs path and sha256")
        relative = Path(str(item["path"]))
        if relative.is_absolute() or ".." in relative.parts:
            raise AcceptanceError(f"{criterion_id}: evidence path must stay inside the repository")
        target = (root / relative).resolve()
        if not target.is_file() or root.resolve() not in target.parents:
            raise AcceptanceError(
                f"{criterion_id}: evidence file is missing or outside the repository"
            )
        actual_hash = sha256_file(target)
        if not re.fullmatch(r"[0-9a-f]{64}", str(item["sha256"])) or actual_hash != item["sha256"]:
            raise AcceptanceError(f"{criterion_id}: evidence SHA-256 mismatch for {relative}")
        checked.append({"path": relative.as_posix(), "sha256": actual_hash})
    return checked


def _validate_full_acceptance_manifest(
    root: Path,
    evidence: list[dict[str, str]],
    *,
    criterion_id: str,
    profile: str,
    tested_sha: str,
    command: str,
    registry_sha256: str,
) -> str:
    for item in evidence:
        path = root / item["path"]
        if path.suffix.lower() != ".json":
            continue
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(manifest, dict):
            continue
        checks = manifest.get("checks")
        if (
            manifest.get("schema") == "creditshield-criterion-evidence-v1"
            and manifest.get("criterion_id") == criterion_id
            and manifest.get("profile") == profile
            and manifest.get("tested_sha") == tested_sha
            and manifest.get("registry_sha256") == registry_sha256
            and manifest.get("command") == command
            and manifest.get("result") == "PASS"
            and manifest.get("coverage") == "FULL_CRITERION"
            and isinstance(checks, list)
            and bool(checks)
            and all(isinstance(check, str) and check.strip() for check in checks)
            and isinstance(manifest.get("verified_by"), str)
            and manifest["verified_by"].strip()
        ):
            return item["path"]
    raise AcceptanceError(
        f"{criterion_id}: PASS requires a criterion-specific FULL_CRITERION evidence manifest"
    )


def validate_result_records(
    root: Path,
    criteria: dict[str, dict[str, Any]],
    records: Any,
    tested_sha: str,
    dirty: bool,
) -> list[dict[str, Any]]:
    if not isinstance(records, list):
        raise AcceptanceError("results must be a list")
    indexed: dict[str, dict[str, Any]] = {}
    pass_manifest_paths: set[str] = set()
    for record in records:
        if not isinstance(record, dict):
            raise AcceptanceError("each result must be an object")
        required = {"id", "status", "profile", "tested_sha", "command", "evidence"}
        allowed = required | {"blocker", "residual_risk", "expected_profiles"}
        if not required.issubset(record) or set(record) - allowed:
            raise AcceptanceError("result record has missing or unknown fields")
        criterion_id = str(record["id"])
        if criterion_id not in criteria:
            raise AcceptanceError(f"unknown acceptance ID: {criterion_id}")
        if criterion_id in indexed:
            raise AcceptanceError(f"duplicate result ID: {criterion_id}")
        status = record["status"]
        if status not in STATUSES:
            raise AcceptanceError(f"{criterion_id}: invalid result status")
        if record["tested_sha"] != tested_sha:
            raise AcceptanceError(f"{criterion_id}: tested SHA differs from report SHA")
        profile = record["profile"]
        declared_profiles = criteria[criterion_id]["profiles"]
        if "expected_profiles" in record and record["expected_profiles"] != declared_profiles:
            raise AcceptanceError(
                f"{criterion_id}: expected profile list differs from the registry"
            )
        if status == "NOT_TESTED" and profile is not None and profile not in declared_profiles:
            raise AcceptanceError(f"{criterion_id}: attempted NOT_TESTED profile is not allowed")
        if status != "NOT_TESTED" and profile not in declared_profiles:
            raise AcceptanceError(f"{criterion_id}: result profile is not allowed by the registry")
        if not isinstance(record["command"], str) or not record["command"].strip():
            raise AcceptanceError(f"{criterion_id}: exact executed command is required")
        evidence = _resolve_evidence(root, record["evidence"], criterion_id)
        if status == "PASS" and (dirty or not evidence):
            raise AcceptanceError(f"{criterion_id}: PASS requires a clean tree and hashed evidence")
        if status == "PASS":
            if record["command"] != criteria[criterion_id]["command"]:
                raise AcceptanceError(
                    f"{criterion_id}: PASS command must match the frozen registry command"
                )
            manifest_path = _validate_full_acceptance_manifest(
                root,
                evidence,
                criterion_id=criterion_id,
                profile=profile,
                tested_sha=tested_sha,
                command=record["command"],
                registry_sha256=sha256_file(root / "docs/production-readiness.md"),
            )
            if manifest_path in pass_manifest_paths:
                raise AcceptanceError(
                    f"{criterion_id}: full acceptance evidence cannot be reused across IDs"
                )
            pass_manifest_paths.add(manifest_path)
        blocker = record.get("blocker")
        if status == "BLOCKED" and (
            not isinstance(blocker, dict)
            or not all(
                isinstance(blocker.get(key), str) and blocker[key].strip()
                for key in ("owner", "resource", "unblock_condition")
            )
        ):
            raise AcceptanceError(
                f"{criterion_id}: BLOCKED requires owner, resource and unblock_condition"
            )
        indexed[criterion_id] = {
            "id": criterion_id,
            "status": status,
            "profile": profile,
            "tested_sha": tested_sha,
            "command": record["command"],
            "evidence": evidence,
            "blocker": blocker,
            "residual_risk": record.get("residual_risk"),
        }

    missing = EXPECTED_IDS - indexed.keys()
    if missing:
        raise AcceptanceError(f"results are incomplete; missing={sorted(missing)}")
    if len(indexed) != len(EXPECTED_IDS):
        raise AcceptanceError("results do not contain exactly one entry per frozen acceptance ID")
    return [indexed[criterion_id] for criterion_id in sorted(EXPECTED_IDS)]


def _gate_passes(root: Path, gates: dict[str, Any], gate: str) -> bool:
    record = gates.get(gate)
    if not isinstance(record, dict) or record.get("status") != "PASS":
        return False
    try:
        return bool(_resolve_evidence(root, record.get("evidence"), gate))
    except AcceptanceError:
        return False


def calculate_readiness(
    root: Path,
    results: list[dict[str, Any]],
    gates: dict[str, Any],
    dirty: bool,
) -> dict[str, dict[str, Any]]:
    by_id = {record["id"]: record for record in results}

    def evaluate(required_ids: set[str], required_gates: set[str]) -> dict[str, Any]:
        failed_ids = sorted(
            criterion_id
            for criterion_id in required_ids
            if by_id.get(criterion_id, {}).get("status") != "PASS"
        )
        missing_gates = sorted(
            gate for gate in required_gates if not _gate_passes(root, gates, gate)
        )
        reasons: list[str] = []
        if dirty:
            reasons.append("working tree is dirty; evidence is not bound to a clean commit")
        if failed_ids:
            reasons.append(f"required acceptance IDs are not PASS: {', '.join(failed_ids)}")
        if missing_gates:
            reasons.append(f"required evidence gates are not PASS: {', '.join(missing_gates)}")
        return {"status": "READY" if not reasons else "NOT_READY", "reasons": reasons}

    engineering = evaluate(ENGINEERING_REQUIRED, ENGINEERING_GATES)
    pilot = evaluate(PILOT_REQUIRED, PILOT_GATES)
    # Commercial metering is optional for pilot. When it is enabled, a separate
    # approved metering policy is mandatory; disabled means no charge is inferred.
    if gates.get("commercial_metering_enabled") is True and not _gate_passes(
        root, gates, "metering_policy_approved"
    ):
        pilot["status"] = "NOT_READY"
        pilot["reasons"].append("commercial metering is enabled without an approved policy")
    production = evaluate(PRODUCTION_REQUIRED, PRODUCTION_GATES)
    if engineering["status"] != "READY":
        production["status"] = "NOT_READY"
        production["reasons"].append("ENGINEERING_READY conditions are not satisfied")
    if pilot["status"] != "READY":
        production["status"] = "NOT_READY"
        production["reasons"].append("PILOT_READY conditions are not satisfied")
    return {
        "ENGINEERING_READY": engineering,
        "PILOT_READY": pilot,
        "PRODUCTION_READY": production,
    }


def validate_gates(root: Path, gates: Any, dirty: bool) -> dict[str, Any]:
    if not isinstance(gates, dict):
        raise AcceptanceError("gates must be an object")
    unknown = gates.keys() - ALLOWED_GATES
    if unknown:
        raise AcceptanceError(f"unknown evidence gates: {sorted(unknown)}")
    for gate, record in gates.items():
        if gate == "commercial_metering_enabled":
            if not isinstance(record, bool):
                raise AcceptanceError("commercial_metering_enabled must be a boolean")
            continue
        if not isinstance(record, dict) or set(record) - {"status", "evidence", "blocker"}:
            raise AcceptanceError(f"{gate}: evidence gate has invalid fields")
        status = record.get("status")
        if status not in STATUSES:
            raise AcceptanceError(f"{gate}: invalid evidence gate status")
        evidence = _resolve_evidence(root, record.get("evidence", []), gate)
        if status == "PASS" and (dirty or not evidence):
            raise AcceptanceError(f"{gate}: PASS requires a clean tree and hashed evidence")
        if status == "NOT_TESTED" and evidence:
            raise AcceptanceError(f"{gate}: NOT_TESTED cannot carry evidence")
        blocker = record.get("blocker")
        if status == "BLOCKED" and (
            not isinstance(blocker, dict)
            or not all(
                isinstance(blocker.get(key), str) and blocker[key].strip()
                for key in ("owner", "resource", "unblock_condition")
            )
        ):
            raise AcceptanceError(f"{gate}: BLOCKED requires owner, resource and unblock_condition")
    return gates


def build_report(
    root: Path,
    results_path: Path | None = None,
    *,
    exclude_focused_artifact: Path | None = None,
) -> dict[str, Any]:
    registry_path = root / "docs/production-readiness.md"
    criteria = parse_registry(registry_path)
    tested_sha = _git_value(root, "rev-parse", "HEAD") or os.environ.get("GITHUB_SHA", "")
    if not re.fullmatch(r"[0-9a-f]{40}", tested_sha):
        raise AcceptanceError("cannot determine the exact 40-character tested Git SHA")
    dirty = bool(_git_value(root, "status", "--porcelain"))
    if results_path is None:
        records = [
            {
                "id": criterion_id,
                "status": "NOT_TESTED",
                "profile": None,
                "expected_profiles": criteria[criterion_id]["profiles"],
                "tested_sha": tested_sha,
                "command": criteria[criterion_id]["command"],
                "evidence": [],
                "blocker": None,
                "residual_risk": "No per-ID acceptance execution evidence was supplied.",
            }
            for criterion_id in sorted(EXPECTED_IDS)
        ]
        gates: dict[str, Any] = {}
    else:
        payload = json.loads(results_path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or set(payload) - {"results", "gates"}:
            raise AcceptanceError("results input must contain only results and gates")
        records = validate_result_records(root, criteria, payload.get("results"), tested_sha, dirty)
        gates = validate_gates(root, payload.get("gates", {}), dirty)

    return {
        "schema": REPORT_SCHEMA,
        "generated_at": datetime.now(UTC).isoformat(),
        "tested_sha": tested_sha,
        "working_tree_dirty": dirty,
        "registry_version": REGISTRY_VERSION,
        "registry_sha256": sha256_file(registry_path),
        "baseline_manifest_sha256": BASELINE_MANIFEST_SHA256,
        "expected_ids": sorted(EXPECTED_IDS),
        "focused_suite_coverage": focused_suite_coverage(root),
        "focused_runs": collect_focused_runs(
            root, tested_sha, exclude_artifact=exclude_focused_artifact
        ),
        "results": records,
        "gates": gates,
        "readiness": calculate_readiness(root, records, gates, dirty),
    }


def run_focused_acceptance(
    root: Path,
    criterion_id: str,
    profile: str,
    output: Path,
) -> dict[str, Any]:
    """Run available focused regression tests and record only partial evidence."""

    criteria = parse_registry(root / "docs/production-readiness.md")
    if criterion_id not in criteria:
        raise AcceptanceError(f"unknown acceptance ID: {criterion_id}")
    if profile not in criteria[criterion_id]["profiles"]:
        raise AcceptanceError(f"{criterion_id}: profile {profile} is not allowed")
    suite = FOCUSED_SUITES.get(criterion_id)
    report = build_report(root, exclude_focused_artifact=output)
    result = next(item for item in report["results"] if item["id"] == criterion_id)
    result["profile"] = profile
    result["residual_risk"] = (
        "Focused regression tests cover only a subset of the normative criterion; "
        "this run cannot produce PASS."
    )

    if suite is None:
        result["status"] = "NOT_TESTED"
        result["residual_risk"] = (
            "No focused automated suite is mapped. The full normative acceptance "
            "scenario remains unimplemented or externally dependent."
        )
        result["profile"] = None
        report["readiness"] = calculate_readiness(
            root, report["results"], {}, report["working_tree_dirty"]
        )
        _write_report(root, output, report)
        print(f"{criterion_id}: NOT_TESTED (no focused suite is mapped)")
        return report

    missing = [relative for relative in suite if not (root / relative).is_file()]
    if missing:
        raise AcceptanceError(f"{criterion_id}: focused suite files are missing: {missing}")

    log_path = root / "artifacts" / "acceptance" / f"{criterion_id}-{profile}.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    command = [sys.executable, "-m", "pytest", "-q", *suite]
    try:
        completed = subprocess.run(
            command,
            cwd=root,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=False,
            timeout=300,
        )
        output_text = (
            f"command={' '.join(command)}\n"
            f"criterion={criterion_id}\nprofile={profile}\n"
            f"return_code={completed.returncode}\n\n{completed.stdout}"
        )
        timed_out = False
        return_code = completed.returncode
    except subprocess.TimeoutExpired as exc:
        stdout = (
            exc.stdout.decode("utf-8", errors="replace")
            if isinstance(exc.stdout, bytes)
            else (exc.stdout or "")
        )
        output_text = (
            f"command={' '.join(command)}\ncriterion={criterion_id}\nprofile={profile}\n"
            "timeout_seconds=300\n\n" + stdout
        )
        timed_out = True
        return_code = 124
    log_path.write_text(output_text, encoding="utf-8")

    passed_match = re.search(r"\b(\d+) passed\b", output_text)
    skipped_match = re.search(r"\b(\d+) skipped\b", output_text)
    passed_count = int(passed_match.group(1)) if passed_match else 0
    skipped_count = int(skipped_match.group(1)) if skipped_match else 0
    if return_code:
        result["status"] = "FAIL"
    elif passed_count == 0:
        result["status"] = "NOT_TESTED"
        result["residual_risk"] += (
            " Pytest did not execute a passing test (tests may be skipped because "
            "the required PostgreSQL/service profile is unavailable)."
        )
    else:
        result["status"] = "PARTIAL"
        if skipped_count:
            result["residual_risk"] += (
                f" {skipped_count} focused test(s) were skipped; inspect the hashed log."
            )
    result["command"] = " ".join(command)
    result["evidence"] = [
        {
            "path": log_path.relative_to(root).as_posix(),
            "sha256": sha256_file(log_path),
        }
    ]
    if timed_out:
        result["residual_risk"] += " The focused test process exceeded its 300-second timeout."
    elif return_code:
        result["residual_risk"] += " The focused regression suite failed; inspect the hashed log."
    report["readiness"] = calculate_readiness(
        root, report["results"], {}, report["working_tree_dirty"]
    )
    _write_report(root, output, report)
    print(
        f"{criterion_id}: {result['status']} ({'timeout' if timed_out else f'exit={return_code}'}) "
        f"evidence={log_path.relative_to(root)}"
    )
    return report


def run_full_acceptance(
    root: Path,
    criterion_id: str,
    profile: str,
    output: Path,
) -> dict[str, Any]:
    """Run a normative per-ID suite when one exists; otherwise keep it NOT_TESTED.

    Full suites live under tests/acceptance/test_<ID>.py. A successful pytest
    process is still insufficient by itself: the suite must emit the unique
    FULL_CRITERION evidence manifest consumed by validate_result_records().
    """

    criteria = parse_registry(root / "docs/production-readiness.md")
    if criterion_id not in criteria:
        raise AcceptanceError(f"unknown acceptance ID: {criterion_id}")
    criterion = criteria[criterion_id]
    if profile not in criterion["profiles"]:
        raise AcceptanceError(f"{criterion_id}: profile {profile} is not allowed")
    suite_path = root / "tests" / "acceptance" / f"test_{criterion_id}.py"
    report = build_report(root, exclude_focused_artifact=output)
    result = next(item for item in report["results"] if item["id"] == criterion_id)
    result["profile"] = profile
    result["command"] = criterion["command"]
    result["residual_risk"] = (
        "The normative per-ID acceptance suite and its FULL_CRITERION evidence "
        "manifest have not both been completed."
    )
    if not suite_path.is_file():
        result["status"] = "NOT_TESTED"
        report["readiness"] = calculate_readiness(
            root, report["results"], {}, report["working_tree_dirty"]
        )
        _write_report(root, output, report)
        print(
            f"{criterion_id}: NOT_TESTED (missing normative suite {suite_path.relative_to(root)})"
        )
        return report

    log_path = root / "artifacts" / "acceptance" / f"{criterion_id}-{profile}-full.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    command = [sys.executable, "-m", "pytest", "-q", str(suite_path.relative_to(root))]
    try:
        completed = subprocess.run(
            command,
            cwd=root,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=False,
            timeout=900,
        )
        output_text = (
            f"command={' '.join(command)}\ncriterion={criterion_id}\nprofile={profile}\n"
            f"return_code={completed.returncode}\n\n{completed.stdout}"
        )
        return_code = completed.returncode
        timed_out = False
    except subprocess.TimeoutExpired as exc:
        stdout = (
            exc.stdout.decode("utf-8", errors="replace")
            if isinstance(exc.stdout, bytes)
            else (exc.stdout or "")
        )
        output_text = (
            f"command={' '.join(command)}\ncriterion={criterion_id}\nprofile={profile}\n"
            "timeout_seconds=900\n\n" + stdout
        )
        return_code = 124
        timed_out = True
    log_path.write_text(output_text, encoding="utf-8")
    result["evidence"] = [
        {"path": log_path.relative_to(root).as_posix(), "sha256": sha256_file(log_path)}
    ]
    passed_match = re.search(r"\b(\d+) passed\b", output_text)
    passed_count = int(passed_match.group(1)) if passed_match else 0
    if return_code:
        result["status"] = "FAIL"
        result["residual_risk"] += " The normative pytest suite failed; inspect the hashed log."
    elif passed_count == 0:
        result["status"] = "NOT_TESTED"
        result["residual_risk"] += (
            " Pytest executed no passing tests (possibly skipped prerequisites)."
        )
    else:
        manifest_path = (
            root / "artifacts" / "evidence" / "full-criterion" / f"{criterion_id}-{profile}.json"
        )
        if manifest_path.is_file():
            manifest_evidence = [
                {
                    "path": manifest_path.relative_to(root).as_posix(),
                    "sha256": sha256_file(manifest_path),
                }
            ]
            result["evidence"] = manifest_evidence
            result["status"] = "PASS"
            result["residual_risk"] = None
        else:
            result["status"] = "PARTIAL"
            result["residual_risk"] += (
                " The suite passed but did not emit its criterion-specific "
                "FULL_CRITERION evidence manifest."
            )
    if timed_out:
        result["residual_risk"] += " The normative suite exceeded its 900-second timeout."
    report["readiness"] = calculate_readiness(
        root, report["results"], {}, report["working_tree_dirty"]
    )
    _write_report(root, output, report)
    print(
        f"{criterion_id}: {result['status']} "
        f"({'timeout' if timed_out else f'exit={return_code}'}) "
        f"evidence={log_path.relative_to(root)}"
    )
    return report


def _write_report(root: Path, output: Path, report: dict[str, Any]) -> None:
    resolved_output = output if output.is_absolute() else root / output
    resolved_output = resolved_output.resolve()
    if root.resolve() not in resolved_output.parents:
        raise AcceptanceError("acceptance report output must stay inside the repository")
    resolved_output.parent.mkdir(parents=True, exist_ok=True)
    temporary = resolved_output.with_suffix(resolved_output.suffix + ".tmp")
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, resolved_output)
    validate_report(root, report)


def validate_report(root: Path, report: dict[str, Any]) -> None:
    if report.get("schema") != REPORT_SCHEMA:
        raise AcceptanceError("unsupported acceptance report schema")
    expected_report_fields = {
        "schema",
        "generated_at",
        "tested_sha",
        "working_tree_dirty",
        "registry_version",
        "registry_sha256",
        "baseline_manifest_sha256",
        "expected_ids",
        "focused_suite_coverage",
        "focused_runs",
        "results",
        "gates",
        "readiness",
    }
    if set(report) != expected_report_fields:
        raise AcceptanceError("acceptance report has missing or unknown top-level fields")
    generated_at = report.get("generated_at")
    if not isinstance(generated_at, str):
        raise AcceptanceError("report generated_at must be a timezone-aware ISO-8601 timestamp")
    try:
        parsed_generated_at = datetime.fromisoformat(generated_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise AcceptanceError(
            "report generated_at must be a timezone-aware ISO-8601 timestamp"
        ) from exc
    if parsed_generated_at.tzinfo is None or parsed_generated_at.utcoffset() is None:
        raise AcceptanceError("report generated_at must be a timezone-aware ISO-8601 timestamp")
    criteria = parse_registry(root / "docs/production-readiness.md")
    if report.get("registry_sha256") != sha256_file(root / "docs/production-readiness.md"):
        raise AcceptanceError("report registry SHA-256 does not match the current registry")
    if report.get("baseline_manifest_sha256") != BASELINE_MANIFEST_SHA256:
        raise AcceptanceError("report baseline manifest hash does not match the frozen baseline")
    if report.get("expected_ids") != sorted(EXPECTED_IDS):
        raise AcceptanceError("report expected ID set differs from the frozen baseline")
    if report.get("focused_suite_coverage") != focused_suite_coverage(root):
        raise AcceptanceError("report focused suite coverage differs from the current test mapping")
    tested_sha = report.get("tested_sha")
    if not isinstance(tested_sha, str) or not re.fullmatch(r"[0-9a-f]{40}", tested_sha):
        raise AcceptanceError("report must be bound to an exact Git SHA")
    focused_runs = report.get("focused_runs")
    if not isinstance(focused_runs, list):
        raise AcceptanceError("report focused_runs must be a list")
    seen_runs: set[str] = set()
    for run in focused_runs:
        if not isinstance(run, dict) or set(run) != {
            "id",
            "status",
            "profile",
            "tested_sha",
            "command",
            "artifact_path",
            "artifact_sha256",
            "evidence",
        }:
            raise AcceptanceError("focused run inventory contains an invalid entry")
        if (
            run["id"] not in EXPECTED_IDS
            or run["status"] not in {"PARTIAL", "FAIL", "NOT_TESTED"}
            or run["tested_sha"] != tested_sha
            or run["status"] == "PASS"
        ):
            raise AcceptanceError("focused run inventory contains invalid or promoted evidence")
        artifact_path = _resolve_evidence(
            root,
            [{"path": run["artifact_path"], "sha256": run["artifact_sha256"]}],
            str(run["id"]),
        )
        evidence = _resolve_evidence(root, run["evidence"], str(run["id"]))
        if not evidence or artifact_path[0]["path"] in seen_runs:
            raise AcceptanceError("focused run inventory contains missing or duplicate evidence")
        seen_runs.add(artifact_path[0]["path"])
    if report.get("registry_version") != REGISTRY_VERSION:
        raise AcceptanceError("report registry version mismatch")
    actual_head = _git_value(root, "rev-parse", "HEAD")
    if actual_head and tested_sha != actual_head:
        raise AcceptanceError("report tested SHA differs from the current Git HEAD")
    if not isinstance(report.get("working_tree_dirty"), bool):
        raise AcceptanceError("report working_tree_dirty must be a boolean")
    actual_dirty = bool(_git_value(root, "status", "--porcelain"))
    if _git_value(root, "rev-parse", "HEAD") and report["working_tree_dirty"] != actual_dirty:
        raise AcceptanceError("report working-tree state differs from the current checkout")
    normalized_results = validate_result_records(
        root,
        criteria,
        report.get("results"),
        tested_sha,
        bool(report.get("working_tree_dirty")),
    )
    gates = validate_gates(root, report.get("gates", {}), bool(report.get("working_tree_dirty")))
    expected_readiness = calculate_readiness(
        root, normalized_results, gates, bool(report.get("working_tree_dirty"))
    )
    if report.get("readiness") != expected_readiness:
        raise AcceptanceError("report readiness does not match its results and evidence gates")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("artifacts/acceptance-report.json"))
    parser.add_argument("--results", type=Path, help="JSON with per-ID results and evidence gates")
    parser.add_argument(
        "--validate", type=Path, help="Validate an existing report without rewriting it"
    )
    parser.add_argument("--run-id", help="Run a focused suite for one acceptance ID")
    parser.add_argument("--profile", help="Declared acceptance profile for --run-id")
    parser.add_argument(
        "--focused",
        action="store_true",
        help="Run diagnostic regression tests only; successful runs remain PARTIAL",
    )
    args = parser.parse_args(argv)
    try:
        if args.validate:
            report_path = args.validate if args.validate.is_absolute() else ROOT / args.validate
            report = json.loads(report_path.read_text(encoding="utf-8"))
            validate_report(ROOT, report)
            print(f"Acceptance report valid: {report_path}; SHA={report['tested_sha']}")
            return 0
        if args.run_id:
            if not args.profile:
                raise AcceptanceError("--profile is required with --run-id")
            if args.focused:
                report = run_focused_acceptance(ROOT, args.run_id, args.profile, args.output)
                selected = next(row for row in report["results"] if row["id"] == args.run_id)
                return 1 if selected["status"] == "FAIL" else 0
            report = run_full_acceptance(ROOT, args.run_id, args.profile, args.output)
            selected = next(row for row in report["results"] if row["id"] == args.run_id)
            return 0 if selected["status"] == "PASS" else 2
        if args.profile:
            raise AcceptanceError("--profile is only valid with --run-id")
        if args.focused:
            raise AcceptanceError("--focused requires --run-id and --profile")
        results_path = (
            args.results
            if args.results is None or args.results.is_absolute()
            else ROOT / args.results
        )
        report = build_report(ROOT, results_path)
        output = args.output if args.output.is_absolute() else ROOT / args.output
        _write_report(ROOT, output, report)
        counts = {
            status: sum(record["status"] == status for record in report["results"])
            for status in sorted(STATUSES)
        }
        print(
            f"Acceptance report written: {output}; tested_sha={report['tested_sha']}; "
            f"IDs={len(report['expected_ids'])}; counts={counts}"
        )
        for level, outcome in report["readiness"].items():
            print(f"{level}: {outcome['status']}")
        return 0
    except (AcceptanceError, OSError, json.JSONDecodeError) as exc:
        print(f"acceptance report error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
