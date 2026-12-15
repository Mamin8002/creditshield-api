import builtins
import importlib.util
import json
from pathlib import Path
from typing import Any, cast

import pytest

_SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "audit_gmsc_artifact_presence.py"
_SPEC = importlib.util.spec_from_file_location("audit_gmsc_artifact_presence", _SCRIPT_PATH)
assert _SPEC is not None and _SPEC.loader is not None
audit = cast(Any, importlib.util.module_from_spec(_SPEC))
_SPEC.loader.exec_module(audit)


def _paused_preregistration() -> dict[str, Any]:
    return {
        "status": "PAUSED_BY_USER_PENDING_SOURCE_TERMS_AND_ISOLATION",
        "approval": {"training_authorized": False},
        "data_policy": {
            "payload_access_status": "BLOCKED_PENDING_SOURCE_TERMS_AND_ISOLATION",
            "physical_isolation": {"status": "NOT_VERIFIED"},
        },
        "current_execution_status": {
            "training": "PAUSED_BY_USER_NOT_AUTHORIZED",
        },
    }


def _claims(*, packs_absent: bool = True, model_absent: bool = True) -> dict[str, bool]:
    return {
        "packs_stated_absent": packs_absent,
        "model_stated_absent": model_absent,
    }


def test_empty_root_matches_paused_preregistration(tmp_path: Path) -> None:
    report = audit.audit_presence(tmp_path, _paused_preregistration(), _claims())

    assert report["status"] == "CONSISTENT"
    assert report["counts"] == {
        "gmsc_packs_and_split_manifests": 0,
        "model_artifacts": 0,
        "total_candidates": 0,
    }
    assert report["preregistration"]["physical_isolation_status"] == "NOT_VERIFIED"
    assert any(
        "do not prove physical trust-zone isolation" in item for item in report["limitations"]
    )


def test_existing_packs_conflict_with_explicit_no_pack_status(tmp_path: Path) -> None:
    (tmp_path / "training").mkdir()
    (tmp_path / "training" / "development.csv").touch()
    (tmp_path / "training" / "calibration.csv").touch()
    (tmp_path / "evaluator").mkdir()
    (tmp_path / "evaluator" / "locked_final.csv").touch()
    (tmp_path / "manifests").mkdir()
    (tmp_path / "manifests" / "split_manifest.json").touch()

    report = audit.audit_presence(tmp_path, _paused_preregistration(), _claims())

    assert report["status"] == "INCONSISTENT"
    assert report["counts"]["gmsc_packs_and_split_manifests"] == 4
    codes = {issue["code"] for issue in report["issues"]}
    assert "PACKS_PRESENT_BUT_STATED_ABSENT" in codes
    assert "PACKS_PRESENT_WHILE_ACCESS_PAUSED" in codes
    assert {item["path"] for item in report["inventory"]} == {
        "training/development.csv",
        "training/calibration.csv",
        "evaluator/locked_final.csv",
        "manifests/split_manifest.json",
    }


def test_model_files_conflict_with_not_trained_status(tmp_path: Path) -> None:
    (tmp_path / "models").mkdir()
    (tmp_path / "models" / "risk-model.joblib").touch()

    report = audit.audit_presence(tmp_path, _paused_preregistration(), _claims(packs_absent=False))

    assert report["status"] == "INCONSISTENT"
    assert report["counts"]["model_artifacts"] == 1
    assert {issue["code"] for issue in report["issues"]} == {
        "MODEL_ARTIFACTS_PRESENT_BUT_MODEL_NOT_TRAINED",
        "MODEL_ARTIFACTS_PRESENT_WITHOUT_TRAINING_AUTHORIZATION",
    }


def test_inventory_uses_lstat_metadata_and_never_follows_symlinks(tmp_path: Path) -> None:
    root = tmp_path / "private-data"
    root.mkdir()
    target = tmp_path / "outside-development.csv"
    target.touch()
    (root / "development.csv").symlink_to(target)
    outside_dir = tmp_path / "outside-dir"
    outside_dir.mkdir()
    (outside_dir / "locked_final.csv").touch()
    (root / "linked-directory").symlink_to(outside_dir, target_is_directory=True)

    inventory = audit.inventory_metadata(root)

    assert len(inventory) == 1
    assert inventory[0]["path"] == "development.csv"
    assert inventory[0]["type"] == "symlink"
    assert inventory[0]["artifact_type"] == "gmsc_pack"
    assert "locked_final.csv" not in {item["path"] for item in inventory}


def test_inventory_reports_numeric_owner_group_and_mode(tmp_path: Path) -> None:
    path = tmp_path / "development.csv"
    path.touch()
    path.chmod(0o440)
    metadata = path.lstat()

    [item] = audit.inventory_metadata(tmp_path)

    assert item["bytes"] == 0
    assert item["mode"] == "0440"
    assert item["uid"] == metadata.st_uid
    assert item["gid"] == metadata.st_gid
    assert isinstance(item["uid"], int)
    assert isinstance(item["gid"], int)
    assert item["mtime_utc"].endswith("+00:00")


def test_inventory_never_opens_or_reads_candidate_contents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "development.csv").write_bytes(b"must never be read")
    (tmp_path / "risk-model.gguf").write_bytes(b"also must never be read")

    def reject_content_access(*args: object, **kwargs: object) -> Any:
        raise AssertionError("candidate artifact contents must never be accessed")

    monkeypatch.setattr(builtins, "open", reject_content_access)
    monkeypatch.setattr(Path, "open", reject_content_access)
    monkeypatch.setattr(Path, "read_bytes", reject_content_access)
    monkeypatch.setattr(Path, "read_text", reject_content_access)

    inventory = audit.inventory_metadata(tmp_path)

    assert {item["path"] for item in inventory} == {"development.csv", "risk-model.gguf"}


def test_symlink_scan_root_is_rejected_without_following_it(tmp_path: Path) -> None:
    real_root = tmp_path / "real"
    real_root.mkdir()
    link_root = tmp_path / "link"
    link_root.symlink_to(real_root, target_is_directory=True)

    with pytest.raises(ValueError, match="symlink components"):
        audit.inventory_metadata(link_root)


def test_symlink_in_scan_root_ancestor_is_rejected(tmp_path: Path) -> None:
    real_parent = tmp_path / "real-parent"
    real_parent.mkdir()
    real_root = real_parent / "child"
    real_root.mkdir()
    linked_parent = tmp_path / "linked-parent"
    linked_parent.symlink_to(real_parent, target_is_directory=True)

    with pytest.raises(ValueError, match="symlink components"):
        audit.inventory_metadata(linked_parent / "child")


def test_status_claim_detection_uses_explicit_no_pack_and_no_model_text() -> None:
    claims = audit._stated_absence_claims(
        "Реальные split packs пока не создавались.",
        "BLK-005: реальные packs не создавались.",
        "| Model ID/version | `NOT_TRAINED` |\n| Model bundle SHA-256 | `NOT_CREATED` |",
    )

    assert claims == {"packs_stated_absent": True, "model_stated_absent": True}


def test_cli_json_returns_nonzero_on_status_contradiction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    scan_root = tmp_path / "scan"
    scan_root.mkdir()
    (scan_root / "development.csv").touch()
    preregistration_path = tmp_path / "prereg.json"
    preregistration_path.write_text(json.dumps(_paused_preregistration()), encoding="utf-8")
    data_doc = tmp_path / "data.md"
    data_doc.write_text("Реальные split packs пока не создавались.", encoding="utf-8")
    blockers_doc = tmp_path / "blockers.md"
    blockers_doc.write_text("Реальные packs не создавались.", encoding="utf-8")
    model_card = tmp_path / "model.md"
    model_card.write_text(
        "| Model ID/version | `NOT_TRAINED` |\n| Model bundle SHA-256 | `NOT_CREATED` |",
        encoding="utf-8",
    )
    monkeypatch.setattr(audit, "PREREGISTRATION_PATH", preregistration_path)
    monkeypatch.setattr(audit, "DATA_PREPARATION_DOC", data_doc)
    monkeypatch.setattr(audit, "BLOCKERS_DOC", blockers_doc)
    monkeypatch.setattr(audit, "MODEL_CARD_DOC", model_card)

    exit_code = audit.main(["--root", str(scan_root), "--json"])
    captured = capsys.readouterr()
    output = json.loads(captured.out)

    assert exit_code == 1
    assert output["status"] == "INCONSISTENT"
    assert output["inventory"][0]["path"] == "development.csv"
    assert str(tmp_path) not in captured.out
