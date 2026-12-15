"""Inventory GMSC packs and model artifacts using filesystem metadata only.

This command deliberately never opens, hashes, parses, or follows candidate
artifact files. Presence and permission bits are observations, not evidence of
authorization, provenance, or physical trust-zone isolation.
"""

from __future__ import annotations

import argparse
import json
import os
import stat
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ROOT = REPOSITORY_ROOT / "artifacts" / "private-data"
PREREGISTRATION_PATH = REPOSITORY_ROOT / "configs" / "ml" / "gmsc_preregistration.json"
DATA_PREPARATION_DOC = REPOSITORY_ROOT / "docs" / "GMSC_DATA_PREPARATION.md"
BLOCKERS_DOC = REPOSITORY_ROOT / "BLOCKERS.md"
MODEL_CARD_DOC = REPOSITORY_ROOT / "reports" / "GMSC_MODEL_CARD.md"

_PACK_NAMES = {
    f"{stem}.{suffix}"
    for stem in ("development", "calibration", "locked_final")
    for suffix in ("csv", "parquet", "feather", "arrow", "jsonl")
}
_MODEL_SUFFIXES = {
    ".joblib",
    ".pkl",
    ".pickle",
    ".cbm",
    ".onnx",
    ".gguf",
    ".safetensors",
    ".pt",
    ".pth",
    ".bin",
    ".model",
    ".h5",
    ".keras",
    ".tflite",
    ".engine",
    ".mlmodel",
}


def _artifact_kind(name: str) -> str | None:
    lowered = name.lower()
    if lowered in _PACK_NAMES:
        return "gmsc_pack"
    if "split" in lowered and "manifest" in lowered and lowered.endswith(".json"):
        return "split_manifest"
    if Path(lowered).suffix in _MODEL_SUFFIXES:
        return "model_artifact"
    return None


def _validate_root_path(root: Path) -> Path:
    """Reject symlinks in every supplied root path component, not only its leaf."""

    candidate = root if root.is_absolute() else Path.cwd() / root
    if ".." in candidate.parts:
        raise ValueError("scan root must not contain parent-directory traversal")
    current = Path(candidate.anchor)
    for component in candidate.parts[1:]:
        current = current / component
        try:
            metadata = current.lstat()
        except OSError as exc:
            raise ValueError(f"cannot inspect scan root component: {exc}") from exc
        if stat.S_ISLNK(metadata.st_mode):
            raise ValueError("scan root path must not contain symlink components")
    return candidate


def inventory_metadata(root: Path) -> list[dict[str, Any]]:
    """Return candidate artifact metadata without opening files or following links."""

    root = _validate_root_path(root)
    try:
        root_metadata = root.lstat()
    except OSError as exc:
        raise ValueError(f"cannot inspect scan root: {exc}") from exc
    if stat.S_ISLNK(root_metadata.st_mode) or not stat.S_ISDIR(root_metadata.st_mode):
        raise ValueError("scan root must be an existing real directory, not a symlink")

    inventory: list[dict[str, Any]] = []
    pending = [root]
    while pending:
        directory = pending.pop()
        try:
            entries = list(os.scandir(directory))
        except OSError as exc:
            relative = directory.relative_to(root).as_posix()
            raise ValueError(f"cannot inspect directory {relative or '.'}: {exc}") from exc

        for entry in entries:
            path = Path(entry.path)
            try:
                metadata = entry.stat(follow_symlinks=False)
            except OSError as exc:
                relative = path.relative_to(root).as_posix()
                raise ValueError(f"cannot inspect entry {relative}: {exc}") from exc

            if stat.S_ISDIR(metadata.st_mode):
                pending.append(path)
                continue

            artifact_kind = _artifact_kind(entry.name)
            if artifact_kind is None:
                continue

            if stat.S_ISLNK(metadata.st_mode):
                filesystem_type = "symlink"
            elif stat.S_ISREG(metadata.st_mode):
                filesystem_type = "file"
            else:
                filesystem_type = "other"

            relative_path = path.relative_to(root).as_posix()
            inventory.append(
                {
                    "path": relative_path,
                    "artifact_type": artifact_kind,
                    "type": filesystem_type,
                    "bytes": metadata.st_size,
                    "mode": format(stat.S_IMODE(metadata.st_mode), "04o"),
                    "uid": metadata.st_uid,
                    "gid": metadata.st_gid,
                    "mtime_utc": datetime.fromtimestamp(metadata.st_mtime, UTC).isoformat(),
                }
            )

    return sorted(inventory, key=lambda item: str(item["path"]))


def _stated_absence_claims(
    data_preparation: str, blockers: str, model_card: str
) -> dict[str, bool]:
    """Read explicit current report claims; do not infer them from file modes."""

    combined_pack_status = f"{data_preparation}\n{blockers}".casefold()
    return {
        "packs_stated_absent": (
            "реальные split packs пока не создавались" in combined_pack_status
            or "реальные packs не создавались" in combined_pack_status
        ),
        "model_stated_absent": (
            "| model id/version | `not_trained` |" in model_card.casefold()
            and "| model bundle sha-256 | `not_created` |" in model_card.casefold()
        ),
    }


def audit_presence(
    root: Path,
    preregistration: dict[str, Any],
    stated_absence: dict[str, bool],
) -> dict[str, Any]:
    """Compare metadata inventory with the preregistration and explicit status claims."""

    inventory = inventory_metadata(root)
    packs = [item for item in inventory if item["artifact_type"] in {"gmsc_pack", "split_manifest"}]
    models = [item for item in inventory if item["artifact_type"] == "model_artifact"]

    approval = preregistration.get("approval")
    policy = preregistration.get("data_policy")
    execution = preregistration.get("current_execution_status")
    approval = approval if isinstance(approval, dict) else {}
    policy = policy if isinstance(policy, dict) else {}
    execution = execution if isinstance(execution, dict) else {}

    payload_status = policy.get("payload_access_status", "UNKNOWN")
    training_status = execution.get("training", "UNKNOWN")
    training_authorized = approval.get("training_authorized")
    issues: list[dict[str, str]] = []

    if packs and stated_absence.get("packs_stated_absent") is True:
        issues.append(
            {
                "severity": "INCONSISTENT",
                "code": "PACKS_PRESENT_BUT_STATED_ABSENT",
                "message": (
                    "GMSC pack or split-manifest files exist while current project status "
                    "says they were not created."
                ),
            }
        )
    if packs and (
        payload_status == "BLOCKED_PENDING_SOURCE_TERMS_AND_ISOLATION"
        or training_authorized is False
    ):
        issues.append(
            {
                "severity": "WARNING",
                "code": "PACKS_PRESENT_WHILE_ACCESS_PAUSED",
                "message": (
                    "Pack presence does not establish when, why, or under whose "
                    "authorization they were created."
                ),
            }
        )
    if models and stated_absence.get("model_stated_absent") is True:
        issues.append(
            {
                "severity": "INCONSISTENT",
                "code": "MODEL_ARTIFACTS_PRESENT_BUT_MODEL_NOT_TRAINED",
                "message": (
                    "Model artifact files exist while the current model card says "
                    "NOT_TRAINED / NOT_CREATED."
                ),
            }
        )
    if models and (training_status != "COMPLETED" or training_authorized is False):
        issues.append(
            {
                "severity": "WARNING",
                "code": "MODEL_ARTIFACTS_PRESENT_WITHOUT_TRAINING_AUTHORIZATION",
                "message": (
                    "Model artifact presence does not establish valid training, approval, "
                    "or readiness."
                ),
            }
        )

    state = (
        "INCONSISTENT"
        if any(i["severity"] == "INCONSISTENT" for i in issues)
        else ("WARNING" if issues else "CONSISTENT")
    )
    return {
        "status": state,
        "preregistration": {
            "status": preregistration.get("status", "UNKNOWN"),
            "payload_access_status": payload_status,
            "training_status": training_status,
            "training_authorized": training_authorized,
            "physical_isolation_status": (
                policy.get("physical_isolation", {}).get("status", "UNKNOWN")
                if isinstance(policy.get("physical_isolation"), dict)
                else "UNKNOWN"
            ),
        },
        "stated_absence_claims": stated_absence,
        "counts": {
            "gmsc_packs_and_split_manifests": len(packs),
            "model_artifacts": len(models),
            "total_candidates": len(inventory),
        },
        "inventory": inventory,
        "issues": issues,
        "limitations": [
            "Metadata presence does not establish provenance, authorization, content validity, "
            "or training history.",
            "Mode bits and numeric owner/group IDs do not prove physical trust-zone isolation.",
            "Candidate file contents were not opened, parsed, or hashed; symlinks were not "
            "followed.",
        ],
    }


def _read_json_object(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read preregistration JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError("preregistration must contain a JSON object")
    return value


def _read_status_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"cannot read stated status file {path.name}: {exc}") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Audit GMSC/model artifact presence using filesystem metadata only."
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=DEFAULT_ROOT,
        help="directory to scan (default: repository artifacts/private-data)",
    )
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    args = parser.parse_args(argv)

    try:
        preregistration = _read_json_object(PREREGISTRATION_PATH)
        claims = _stated_absence_claims(
            _read_status_text(DATA_PREPARATION_DOC),
            _read_status_text(BLOCKERS_DOC),
            _read_status_text(MODEL_CARD_DOC),
        )
        report = audit_presence(args.root, preregistration, claims)
    except (OSError, ValueError) as exc:
        print(f"GMSC artifact presence audit FAILED: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"GMSC artifact presence status: {report['status']}")
        print(
            "candidates: "
            f"packs/manifests={report['counts']['gmsc_packs_and_split_manifests']}, "
            f"model_artifacts={report['counts']['model_artifacts']}"
        )
        for item in report["inventory"]:
            print(
                f"{item['path']} type={item['type']} artifact={item['artifact_type']} "
                f"bytes={item['bytes']} mode={item['mode']} "
                f"uid={item['uid']} gid={item['gid']} mtime_utc={item['mtime_utc']}"
            )
        for issue in report["issues"]:
            print(f"{issue['severity']} {issue['code']}: {issue['message']}")
        print("Presence does not prove authorization or trust-zone isolation.")

    return 1 if report["status"] == "INCONSISTENT" else 0


if __name__ == "__main__":
    raise SystemExit(main())
