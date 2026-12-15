import importlib.util
import io
import json
import subprocess
from pathlib import Path

import pytest

from creditshield.adapters.datasets import preregistration

MODULE_PATH = Path(__file__).resolve().parents[2] / "scripts" / "check_data_isolation.py"
SPEC = importlib.util.spec_from_file_location("creditshield_data_isolation", MODULE_PATH)
assert SPEC is not None and SPEC.loader is not None
isolation = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(isolation)


def test_isolation_roles_have_distinct_unprivileged_uids_and_exact_mounts() -> None:
    assert len(set(isolation.UIDS.values())) == len(isolation.UIDS)
    assert all(uid > 10000 for uid in isolation.UIDS.values())
    assert isolation.ROLE_MOUNTS["preparation"] == {
        "raw": True,
        "prepared": False,
        "calibration": False,
        "locked_final": False,
    }
    assert isolation.ROLE_MOUNTS["training"] == {
        "prepared": True,
        "training_output": False,
    }
    assert isolation.ROLE_MOUNTS["evaluator"] == {
        "frozen_bundle": True,
        "locked_final": True,
    }
    assert isolation.ROLE_MOUNTS["preparation"]["prepared"] is False
    assert isolation.ROLE_MOUNTS["preparation"]["calibration"] is False
    assert isolation.ROLE_MOUNTS["preparation"]["locked_final"] is False
    for role in ("api", "worker"):
        assert "raw" not in isolation.ROLE_MOUNTS[role]
        assert "locked_final" not in isolation.ROLE_MOUNTS[role]


def test_harness_and_validator_share_exact_negative_check_ids() -> None:
    assert len(isolation.REQUIRED_NEGATIVE_CHECK_IDS) == 17
    assert isolation.REQUIRED_NEGATIVE_CHECK_IDS == preregistration._REQUIRED_NEGATIVE_CHECKS
    assert "calibration_cannot_read_locked_final" in isolation.REQUIRED_NEGATIVE_CHECK_IDS


def test_embedded_container_probe_is_valid_python() -> None:
    compile(isolation._PROBE, "<creditshield-isolation-probe>", "exec")


def test_target_environment_confirmation_requires_deliberate_interactive_flag(
    monkeypatch, capsys
) -> None:
    monkeypatch.setattr(
        isolation.sys,
        "argv",
        ["check_data_isolation.py", "--confirm-target-environment"],
    )
    monkeypatch.setattr(isolation.sys, "stdin", io.StringIO(""))

    assert isolation.main() == 2
    assert "requires an interactive terminal" in capsys.readouterr().err


def test_docker_engine_acknowledgement_never_claims_target_environment_proof() -> None:
    evidence = {
        "target_environment_verified": False,
        "operator_confirmed_docker_engine": False,
        "evidence_scope": "synthetic-test-only",
    }
    isolation._acknowledge_docker_engine(
        evidence, engine_id="docker-engine-test-1", confirmation="docker-engine-test-1"
    )
    assert evidence["operator_confirmed_docker_engine"] is True
    assert evidence["target_environment_verified"] is False
    assert evidence["evidence_scope"] == "synthetic-test-only"

    with pytest.raises(isolation.IsolationCheckFailed):
        isolation._acknowledge_docker_engine(
            evidence, engine_id="docker-engine-test-1", confirmation="another-engine"
        )


def test_pinned_isolation_image_is_reused_only_when_the_digest_matches() -> None:
    digest = "sha256:" + "a" * 64
    assert isolation._has_pinned_image_digest([f"python@{digest}"], digest)
    assert not isolation._has_pinned_image_digest([f"python@sha256:{'b' * 64}"], digest)
    assert not isolation._has_pinned_image_digest("python", digest)


def test_isolation_report_uses_observed_mounts_and_requires_complete_access_evidence(
    monkeypatch, tmp_path: Path
) -> None:
    expected = isolation.ROLE_MOUNTS["training"]
    zones = {name: tmp_path / name for name in expected}
    payload = {
        "status": "PASS",
        "uid": isolation.UIDS["training"],
        "mounts": sorted(expected),
        "read_sha256": {"prepared": "a" * 64},
        "write_zones": ["training_output"],
        "write_sha256": {"training_output": "b" * 64},
        "read_only_write_denied": ["prepared"],
    }
    monkeypatch.setattr(
        isolation.subprocess,
        "run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess(
            args=["docker"], returncode=0, stdout=json.dumps(payload), stderr=""
        ),
    )
    result = isolation._run_role("docker", tmp_path, "training", isolation.UIDS["training"], zones)
    assert {mount["zone"] for mount in result["mounts"]} == set(expected)
    assert result["positive_read_checks"] == {"prepared": True}
    assert result["positive_write_checks"] == {"training_output": True}

    payload["mounts"] = ["prepared"]
    monkeypatch.setattr(
        isolation.subprocess,
        "run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess(
            args=["docker"], returncode=0, stdout=json.dumps(payload), stderr=""
        ),
    )
    with pytest.raises(isolation.IsolationCheckFailed, match="mount inventory"):
        isolation._run_role("docker", tmp_path, "training", isolation.UIDS["training"], zones)


def test_docker_command_uses_digest_image_unprivileged_uid_and_only_role_mounts(
    tmp_path: Path,
) -> None:
    zones = {name: tmp_path / name for name in isolation.SENTINELS}
    zones.update(
        {
            "prepared": tmp_path / "prepared",
            "training_output": tmp_path / "training_output",
            "frozen_bundle": tmp_path / "frozen_bundle",
        }
    )
    command = isolation._container_command("docker", "training", 21002, zones)
    assert isolation.IMAGE in command
    assert "--network=none" in command
    assert "--read-only" in command
    assert "--cap-drop=ALL" in command
    assert "--security-opt=no-new-privileges:true" in command
    assert command[command.index("--user") + 1] == "21002:21002"
    mounts = [command[index + 1] for index, item in enumerate(command[:-1]) if item == "--mount"]
    assert len(mounts) == 2
    assert all(
        "raw" not in mount and "calibration" not in mount and "locked_final" not in mount
        for mount in mounts
    )
    assert any("dst=/zones/prepared,readonly" in mount for mount in mounts)
    assert any(
        "dst=/zones/training_output" in mount and "readonly" not in mount for mount in mounts
    )


def test_synthetic_zones_contain_only_sentinel_payloads(tmp_path: Path) -> None:
    zones, hashes = isolation._create_synthetic_zones(tmp_path)
    assert set(zones) == {
        "raw",
        "prepared",
        "training_output",
        "calibration",
        "frozen_bundle",
        "locked_final",
    }
    assert set(hashes) == {"raw"}
    assert (zones["raw"] / "sentinel.txt").read_bytes() == isolation.SENTINELS["raw"]
    assert not (zones["calibration"] / "sentinel.txt").exists()
    assert not (zones["locked_final"] / "sentinel.txt").exists()


def test_evidence_index_binds_hashes_of_exact_report_and_negative_check_files(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(isolation, "ROOT", tmp_path)
    report = {"profile": "SYNTHETIC_ONLY", "status": "PASS", "git_sha": "abc"}
    checks = {"status": "PASS", "checks": {"training_cannot_read_raw": True}}
    report_path, checks_path, index_path = isolation._emit_evidence(report, checks)
    index = json.loads(index_path.read_text(encoding="utf-8"))
    assert index["isolation_report_sha256"] == isolation._sha256(report_path.read_bytes())
    assert index["negative_checks_sha256"] == isolation._sha256(checks_path.read_bytes())
    assert index_path.stem == f"evidence-index-{isolation._sha256(index_path.read_bytes())}"
