"""Synthetic-only Docker negative-access harness for ML data trust zones.

This script creates temporary sentinel files itself and mounts only those
directories into digest-pinned, unprivileged containers. It never searches for,
opens, or mounts repository datasets, source archives, or model weights.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
IMAGE = (
    "python:3.12-slim-bookworm@sha256:"
    "44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64"
)
SCHEMA_VERSION = 1
UIDS = {
    "preparation": 21001,
    "training": 21002,
    "calibration": 21003,
    "evaluator": 21004,
    "api": 21005,
    "worker": 21006,
}
ROLE_MOUNTS: dict[str, dict[str, bool]] = {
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
EXPECTED_READS = {
    "preparation": {"raw"},
    "training": {"prepared"},
    "calibration": {"prepared", "training_output", "calibration"},
    "evaluator": {"frozen_bundle", "locked_final"},
    "api": {"frozen_bundle"},
    "worker": {"frozen_bundle"},
}
EXPECTED_WRITES = {
    "preparation": {"prepared", "calibration", "locked_final"},
    "training": {"training_output"},
    "calibration": {"frozen_bundle"},
    "evaluator": set(),
    "api": set(),
    "worker": set(),
}
SENTINELS = {
    "raw": b"CREDITSHIELD_SYNTHETIC_RAW_SENTINEL_V1\n",
    "calibration": b"CREDITSHIELD_SYNTHETIC_CALIBRATION_SENTINEL_V1\n",
    "locked_final": b"CREDITSHIELD_SYNTHETIC_LOCKED_FINAL_SENTINEL_V1\n",
}
REQUIRED_NEGATIVE_CHECK_IDS = frozenset(
    {
        "all_containers_use_distinct_unprivileged_uids",
        "all_read_only_mounts_reject_writes",
        "api_cannot_read_locked_final",
        "api_cannot_read_raw",
        "training_cannot_read_raw",
        "training_cannot_read_calibration",
        "training_cannot_read_locked_final",
        "calibration_cannot_read_locked_final",
        "evaluator_can_read_only_frozen_bundle_and_locked_final",
        "evaluator_cannot_read_calibration",
        "evaluator_cannot_read_development",
        "evaluator_cannot_read_raw",
        "only_synthetic_sentinel_zones_are_mounted",
        "preparation_can_read_raw",
        "preparation_can_write_output_zones",
        "worker_cannot_read_locked_final",
        "worker_cannot_read_raw",
    }
)


class IsolationCheckFailed(RuntimeError):
    """A container ran and disproved an expected isolation property."""


_PROBE = r"""import hashlib, json, os, pathlib, sys
role = sys.argv[1]
mount_policy = json.loads(sys.argv[2])
expected = set(mount_policy)
mounts = set()
for line in pathlib.Path("/proc/self/mountinfo").read_text().splitlines():
    fields = line.split()
    mountpoint = fields[4].replace("\\040", " ")
    if mountpoint.startswith("/zones/"):
        mounts.add(mountpoint.removeprefix("/zones/"))
if mounts != expected:
    raise SystemExit("unexpected zone mounts: " + repr(sorted(mounts)))
uid = os.geteuid()
if uid != int(sys.argv[3]) or uid == 0:
    raise SystemExit("container did not run under its assigned unprivileged UID")
read_only_denied = []
for zone, read_only in mount_policy.items():
    if read_only:
        probe = pathlib.Path("/zones", zone, ".write-probe")
        try:
            probe.write_text("must be denied")
        except OSError:
            read_only_denied.append(zone)
        else:
            probe.unlink(missing_ok=True)
            raise SystemExit("read-only zone accepted a write: " + zone)
def read_zone(name):
    data = pathlib.Path("/zones", name, "sentinel.txt").read_bytes()
    return hashlib.sha256(data).hexdigest()
write_checks = []
write_hashes = {}
def write_zone(name, content, filename="probe-output.txt"):
    output = pathlib.Path("/zones", name, filename)
    output.write_text(content)
    write_checks.append(name)
    write_hashes[name] = hashlib.sha256(content.encode()).hexdigest()
read_hashes = {}
if role == "preparation":
    read_hashes["raw"] = read_zone("raw")
    write_zone("prepared", "CREDITSHIELD_SYNTHETIC_PREPARED_OUTPUT_V1\n", "sentinel.txt")
    write_zone("calibration", "CREDITSHIELD_SYNTHETIC_CALIBRATION_SENTINEL_V1\n", "sentinel.txt")
    write_zone("locked_final", "CREDITSHIELD_SYNTHETIC_LOCKED_FINAL_SENTINEL_V1\n", "sentinel.txt")
elif role == "training":
    read_hashes["prepared"] = read_zone("prepared")
    write_zone("training_output", "CREDITSHIELD_SYNTHETIC_TRAINED_CANDIDATE_V1\n")
elif role == "calibration":
    read_hashes["prepared"] = read_zone("prepared")
    training_output = pathlib.Path("/zones/training_output/probe-output.txt").read_bytes()
    read_hashes["training_output"] = hashlib.sha256(training_output).hexdigest()
    read_hashes["calibration"] = read_zone("calibration")
    write_zone("frozen_bundle", "CREDITSHIELD_SYNTHETIC_FROZEN_BUNDLE_V1\n", "sentinel.txt")
elif role == "evaluator":
    read_hashes["frozen_bundle"] = read_zone("frozen_bundle")
    read_hashes["locked_final"] = read_zone("locked_final")
elif role in ("api", "worker"):
    read_hashes["frozen_bundle"] = read_zone("frozen_bundle")
else:
    raise SystemExit("unknown isolation role")
for denied in {
    "raw", "prepared", "training_output", "calibration", "frozen_bundle", "locked_final"
} - expected:
    path = pathlib.Path("/zones", denied, "sentinel.txt")
    if path.exists():
        raise SystemExit("forbidden sentinel is visible: " + denied)
print(
    json.dumps(
        {
            "role": role,
            "uid": uid,
            "mounts": sorted(mounts),
            "read_sha256": read_hashes,
            "write_zones": sorted(write_checks),
            "write_sha256": write_hashes,
            "read_only_write_denied": sorted(read_only_denied),
            "status": "PASS",
        },
        sort_keys=True,
    )
)
"""


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _has_pinned_image_digest(repo_digests: Any, pinned_digest: str) -> bool:
    return isinstance(repo_digests, list) and any(
        isinstance(item, str) and item.endswith("@" + pinned_digest) for item in repo_digests
    )


def _run_role(
    docker: str,
    root: Path,
    role: str,
    uid: int,
    zones: dict[str, Path],
) -> dict[str, Any]:
    expected_mounts = ROLE_MOUNTS[role]
    command = _container_command(docker, role, uid, zones)
    completed = subprocess.run(
        command,
        cwd=root,
        check=False,
        capture_output=True,
        text=True,
        timeout=45,
    )
    if completed.returncode != 0:
        raise IsolationCheckFailed(
            f"{role} isolation probe failed (exit {completed.returncode}): "
            f"{completed.stderr[-2000:]}"
        )
    try:
        output_lines = completed.stdout.strip().splitlines()
        if not output_lines:
            raise ValueError("container returned empty output")
        result = json.loads(output_lines[-1])
    except (ValueError, json.JSONDecodeError) as exc:
        raise IsolationCheckFailed(f"{role} returned invalid JSON evidence") from exc
    if not isinstance(result, dict):
        raise IsolationCheckFailed(f"{role} returned a non-object evidence document")
    if result.get("status") != "PASS" or result.get("uid") != uid:
        raise IsolationCheckFailed(f"{role} returned an invalid isolation result")
    actual_mounts = result.get("mounts")
    if (
        not isinstance(actual_mounts, list)
        or any(not isinstance(zone, str) for zone in actual_mounts)
        or len(actual_mounts) != len(set(actual_mounts))
        or set(actual_mounts) != set(expected_mounts)
    ):
        raise IsolationCheckFailed(f"{role} reported an unexpected mount inventory")
    read_hashes = result.get("read_sha256")
    write_hashes = result.get("write_sha256")
    if (
        not isinstance(read_hashes, dict)
        or set(read_hashes) != EXPECTED_READS[role]
        or not isinstance(write_hashes, dict)
        or set(write_hashes) != EXPECTED_WRITES[role]
        or any(
            not isinstance(digest, str)
            or len(digest) != 64
            or any(c not in "0123456789abcdef" for c in digest)
            for digest in [*read_hashes.values(), *write_hashes.values()]
        )
    ):
        raise IsolationCheckFailed(f"{role} returned incomplete or malformed access evidence")
    read_only_denied = result.get("read_only_write_denied")
    expected_read_only_denied = {zone for zone, read_only in expected_mounts.items() if read_only}
    if (
        not isinstance(read_only_denied, list)
        or any(not isinstance(zone, str) for zone in read_only_denied)
        or len(read_only_denied) != len(set(read_only_denied))
        or set(read_only_denied) != expected_read_only_denied
    ):
        raise IsolationCheckFailed(f"{role} did not prove every read-only mount rejects writes")
    write_zones = result.get("write_zones")
    if (
        not isinstance(write_zones, list)
        or any(not isinstance(zone, str) for zone in write_zones)
        or len(write_zones) != len(set(write_zones))
        or set(write_zones) != EXPECTED_WRITES[role]
    ):
        raise IsolationCheckFailed(f"{role} did not prove the expected writable mounts")
    return {
        "uid": uid,
        "container_image": IMAGE,
        "mounts": [
            {"zone": zone, "target": f"/zones/{zone}", "read_only": read_only}
            for zone, read_only in expected_mounts.items()
            if zone in actual_mounts
        ],
        "read_sha256": read_hashes,
        "positive_read_checks": {zone: True for zone in read_hashes},
        "positive_write_checks": {zone: True for zone in write_zones},
        "write_sha256": write_hashes,
        "read_only_write_denied_checks": {zone: True for zone in read_only_denied},
        "probe_stdout_sha256": _sha256(completed.stdout.encode()),
        "status": "PASS",
    }


def _container_command(docker: str, role: str, uid: int, zones: dict[str, Path]) -> list[str]:
    expected_mounts = ROLE_MOUNTS[role]
    command = [
        docker,
        "run",
        "--rm",
        "--pull=never",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        "--pids-limit=32",
        "--user",
        f"{uid}:{uid}",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,size=1m",
        "--label",
        "creditshield.isolation.synthetic=true",
    ]
    for zone, read_only in expected_mounts.items():
        mount = f"type=bind,src={zones[zone]},dst=/zones/{zone}"
        if read_only:
            mount += ",readonly"
        command.extend(["--mount", mount])
    command.extend([IMAGE, "python", "-c", _PROBE, role, json.dumps(expected_mounts), str(uid)])
    return command


def _create_synthetic_zones(root: Path) -> tuple[dict[str, Path], dict[str, str]]:
    names = {
        "raw",
        "prepared",
        "training_output",
        "calibration",
        "frozen_bundle",
        "locked_final",
    }
    zones: dict[str, Path] = {}
    sentinel_hashes: dict[str, str] = {}
    for name in sorted(names):
        path = root / name
        writable_zones = {
            "prepared",
            "training_output",
            "calibration",
            "frozen_bundle",
            "locked_final",
        }
        path.mkdir(mode=0o777 if name in writable_zones else 0o755)
        path.chmod(0o777 if name in writable_zones else 0o755)
        zones[name] = path
        if name == "raw":
            payload = SENTINELS[name]
            (path / "sentinel.txt").write_bytes(payload)
            (path / "sentinel.txt").chmod(0o444)
            sentinel_hashes[name] = _sha256(payload)
    return zones, sentinel_hashes


def _write_json(path: Path, payload: dict[str, Any]) -> str:
    encoded = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.parent.is_symlink():
        raise OSError("evidence directory must not be a symbolic link")
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}-", dir=path.parent)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return _sha256(encoded)


def _acknowledge_docker_engine(
    evidence: dict[str, Any], *, engine_id: str, confirmation: str
) -> None:
    """Record operator acknowledgement without upgrading synthetic evidence scope."""

    if not engine_id or confirmation != engine_id:
        raise IsolationCheckFailed(
            "typed Docker engine ID did not exactly match the detected engine"
        )
    evidence["operator_confirmed_docker_engine"] = True
    evidence["target_environment_verified"] = False
    evidence["evidence_scope"] = "synthetic-test-only"
    evidence["target_environment_confirmation"] = {
        "method": "operator-acknowledged-docker-engine-id",
        "docker_engine_id": engine_id,
        "confirmed_at": datetime.now(UTC).isoformat(),
    }


def _emit_evidence(
    report: dict[str, Any], negative_checks: dict[str, Any]
) -> tuple[Path, Path, Path]:
    directory = ROOT / "artifacts" / "data-isolation"
    negative_path = directory / "negative-checks.json"
    negative_digest = _write_json(negative_path, negative_checks)
    report["negative_checks_path"] = "artifacts/data-isolation/negative-checks.json"
    report["negative_checks_sha256"] = negative_digest
    report_path = directory / "isolation-report.json"
    report_digest = _write_json(report_path, report)
    index = {
        "schema_version": SCHEMA_VERSION,
        "status": report["status"],
        "isolation_report_path": "artifacts/data-isolation/isolation-report.json",
        "isolation_report_sha256": report_digest,
        "negative_checks_path": "artifacts/data-isolation/negative-checks.json",
        "negative_checks_sha256": negative_digest,
    }
    index_bytes = (json.dumps(index, indent=2, sort_keys=True) + "\n").encode("utf-8")
    index_digest = _sha256(index_bytes)
    index_path = directory / f"evidence-index-{index_digest}.json"
    index_path.write_bytes(index_bytes)
    for stale_index in directory.glob("evidence-index-*.json"):
        if stale_index != index_path:
            stale_index.unlink()
    return report_path, negative_path, index_path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--confirm-target-environment",
        action="store_true",
        help=(
            "acknowledge the Docker engine ID used for this synthetic run; "
            "this does not verify target ACLs, trust zones or disaster recovery"
        ),
    )
    args = parser.parse_args()
    if args.confirm_target_environment and not sys.stdin.isatty():
        print(
            "--confirm-target-environment requires an interactive terminal",
            file=sys.stderr,
        )
        return 2
    docker = shutil.which("docker")
    git = shutil.which("git")
    evidence: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "profile": "synthetic-only",
        "status": "BLOCKED",
        "created_at": datetime.now(UTC).isoformat(),
        "git_sha": "UNKNOWN",
        "container_image": IMAGE,
        "container_image_digest": IMAGE.rsplit("@", maxsplit=1)[1],
        "uids": UIDS,
        "real_data_accessed": False,
        "model_weights_accessed": False,
        "target_environment_verified": False,
        "operator_confirmed_docker_engine": False,
        "evidence_scope": "synthetic-test-only",
        "roles": {},
        "sentinel_sha256": {},
        "failures": [],
    }
    if git is None:
        evidence["failures"].append("Git executable is unavailable; evidence cannot be SHA-bound")
    else:
        revision = subprocess.run(
            [git, "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=False
        )
        if revision.returncode == 0 and re.fullmatch(r"[0-9a-f]{40,64}", revision.stdout.strip()):
            evidence["git_sha"] = revision.stdout.strip()
        else:
            evidence["failures"].append("Git HEAD is unavailable or malformed")
        status = subprocess.run(
            [git, "status", "--porcelain"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if status.returncode == 0:
            evidence["working_tree_dirty"] = bool(status.stdout.strip())
        else:
            evidence["failures"].append("Git working-tree status could not be collected")
        diff = subprocess.run(
            [git, "diff", "--binary", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            check=False,
        )
        if diff.returncode == 0:
            evidence["tracked_diff_sha256"] = _sha256(diff.stdout)
        else:
            evidence["failures"].append("Git tracked diff could not be collected")
    evidence["harness_sha256"] = _sha256(Path(__file__).read_bytes())
    evidence["implementation_sha256"] = {
        relative: _sha256((ROOT / relative).read_bytes())
        for relative in (
            "scripts/init_smoke_recovery.py",
            "scripts/compose_smoke.sh",
            "src/creditshield/adapters/ops/schema.py",
            "src/creditshield/adapters/database.py",
            "Makefile",
            ".github/workflows/ci.yml",
        )
    }
    try:
        if evidence["failures"]:
            raise RuntimeError("Git evidence preflight failed")
        if docker is None:
            raise RuntimeError("Docker CLI is unavailable")
        version = subprocess.run(
            [docker, "version", "--format", "{{.Server.Version}}"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
        if version.returncode != 0 or not version.stdout.strip():
            raise RuntimeError("Docker daemon is unavailable")
        evidence["docker_server_version"] = version.stdout.strip()
        engine = subprocess.run(
            [docker, "info", "--format", "{{.ID}}"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
        if engine.returncode != 0 or not engine.stdout.strip():
            raise RuntimeError("Docker engine ID is unavailable")
        evidence["environment_id"] = engine.stdout.strip()
        if args.confirm_target_environment:
            print("Type the exact Docker engine ID to acknowledge this synthetic test target:")
            confirmation = input("Docker engine ID: ").strip()
            _acknowledge_docker_engine(
                evidence,
                engine_id=evidence["environment_id"],
                confirmation=confirmation,
            )
        inspect_command = [
            docker,
            "image",
            "inspect",
            IMAGE,
            "--format",
            "{{json .RepoDigests}}",
        ]
        pinned_digest = IMAGE.rsplit("@", maxsplit=1)[1]
        inspected = subprocess.run(
            inspect_command,
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
        repo_digests = json.loads(inspected.stdout) if inspected.returncode == 0 else []
        if not _has_pinned_image_digest(repo_digests, pinned_digest):
            pulled = subprocess.run(
                [docker, "pull", IMAGE],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
                timeout=180,
            )
            if pulled.returncode != 0:
                raise RuntimeError("could not pull the digest-pinned isolation image")
            inspected = subprocess.run(
                inspect_command,
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
                timeout=15,
            )
            repo_digests = json.loads(inspected.stdout) if inspected.returncode == 0 else []
        if not _has_pinned_image_digest(repo_digests, pinned_digest):
            raise IsolationCheckFailed(
                "Docker image digest does not match the pinned isolation image"
            )
        evidence["image_inspect_sha256"] = _sha256(inspected.stdout.encode())
        with tempfile.TemporaryDirectory(prefix="creditshield-synthetic-isolation-") as temporary:
            zones, sentinel_hashes = _create_synthetic_zones(Path(temporary))
            evidence["sentinel_sha256"] = sentinel_hashes
            for role, uid in UIDS.items():
                evidence["roles"][role] = _run_role(docker, ROOT, role, uid, zones)
                if role == "preparation":
                    evidence["sentinel_sha256"].update(evidence["roles"][role]["write_sha256"])
        evidence["status"] = "PASS"
    except IsolationCheckFailed as exc:
        evidence["status"] = "FAIL"
        evidence["failures"].append(str(exc))
    except (OSError, RuntimeError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        evidence["failures"].append(str(exc))
    role_mounts = {
        role: {mount["zone"] for mount in result.get("mounts", [])}
        for role, result in evidence["roles"].items()
    }
    negative_checks = {
        "schema_version": SCHEMA_VERSION,
        "status": evidence["status"],
        "environment_id": evidence.get("environment_id", "UNAVAILABLE"),
        "profile": "synthetic-only",
        "git_sha": evidence["git_sha"],
        "checks": {
            "training_cannot_read_raw": role_mounts.get("training", set()).isdisjoint({"raw"}),
            "training_cannot_read_calibration": role_mounts.get("training", set()).isdisjoint(
                {"calibration"}
            ),
            "training_cannot_read_locked_final": role_mounts.get("training", set()).isdisjoint(
                {"locked_final"}
            ),
            "calibration_cannot_read_locked_final": "locked_final"
            not in role_mounts.get("calibration", set()),
            "evaluator_can_read_only_frozen_bundle_and_locked_final": role_mounts.get(
                "evaluator", set()
            )
            == {"frozen_bundle", "locked_final"},
            "evaluator_cannot_read_raw": "raw" not in role_mounts.get("evaluator", set()),
            "evaluator_cannot_read_development": "prepared"
            not in role_mounts.get("evaluator", set()),
            "evaluator_cannot_read_calibration": "calibration"
            not in role_mounts.get("evaluator", set()),
            "api_cannot_read_raw": "raw" not in role_mounts.get("api", set()),
            "api_cannot_read_locked_final": "locked_final" not in role_mounts.get("api", set()),
            "worker_cannot_read_raw": "raw" not in role_mounts.get("worker", set()),
            "worker_cannot_read_locked_final": "locked_final"
            not in role_mounts.get("worker", set()),
            "preparation_can_read_raw": bool(
                evidence.get("roles", {})
                .get("preparation", {})
                .get("positive_read_checks", {})
                .get("raw")
            ),
            "preparation_can_write_output_zones": bool(
                evidence.get("roles", {})
                .get("preparation", {})
                .get("positive_write_checks", {})
                .get("prepared")
            )
            and all(
                evidence.get("roles", {})
                .get("preparation", {})
                .get("positive_write_checks", {})
                .get(zone)
                for zone in ("calibration", "locked_final")
            ),
            "all_containers_use_distinct_unprivileged_uids": len(
                {role.get("uid") for role in evidence["roles"].values()}
            )
            == len(UIDS)
            and all(role.get("uid", 0) > 10000 for role in evidence["roles"].values()),
            "only_synthetic_sentinel_zones_are_mounted": all(
                set(mount["zone"] for mount in role.get("mounts", []))
                == set(ROLE_MOUNTS[role_name])
                for role_name, role in evidence["roles"].items()
            )
            and len(evidence["roles"]) == len(UIDS),
            "all_read_only_mounts_reject_writes": all(
                set(role.get("read_only_write_denied_checks", {}))
                == {mount["zone"] for mount in role.get("mounts", []) if mount["read_only"]}
                for role in evidence["roles"].values()
            )
            and len(evidence["roles"]) == len(UIDS),
        },
    }
    if set(negative_checks["checks"]) != REQUIRED_NEGATIVE_CHECK_IDS:
        evidence["status"] = "FAIL"
        negative_checks["status"] = "FAIL"
        evidence["failures"].append("negative-check identifiers differ from the strict schema")
    if evidence["status"] == "PASS" and not all(negative_checks["checks"].values()):
        evidence["status"] = "FAIL"
        negative_checks["status"] = "FAIL"
        evidence["failures"].append("one or more explicit isolation checks did not pass")
    report_path, negative_path, index_path = _emit_evidence(evidence, negative_checks)
    print(f"isolation_status={evidence['status']}")
    print(f"evidence={report_path.relative_to(ROOT)}")
    print(f"negative_checks={negative_path.relative_to(ROOT)}")
    print(f"evidence_index={index_path.relative_to(ROOT)}")
    for failure in evidence["failures"]:
        print(f"BLOCKED: {failure}", file=sys.stderr)
    return 0 if evidence["status"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
