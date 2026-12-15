"""E2E-11: acceptance report completeness mutation is detected fail-closed."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import acceptance_report as acceptance  # noqa: E402

TESTED_SHA = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
TARGET_MANIFEST = Path("artifacts/evidence/full-criterion/E2E-11-LOCAL_OPS.json")
FROZEN_COMMAND = "make acceptance ID=E2E-11 PROFILE=LOCAL_OPS"


def _copy_validation_inputs(root: Path) -> None:
    """Create a minimal disposable repository with the real frozen registry/tests."""

    (root / "docs").mkdir(parents=True)
    shutil.copy2(ROOT / "docs/production-readiness.md", root / "docs/production-readiness.md")
    shutil.copytree(ROOT / "tests", root / "tests", dirs_exist_ok=True)


def _write_full_positive_report(root: Path) -> dict[str, Any]:
    criteria = acceptance.parse_registry(root / "docs/production-readiness.md")
    registry_sha = acceptance.sha256_file(root / "docs/production-readiness.md")
    evidence_root = root / "artifacts/evidence/full-criterion"
    evidence_root.mkdir(parents=True)
    records: list[dict[str, Any]] = []

    for criterion_id in sorted(acceptance.EXPECTED_IDS):
        criterion = criteria[criterion_id]
        profile = "LOCAL_OPS" if "LOCAL_OPS" in criterion["profiles"] else criterion["profiles"][0]
        manifest_path = evidence_root / f"{criterion_id}-{profile}.json"
        manifest = {
            "schema": "creditshield-criterion-evidence-v1",
            "criterion_id": criterion_id,
            "profile": profile,
            "tested_sha": TESTED_SHA,
            "registry_sha256": registry_sha,
            "command": criterion["command"],
            "result": "PASS",
            "coverage": "FULL_CRITERION",
            "checks": [
                f"{criterion_id}: complete normative scenario evidence fixture validated",
                "evidence path and SHA-256 verified against the copied repository",
            ],
            "verified_by": "tests/acceptance/test_E2E-11.py",
        }
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        records.append(
            {
                "id": criterion_id,
                "status": "PASS",
                "profile": profile,
                "tested_sha": TESTED_SHA,
                "command": criterion["command"],
                "evidence": [
                    {
                        "path": manifest_path.relative_to(root).as_posix(),
                        "sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
                    }
                ],
            }
        )

    input_path = root / "acceptance-results.json"
    input_path.write_text(json.dumps({"results": records, "gates": {}}), encoding="utf-8")
    report = acceptance.build_report(root, input_path)
    report_path = root / "artifacts/acceptance-report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def _copy_report(root: Path, name: str, report: dict[str, Any]) -> dict[str, Any]:
    target = root / "report-mutations" / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return json.loads(target.read_text(encoding="utf-8"))


@pytest.fixture
def positive_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, dict[str, Any]]:
    _copy_validation_inputs(tmp_path)
    monkeypatch.setattr(
        acceptance,
        "_git_value",
        lambda _root, *args: TESTED_SHA if args == ("rev-parse", "HEAD") else "",
    )
    report = _write_full_positive_report(tmp_path)
    acceptance.validate_report(tmp_path, report)
    return tmp_path, report


def test_missing_one_result_row_is_rejected_with_exact_frozen_id(
    positive_report: tuple[Path, dict[str, Any]],
) -> None:
    root, report = positive_report
    original_rows = report["results"]
    assert len(original_rows) == 77
    assert {row["id"] for row in original_rows} == acceptance.EXPECTED_IDS

    # Mutate a separate report copy and remove exactly the E2E-11 result row.
    mutated = _copy_report(root, "missing-E2E-11.json", report)
    mutated["results"] = [row for row in mutated["results"] if row["id"] != "E2E-11"]
    assert len(mutated["results"]) == len(original_rows) - 1
    assert sum(row["id"] == "E2E-11" for row in original_rows) == 1

    with pytest.raises(acceptance.AcceptanceError) as error:
        acceptance.validate_report(root, mutated)

    assert "results are incomplete" in str(error.value)
    assert "E2E-11" in str(error.value)
    assert "E2E-10" not in str(error.value)


def test_restored_row_in_independent_report_copy_passes(
    positive_report: tuple[Path, dict[str, Any]],
) -> None:
    root, report = positive_report
    restored = _copy_report(root, "restored-E2E-11.json", report)
    e2e11 = next(row for row in report["results"] if row["id"] == "E2E-11")
    restored["results"] = [row for row in restored["results"] if row["id"] != "E2E-11"]
    restored["results"].append(json.loads(json.dumps(e2e11)))

    acceptance.validate_report(root, restored)
    assert len(restored["results"]) == 77
    assert {row["id"] for row in restored["results"]} == acceptance.EXPECTED_IDS


def test_duplicate_and_extra_result_ids_are_distinguished_from_missing_ids(
    positive_report: tuple[Path, dict[str, Any]],
) -> None:
    root, report = positive_report

    duplicate = _copy_report(root, "duplicate-ID.json", report)
    duplicate["results"].append(json.loads(json.dumps(duplicate["results"][0])))
    with pytest.raises(acceptance.AcceptanceError, match="duplicate result ID"):
        acceptance.validate_report(root, duplicate)

    extra = _copy_report(root, "extra-ID.json", report)
    extra["results"][0]["id"] = "E2E-99"
    with pytest.raises(acceptance.AcceptanceError, match="unknown acceptance ID: E2E-99"):
        acceptance.validate_report(root, extra)


def test_deleting_id_from_registry_and_results_cannot_change_frozen_expected_ids(
    positive_report: tuple[Path, dict[str, Any]],
) -> None:
    root, report = positive_report
    registry_path = root / "docs/production-readiness.md"
    registry = registry_path.read_text(encoding="utf-8")
    assert registry.count("| E2E-11 |") == 1
    registry_path.write_text(registry.replace("| E2E-11 |", "| E2E-99 |", 1), encoding="utf-8")

    mutated = _copy_report(root, "registry-and-result-deleted.json", report)
    mutated["results"] = [row for row in mutated["results"] if row["id"] != "E2E-11"]
    with pytest.raises(acceptance.AcceptanceError) as error:
        acceptance.validate_report(root, mutated)

    assert "registry ID set mismatch" in str(error.value)
    assert "E2E-11" in str(error.value)


def test_manifest_generator_binds_exact_clean_head_registry_and_full_criterion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise manifest emission in a clean temporary checkout only."""

    real_manifest = ROOT / TARGET_MANIFEST
    assert not real_manifest.exists(), "do not overwrite or reuse a real E2E-11 manifest"
    real_status = subprocess.check_output(
        ["git", "status", "--porcelain"], cwd=ROOT, text=True
    ).strip()
    if real_status:
        # A dirty working tree cannot produce durable acceptance evidence.
        assert not real_manifest.exists()
    _copy_validation_inputs(tmp_path)
    suite = tmp_path / "tests/acceptance/test_E2E-11.py"
    suite.parent.mkdir(parents=True, exist_ok=True)
    suite.write_text("def test_fixture() -> None: pass\n", encoding="utf-8")
    monkeypatch.setattr(
        acceptance,
        "_git_value",
        lambda _root, *args: TESTED_SHA if args == ("rev-parse", "HEAD") else "",
    )

    def run_suite(
        command: list[str], *, cwd: Path, **_kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        criteria = acceptance.parse_registry(cwd / "docs/production-readiness.md")
        manifest_path = cwd / TARGET_MANIFEST
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(
            json.dumps(
                {
                    "schema": "creditshield-criterion-evidence-v1",
                    "criterion_id": "E2E-11",
                    "profile": "LOCAL_OPS",
                    "tested_sha": TESTED_SHA,
                    "registry_sha256": acceptance.sha256_file(cwd / "docs/production-readiness.md"),
                    "command": criteria["E2E-11"]["command"],
                    "result": "PASS",
                    "coverage": "FULL_CRITERION",
                    "checks": [
                        "independent 77-ID positive fixture validates",
                        "missing E2E-11 row is rejected with its exact frozen ID",
                        "restored positive report validates",
                    ],
                    "verified_by": "tests/acceptance/test_E2E-11.py",
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(command, 0, stdout="5 passed\n")

    monkeypatch.setattr(acceptance.subprocess, "run", run_suite)
    report = acceptance.run_full_acceptance(
        tmp_path, "E2E-11", "LOCAL_OPS", Path("artifacts/acceptance/E2E-11-LOCAL_OPS.json")
    )

    selected = next(row for row in report["results"] if row["id"] == "E2E-11")
    assert selected["status"] == "PASS"
    assert selected["command"] == FROZEN_COMMAND
    assert selected["evidence"][0]["path"] == TARGET_MANIFEST.as_posix()
    manifest = json.loads((tmp_path / TARGET_MANIFEST).read_text(encoding="utf-8"))
    assert manifest["tested_sha"] == TESTED_SHA
    assert manifest["registry_sha256"] == acceptance.sha256_file(
        tmp_path / "docs/production-readiness.md"
    )
    assert manifest["command"] == FROZEN_COMMAND
    assert manifest["coverage"] == "FULL_CRITERION"
    assert manifest["checks"]
    assert manifest["verified_by"] == "tests/acceptance/test_E2E-11.py"
    assert not real_manifest.exists()
