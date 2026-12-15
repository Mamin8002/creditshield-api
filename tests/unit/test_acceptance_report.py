from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import acceptance_report as acceptance


def _copy_registry(tmp_path: Path) -> Path:
    docs = tmp_path / "docs"
    docs.mkdir()
    source = acceptance.ROOT / "docs/production-readiness.md"
    target = docs / "production-readiness.md"
    target.write_bytes(source.read_bytes())
    return target


def _evidence(tmp_path: Path) -> list[dict[str, str]]:
    target = tmp_path / "evidence" / "proof.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text('{"verified": true}\n', encoding="utf-8")
    return [
        {
            "path": "evidence/proof.json",
            "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
        }
    ]


def _pass_records(root: Path, *, tested_sha: str = "a" * 40) -> list[dict[str, object]]:
    criteria = acceptance.parse_registry(root / "docs/production-readiness.md")
    registry_sha = acceptance.sha256_file(root / "docs/production-readiness.md")
    records: list[dict[str, object]] = []
    for criterion_id, criterion in sorted(criteria.items()):
        profile = criterion["profiles"][0]
        command = criterion["command"]
        target = root / "evidence" / f"{criterion_id}.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(
                {
                    "schema": "creditshield-criterion-evidence-v1",
                    "criterion_id": criterion_id,
                    "profile": profile,
                    "tested_sha": tested_sha,
                    "registry_sha256": registry_sha,
                    "command": command,
                    "result": "PASS",
                    "coverage": "FULL_CRITERION",
                    "checks": ["full criterion evidence reviewed"],
                    "verified_by": "unit-test-reviewer",
                }
            )
            + "\n",
            encoding="utf-8",
        )
        records.append(
            {
                "id": criterion_id,
                "status": "PASS",
                "profile": profile,
                "tested_sha": tested_sha,
                "command": command,
                "evidence": [
                    {
                        "path": target.relative_to(root).as_posix(),
                        "sha256": acceptance.sha256_file(target),
                    }
                ],
            }
        )
    return records


def _passing_gates(root: Path) -> dict[str, object]:
    proof = _evidence(root)
    names = (
        acceptance.ENGINEERING_GATES
        | acceptance.PILOT_GATES
        | acceptance.PRODUCTION_GATES
        | {"metering_policy_approved"}
    )
    gates: dict[str, object] = {name: {"status": "PASS", "evidence": proof} for name in names}
    gates["commercial_metering_enabled"] = False
    return gates


def test_registry_contains_frozen_65_and_12_supplementary_ids() -> None:
    criteria = acceptance.parse_registry(acceptance.ROOT / "docs/production-readiness.md")

    assert set(criteria) == acceptance.EXPECTED_IDS
    assert len(acceptance.BASELINE_IDS) == 65
    assert len(acceptance.SUPPLEMENTARY_IDS) == 12


def test_focused_suite_coverage_inventory_is_explicit_and_diagnostic_only() -> None:
    coverage = acceptance.focused_suite_coverage(acceptance.ROOT)

    assert coverage["expected_count"] == 77
    assert coverage["mapped_count"] == len(acceptance.FOCUSED_SUITES)
    assert coverage["unmapped_ids"] == sorted(
        acceptance.EXPECTED_IDS - acceptance.FOCUSED_SUITES.keys()
    )
    assert coverage["diagnostic_only"] is True
    assert not coverage["missing_suite_files"]


def test_registry_rejects_removed_baseline_id(tmp_path: Path) -> None:
    registry = _copy_registry(tmp_path)
    content = registry.read_text(encoding="utf-8")
    registry.write_text(content.replace("| E2E-11 |", "| E2E-99 |", 1), encoding="utf-8")

    with pytest.raises(acceptance.AcceptanceError, match="ID set mismatch"):
        acceptance.parse_registry(registry)


def test_default_report_marks_everything_not_tested(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _copy_registry(tmp_path)
    monkeypatch.setattr(acceptance, "ROOT", tmp_path)
    monkeypatch.setattr(acceptance, "_git_value", lambda *_args: "a" * 40)

    report = acceptance.build_report(tmp_path)

    assert report["expected_ids"] == sorted(acceptance.EXPECTED_IDS)
    assert len(report["results"]) == 77
    assert report["focused_suite_coverage"]["expected_count"] == 77
    assert {row["status"] for row in report["results"]} == {"NOT_TESTED"}
    assert all(row["profile"] is None for row in report["results"])
    assert all(value["status"] == "NOT_READY" for value in report["readiness"].values())


def test_result_set_rejects_duplicate_and_missing_ids(tmp_path: Path) -> None:
    _copy_registry(tmp_path)
    criteria = acceptance.parse_registry(tmp_path / "docs/production-readiness.md")
    records = _pass_records(tmp_path)

    with pytest.raises(acceptance.AcceptanceError, match="duplicate result ID"):
        acceptance.validate_result_records(
            tmp_path, criteria, records + [records[0]], "a" * 40, False
        )
    with pytest.raises(acceptance.AcceptanceError, match="results are incomplete"):
        acceptance.validate_result_records(tmp_path, criteria, records[:-1], "a" * 40, False)


def test_pass_requires_clean_tree_and_valid_evidence_hash(tmp_path: Path) -> None:
    _copy_registry(tmp_path)
    criteria = acceptance.parse_registry(tmp_path / "docs/production-readiness.md")
    records = _pass_records(tmp_path)

    with pytest.raises(acceptance.AcceptanceError, match="clean tree"):
        acceptance.validate_result_records(tmp_path, criteria, records, "a" * 40, True)

    records[0]["evidence"][0]["sha256"] = "0" * 64
    with pytest.raises(acceptance.AcceptanceError, match="SHA-256 mismatch"):
        acceptance.validate_result_records(tmp_path, criteria, records, "a" * 40, False)


def test_pass_requires_unique_full_criterion_manifest_and_frozen_command(
    tmp_path: Path,
) -> None:
    _copy_registry(tmp_path)
    criteria = acceptance.parse_registry(tmp_path / "docs/production-readiness.md")
    records = _pass_records(tmp_path)
    records[0]["evidence"] = _evidence(tmp_path)
    with pytest.raises(acceptance.AcceptanceError, match="criterion-specific FULL_CRITERION"):
        acceptance.validate_result_records(tmp_path, criteria, records, "a" * 40, False)

    records = _pass_records(tmp_path)
    records[0]["command"] = "pytest -q tests/unit/test_something.py"
    with pytest.raises(acceptance.AcceptanceError, match="frozen registry command"):
        acceptance.validate_result_records(tmp_path, criteria, records, "a" * 40, False)


def test_blocked_result_requires_actionable_owner_and_unblock_condition(tmp_path: Path) -> None:
    _copy_registry(tmp_path)
    criteria = acceptance.parse_registry(tmp_path / "docs/production-readiness.md")
    records = _pass_records(tmp_path)
    records[0]["status"] = "BLOCKED"
    records[0]["blocker"] = {"owner": "", "resource": "dataset", "unblock_condition": "terms"}

    with pytest.raises(acceptance.AcceptanceError, match="BLOCKED requires"):
        acceptance.validate_result_records(tmp_path, criteria, records, "a" * 40, False)


def test_evidence_gates_reject_unknown_fields_and_pass_on_dirty_tree(tmp_path: Path) -> None:
    _copy_registry(tmp_path)
    proof = _evidence(tmp_path)
    with pytest.raises(acceptance.AcceptanceError, match="unknown evidence gates"):
        acceptance.validate_gates(
            tmp_path, {"invented_gate": {"status": "PASS", "evidence": proof}}, False
        )
    with pytest.raises(acceptance.AcceptanceError, match="PASS requires a clean tree"):
        acceptance.validate_gates(
            tmp_path,
            {"gmsc_training_verified": {"status": "PASS", "evidence": proof}},
            True,
        )


def test_readiness_distinguishes_engineering_pilot_and_production_gates(tmp_path: Path) -> None:
    _copy_registry(tmp_path)
    results = acceptance.validate_result_records(
        tmp_path,
        acceptance.parse_registry(tmp_path / "docs/production-readiness.md"),
        _pass_records(tmp_path),
        "a" * 40,
        False,
    )
    gates = _passing_gates(tmp_path)

    full = acceptance.calculate_readiness(tmp_path, results, gates, False)
    assert full["ENGINEERING_READY"]["status"] == "READY"
    assert full["PILOT_READY"]["status"] == "READY"
    assert full["PRODUCTION_READY"]["status"] == "READY"

    gates.pop("qwen_gguf_verified")
    without_qwen = acceptance.calculate_readiness(tmp_path, results, gates, False)
    assert without_qwen["ENGINEERING_READY"]["status"] == "NOT_READY"

    gates = _passing_gates(tmp_path)
    gates["commercial_metering_enabled"] = False
    without_tariff = acceptance.calculate_readiness(tmp_path, results, gates, False)
    assert without_tariff["PILOT_READY"]["status"] == "READY"

    gates["commercial_metering_enabled"] = True
    gates.pop("metering_policy_approved")
    without_metering_policy = acceptance.calculate_readiness(tmp_path, results, gates, False)
    assert without_metering_policy["PILOT_READY"]["status"] == "NOT_READY"

    gates = _passing_gates(tmp_path)
    gates.pop("target_restore_verified")
    without_target_restore = acceptance.calculate_readiness(tmp_path, results, gates, False)
    assert without_target_restore["PRODUCTION_READY"]["status"] == "NOT_READY"


def test_focused_suite_success_is_only_partial_and_writes_hashed_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _copy_registry(tmp_path)
    demo_test = tmp_path / "tests/unit/test_demo.py"
    demo_test.parent.mkdir(parents=True)
    demo_test.write_text("def test_demo() -> None: pass\n", encoding="utf-8")
    monkeypatch.setattr(
        acceptance, "_git_value", lambda _root, *args: "a" * 40 if args[0] == "rev-parse" else ""
    )
    monkeypatch.setattr(acceptance, "FOCUSED_SUITES", {"A01": ("tests/unit/test_demo.py",)})
    monkeypatch.setattr(
        acceptance.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 0, stdout="1 passed\n"),
    )

    report = acceptance.run_focused_acceptance(
        tmp_path, "A01", "FACTS_ONLY", Path("artifacts/acceptance/A01-FACTS_ONLY.json")
    )

    selected = next(row for row in report["results"] if row["id"] == "A01")
    assert selected["status"] == "PARTIAL"
    assert selected["profile"] == "FACTS_ONLY"
    assert selected["evidence"][0]["path"] == "artifacts/acceptance/A01-FACTS_ONLY.log"
    assert (
        acceptance.sha256_file(tmp_path / selected["evidence"][0]["path"])
        == selected["evidence"][0]["sha256"]
    )

    aggregate = acceptance.build_report(tmp_path)
    assert aggregate["focused_runs"] == [
        {
            "id": "A01",
            "status": "PARTIAL",
            "profile": "FACTS_ONLY",
            "tested_sha": "a" * 40,
            "command": f"{acceptance.sys.executable} -m pytest -q tests/unit/test_demo.py",
            "artifact_path": "artifacts/acceptance/A01-FACTS_ONLY.json",
            "artifact_sha256": acceptance.sha256_file(
                tmp_path / "artifacts/acceptance/A01-FACTS_ONLY.json"
            ),
            "evidence": [
                {
                    "path": "artifacts/acceptance/A01-FACTS_ONLY.log",
                    "sha256": acceptance.sha256_file(
                        tmp_path / "artifacts/acceptance/A01-FACTS_ONLY.log"
                    ),
                }
            ],
        }
    ]


def test_focused_suite_with_only_skipped_tests_remains_not_tested(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _copy_registry(tmp_path)
    demo_test = tmp_path / "tests/integration/test_demo.py"
    demo_test.parent.mkdir(parents=True)
    demo_test.write_text("def test_demo() -> None: pass\n", encoding="utf-8")
    monkeypatch.setattr(
        acceptance, "_git_value", lambda _root, *args: "a" * 40 if args[0] == "rev-parse" else ""
    )
    monkeypatch.setattr(acceptance, "FOCUSED_SUITES", {"A01": ("tests/integration/test_demo.py",)})
    monkeypatch.setattr(
        acceptance.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 0, stdout="2 skipped\n"),
    )

    report = acceptance.run_focused_acceptance(
        tmp_path, "A01", "FACTS_ONLY", Path("artifacts/acceptance/A01-FACTS_ONLY.json")
    )

    selected = next(row for row in report["results"] if row["id"] == "A01")
    assert selected["status"] == "NOT_TESTED"
    assert selected["profile"] == "FACTS_ONLY"
    assert selected["evidence"][0]["path"].endswith(".log")

    aggregate = acceptance.build_report(tmp_path)
    assert aggregate["focused_runs"][0]["status"] == "NOT_TESTED"


def test_focused_suite_rejects_profile_not_declared_for_id(tmp_path: Path) -> None:
    _copy_registry(tmp_path)
    with pytest.raises(acceptance.AcceptanceError, match="profile .* is not allowed"):
        acceptance.run_focused_acceptance(
            tmp_path, "A01", "PRODUCTION", Path("artifacts/acceptance/bad.json")
        )


def test_full_acceptance_stays_not_tested_when_normative_suite_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _copy_registry(tmp_path)
    monkeypatch.setattr(
        acceptance, "_git_value", lambda _root, *args: "a" * 40 if args[0] == "rev-parse" else ""
    )

    report = acceptance.run_full_acceptance(
        tmp_path, "A01", "FACTS_ONLY", Path("artifacts/acceptance/full-A01-FACTS_ONLY.json")
    )

    selected = next(row for row in report["results"] if row["id"] == "A01")
    criteria = acceptance.parse_registry(tmp_path / "docs/production-readiness.md")
    assert selected["status"] == "NOT_TESTED"
    assert selected["profile"] == "FACTS_ONLY"
    assert selected["command"] == criteria["A01"]["command"]
    assert selected["evidence"] == []


def test_full_acceptance_pass_requires_manifest_from_normative_suite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _copy_registry(tmp_path)
    suite = tmp_path / "tests/acceptance/test_A01.py"
    suite.parent.mkdir(parents=True)
    suite.write_text("def test_full_criterion() -> None: pass\n", encoding="utf-8")
    monkeypatch.setattr(
        acceptance, "_git_value", lambda _root, *args: "a" * 40 if args[0] == "rev-parse" else ""
    )

    def run_suite(
        command: list[str], *, cwd: Path, **_kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        criteria = acceptance.parse_registry(cwd / "docs/production-readiness.md")
        manifest_path = cwd / "artifacts/evidence/full-criterion/A01-FACTS_ONLY.json"
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(
            json.dumps(
                {
                    "schema": "creditshield-criterion-evidence-v1",
                    "criterion_id": "A01",
                    "profile": "FACTS_ONLY",
                    "tested_sha": "a" * 40,
                    "registry_sha256": acceptance.sha256_file(cwd / "docs/production-readiness.md"),
                    "command": criteria["A01"]["command"],
                    "result": "PASS",
                    "coverage": "FULL_CRITERION",
                    "checks": ["full normative API/legacy-history permission scenario"],
                    "verified_by": "synthetic-independent-acceptance-test",
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(command, 0, stdout="1 passed\n")

    monkeypatch.setattr(acceptance.subprocess, "run", run_suite)
    report = acceptance.run_full_acceptance(
        tmp_path, "A01", "FACTS_ONLY", Path("artifacts/acceptance/full-A01-FACTS_ONLY.json")
    )

    selected = next(row for row in report["results"] if row["id"] == "A01")
    assert selected["status"] == "PASS"
    assert selected["evidence"][0]["path"].endswith("A01-FACTS_ONLY.json")


def test_report_validation_rejects_tampered_readiness(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _copy_registry(tmp_path)
    monkeypatch.setattr(
        acceptance, "_git_value", lambda _root, *args: "a" * 40 if args[0] == "rev-parse" else ""
    )
    report = acceptance.build_report(tmp_path)
    report["readiness"]["ENGINEERING_READY"]["status"] = "READY"

    with pytest.raises(acceptance.AcceptanceError, match="readiness does not match"):
        acceptance.validate_report(tmp_path, report)
