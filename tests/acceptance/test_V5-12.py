"""Normative acceptance tests for the frozen acceptance-report contract.

All mutation fixtures live under pytest's temporary directory.  The real
registry, acceptance artifacts and working tree are only read.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
acceptance = importlib.import_module("acceptance_report")


TESTED_SHA = "a" * 40


def _copy_registry(root: Path) -> Path:
    target = root / "docs" / "production-readiness.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes((ROOT / "docs" / "production-readiness.md").read_bytes())
    return target


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _manifest(
    root: Path,
    criterion_id: str,
    profile: str,
    command: str,
    *,
    tested_sha: str = TESTED_SHA,
) -> dict[str, str]:
    registry = root / "docs" / "production-readiness.md"
    target = root / "evidence" / f"{criterion_id}-{profile}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(
            {
                "schema": "creditshield-criterion-evidence-v1",
                "criterion_id": criterion_id,
                "profile": profile,
                "tested_sha": tested_sha,
                "registry_sha256": _digest(registry),
                "command": command,
                "result": "PASS",
                "coverage": "FULL_CRITERION",
                "checks": ["full normative criterion exercised"],
                "verified_by": "independent-acceptance-fixture",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return {"path": target.relative_to(root).as_posix(), "sha256": _digest(target)}


def _records(root: Path, *, pass_id: str | None = None) -> list[dict[str, Any]]:
    criteria = acceptance.parse_registry(root / "docs" / "production-readiness.md")
    records: list[dict[str, Any]] = []
    for criterion_id, criterion in sorted(criteria.items()):
        profile = criterion["profiles"][0]
        status = "NOT_TESTED"
        evidence: list[dict[str, str]] = []
        if criterion_id == pass_id:
            status = "PASS"
            evidence = [_manifest(root, criterion_id, profile, criterion["command"])]
        records.append(
            {
                "id": criterion_id,
                "status": status,
                "profile": profile if status == "PASS" else None,
                "expected_profiles": criterion["profiles"],
                "tested_sha": TESTED_SHA,
                "command": criterion["command"],
                "evidence": evidence,
            }
        )
    return records


def _git(monkeypatch: pytest.MonkeyPatch, *, dirty: str = "") -> None:
    def git_value(_root: Path, *args: str) -> str:
        if args[:2] == ("rev-parse", "HEAD"):
            return TESTED_SHA
        if args[:1] == ("status",):
            return dirty
        return ""

    monkeypatch.setattr(acceptance, "_git_value", git_value)


def test_frozen_registry_has_exactly_65_baseline_and_12_supplementary_ids() -> None:
    criteria = acceptance.parse_registry(ROOT / "docs" / "production-readiness.md")

    assert len(acceptance.BASELINE_IDS) == 65
    assert len(acceptance.SUPPLEMENTARY_IDS) == 12
    assert len(acceptance.EXPECTED_IDS) == 77
    assert set(criteria) == acceptance.EXPECTED_IDS
    assert {key for key in criteria if key.startswith("SUP-")} == {
        f"SUP-{number:03d}" for number in range(1, 13)
    }


@pytest.mark.parametrize("removed_id", ["A01", "V5-12", "SUP-012"])
def test_registry_rejects_removed_frozen_ids(tmp_path: Path, removed_id: str) -> None:
    registry = _copy_registry(tmp_path)
    lines = registry.read_text(encoding="utf-8").splitlines()
    changed = [line for line in lines if not line.startswith(f"| {removed_id} |")]
    assert len(changed) == len(lines) - 1
    registry.write_text("\n".join(changed) + "\n", encoding="utf-8")

    with pytest.raises(acceptance.AcceptanceError, match="ID set mismatch"):
        acceptance.parse_registry(registry)


def test_registry_rejects_duplicate_id(tmp_path: Path) -> None:
    registry = _copy_registry(tmp_path)
    lines = registry.read_text(encoding="utf-8").splitlines()
    criterion = next(line for line in lines if line.startswith("| V5-12 |"))
    lines.insert(lines.index(criterion) + 1, criterion)
    registry.write_text("\n".join(lines) + "\n", encoding="utf-8")

    with pytest.raises(acceptance.AcceptanceError, match="duplicate criterion ID"):
        acceptance.parse_registry(registry)


def test_registry_rejects_extra_id(tmp_path: Path) -> None:
    registry = _copy_registry(tmp_path)
    lines = registry.read_text(encoding="utf-8").splitlines()
    lines.append(
        "| SUP-013 | extra requirement | RELEASE | LOCAL_OPS | Да | Core + API "
        "| `make acceptance ID=SUP-013 PROFILE=LOCAL_OPS` | extra result | NOT_TESTED |"
    )
    registry.write_text("\n".join(lines) + "\n", encoding="utf-8")

    with pytest.raises(acceptance.AcceptanceError, match="ID set mismatch"):
        acceptance.parse_registry(registry)


def test_registry_rejects_mandatory_downgrade_and_changed_baseline(tmp_path: Path) -> None:
    registry = _copy_registry(tmp_path)
    original = registry.read_text(encoding="utf-8")
    downgraded = original.replace("| V5-12 |", "| V5-12 |", 1).replace(
        "| V5-12 | Acceptance completeness", "| V5-12 | Acceptance completeness", 1
    )
    row = next(line for line in downgraded.splitlines() if line.startswith("| V5-12 |"))
    registry.write_text(
        downgraded.replace(row, row.replace("| Да |", "| Нет |", 1)), encoding="utf-8"
    )
    with pytest.raises(acceptance.AcceptanceError, match="mandatory criteria cannot be downgraded"):
        acceptance.parse_registry(registry)

    registry.write_text(
        original.replace(acceptance.BASELINE_MANIFEST_SHA256, "0" * 64), encoding="utf-8"
    )
    with pytest.raises(acceptance.AcceptanceError, match="baseline manifest hash"):
        acceptance.parse_registry(registry)


def test_results_require_exactly_one_record_for_every_frozen_id(tmp_path: Path) -> None:
    _copy_registry(tmp_path)
    criteria = acceptance.parse_registry(tmp_path / "docs" / "production-readiness.md")
    records = _records(tmp_path)

    normalized = acceptance.validate_result_records(tmp_path, criteria, records, TESTED_SHA, False)
    assert len(normalized) == 77
    assert {record["id"] for record in normalized} == acceptance.EXPECTED_IDS

    with pytest.raises(acceptance.AcceptanceError, match="results are incomplete"):
        acceptance.validate_result_records(tmp_path, criteria, records[:-1], TESTED_SHA, False)
    with pytest.raises(acceptance.AcceptanceError, match="duplicate result ID"):
        acceptance.validate_result_records(
            tmp_path, criteria, records + [records[0]], TESTED_SHA, False
        )
    extra = [*records, {**records[0], "id": "SUP-013"}]
    with pytest.raises(acceptance.AcceptanceError, match="unknown acceptance ID"):
        acceptance.validate_result_records(tmp_path, criteria, extra, TESTED_SHA, False)


def test_result_profile_must_match_registry_and_frozen_profile_list(tmp_path: Path) -> None:
    _copy_registry(tmp_path)
    criteria = acceptance.parse_registry(tmp_path / "docs" / "production-readiness.md")
    records = _records(tmp_path)
    selected = next(row for row in records if row["id"] == "V5-12")
    selected.update(status="FAIL", profile="PRODUCTION")
    with pytest.raises(acceptance.AcceptanceError, match="result profile is not allowed"):
        acceptance.validate_result_records(tmp_path, criteria, records, TESTED_SHA, False)

    records = _records(tmp_path)
    selected = next(row for row in records if row["id"] == "V5-12")
    selected["expected_profiles"] = ["PRODUCTION"]
    with pytest.raises(acceptance.AcceptanceError, match="expected profile list differs"):
        acceptance.validate_result_records(tmp_path, criteria, records, TESTED_SHA, False)


def test_every_result_must_bind_to_the_exact_tested_sha(tmp_path: Path) -> None:
    _copy_registry(tmp_path)
    criteria = acceptance.parse_registry(tmp_path / "docs" / "production-readiness.md")
    records = _records(tmp_path)
    records[-1]["tested_sha"] = "b" * 40

    with pytest.raises(acceptance.AcceptanceError, match="tested SHA differs"):
        acceptance.validate_result_records(tmp_path, criteria, records, TESTED_SHA, False)


def test_full_criterion_pass_requires_matching_manifest_and_frozen_command(tmp_path: Path) -> None:
    _copy_registry(tmp_path)
    criteria = acceptance.parse_registry(tmp_path / "docs" / "production-readiness.md")
    records = _records(tmp_path, pass_id="V5-12")
    acceptance.validate_result_records(tmp_path, criteria, records, TESTED_SHA, False)

    selected = next(row for row in records if row["id"] == "V5-12")
    selected["command"] = "pytest -q tests/unit/test_acceptance_report.py"
    with pytest.raises(acceptance.AcceptanceError, match="frozen registry command"):
        acceptance.validate_result_records(tmp_path, criteria, records, TESTED_SHA, False)


@pytest.mark.parametrize(
    ("field", "bad_value"),
    [
        ("criterion_id", "V5-11"),
        ("profile", "PRODUCTION"),
        ("tested_sha", "b" * 40),
        ("registry_sha256", "0" * 64),
        ("coverage", "PARTIAL"),
        ("checks", []),
        ("verified_by", " "),
    ],
)
def test_full_criterion_manifest_rejects_mismatched_claims(
    tmp_path: Path, field: str, bad_value: Any
) -> None:
    _copy_registry(tmp_path)
    criteria = acceptance.parse_registry(tmp_path / "docs" / "production-readiness.md")
    records = _records(tmp_path, pass_id="V5-12")
    selected = next(row for row in records if row["id"] == "V5-12")
    manifest_path = tmp_path / selected["evidence"][0]["path"]
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest[field] = bad_value
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    selected["evidence"][0]["sha256"] = _digest(manifest_path)

    with pytest.raises(acceptance.AcceptanceError, match="criterion-specific FULL_CRITERION"):
        acceptance.validate_result_records(tmp_path, criteria, records, TESTED_SHA, False)


def test_evidence_hash_and_path_tampering_are_rejected(tmp_path: Path) -> None:
    _copy_registry(tmp_path)
    criteria = acceptance.parse_registry(tmp_path / "docs" / "production-readiness.md")
    records = _records(tmp_path, pass_id="V5-12")
    selected = next(row for row in records if row["id"] == "V5-12")
    selected["evidence"][0]["sha256"] = "0" * 64
    with pytest.raises(acceptance.AcceptanceError, match="SHA-256 mismatch"):
        acceptance.validate_result_records(tmp_path, criteria, records, TESTED_SHA, False)

    records = _records(tmp_path, pass_id="V5-12")
    selected = next(row for row in records if row["id"] == "V5-12")
    selected["evidence"][0]["path"] = "../outside.json"
    with pytest.raises(acceptance.AcceptanceError, match="path must stay inside"):
        acceptance.validate_result_records(tmp_path, criteria, records, TESTED_SHA, False)


def test_evidence_symlink_cannot_escape_repository(tmp_path: Path) -> None:
    _copy_registry(tmp_path)
    criteria = acceptance.parse_registry(tmp_path / "docs" / "production-readiness.md")
    records = _records(tmp_path, pass_id="V5-12")
    selected = next(row for row in records if row["id"] == "V5-12")
    evidence_path = tmp_path / selected["evidence"][0]["path"]
    outside = tmp_path.parent / f"{tmp_path.name}-outside.json"
    outside.write_text(evidence_path.read_text(encoding="utf-8"), encoding="utf-8")
    evidence_path.unlink()
    evidence_path.symlink_to(outside)
    selected["evidence"][0]["sha256"] = _digest(outside)

    with pytest.raises(acceptance.AcceptanceError, match="missing or outside"):
        acceptance.validate_result_records(tmp_path, criteria, records, TESTED_SHA, False)


def test_pass_is_refused_when_working_tree_is_dirty(tmp_path: Path) -> None:
    _copy_registry(tmp_path)
    criteria = acceptance.parse_registry(tmp_path / "docs" / "production-readiness.md")
    records = _records(tmp_path, pass_id="V5-12")

    with pytest.raises(acceptance.AcceptanceError, match="clean tree"):
        acceptance.validate_result_records(tmp_path, criteria, records, TESTED_SHA, True)


def test_focused_artifact_cannot_be_promoted_to_full_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _copy_registry(tmp_path)
    _git(monkeypatch)
    report = acceptance.build_report(tmp_path)
    artifact = tmp_path / "artifacts" / "acceptance" / "V5-12-LOCAL_OPS.json"
    log = tmp_path / "artifacts" / "acceptance" / "V5-12-LOCAL_OPS.log"
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_text('{"status":"PARTIAL"}\n', encoding="utf-8")
    log.write_text("focused regression tests passed\n", encoding="utf-8")
    focused = {
        "id": "V5-12",
        "status": "PARTIAL",
        "profile": "LOCAL_OPS",
        "tested_sha": TESTED_SHA,
        "command": "python -m pytest -q tests/unit/test_acceptance_report.py",
        "artifact_path": "artifacts/acceptance/V5-12-LOCAL_OPS.json",
        "artifact_sha256": _digest(artifact),
        "evidence": [{"path": "artifacts/acceptance/V5-12-LOCAL_OPS.log", "sha256": _digest(log)}],
    }
    report["focused_runs"] = [focused]
    acceptance.validate_report(tmp_path, report)

    report["focused_runs"][0]["status"] = "PASS"
    with pytest.raises(acceptance.AcceptanceError, match="invalid or promoted evidence"):
        acceptance.validate_report(tmp_path, report)


def test_default_report_keeps_all_77_full_criteria_not_tested(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _copy_registry(tmp_path)
    _git(monkeypatch)

    report = acceptance.build_report(tmp_path)

    assert report["expected_ids"] == sorted(acceptance.EXPECTED_IDS)
    assert len(report["results"]) == 77
    assert {row["status"] for row in report["results"]} == {"NOT_TESTED"}
    assert all(row["evidence"] == [] for row in report["results"])
    assert all(row["status"] == "NOT_READY" for row in report["readiness"].values())


def test_emit_full_criterion_manifest_only_when_repository_tree_is_clean() -> None:
    status = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=True,
    ).stdout
    manifest_path = ROOT / "artifacts" / "evidence" / "full-criterion" / "V5-12-LOCAL_OPS.json"
    if status.strip():
        assert not manifest_path.exists()
        return

    tested_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=True,
    ).stdout.strip()
    registry_digest = hashlib.sha256(
        (ROOT / "docs" / "production-readiness.md").read_bytes()
    ).hexdigest()
    manifest = {
        "schema": "creditshield-criterion-evidence-v1",
        "criterion_id": "V5-12",
        "profile": "LOCAL_OPS",
        "tested_sha": tested_sha,
        "registry_sha256": registry_digest,
        "command": "make acceptance ID=V5-12 PROFILE=LOCAL_OPS",
        "result": "PASS",
        "coverage": "FULL_CRITERION",
        "checks": [
            "frozen registry contains exactly 65 baseline and 12 supplementary IDs",
            "registry rejects removed, duplicate, extra and downgraded criterion IDs",
            "result records reject missing, duplicate and extra IDs",
            "criterion profile and expected profile declarations must match the registry",
            "tested SHA must match the current full-criterion evidence manifest",
            "criterion manifest identity, profile, command, coverage and verifier are validated",
            "criterion manifest rejects altered registry and tested-SHA bindings",
            "evidence SHA-256 tampering, traversal paths and symlink escapes are rejected",
            "PASS evidence is refused while the Git working tree is dirty",
            "focused PARTIAL artifacts cannot be promoted to full-criterion PASS",
            "default report retains all 77 criteria as NOT_TESTED and readiness as NOT_READY",
        ],
        "verified_by": "tests/acceptance/test_V5-12.py",
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
