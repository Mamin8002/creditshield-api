"""Fail-closed local supply-chain preflight and optional scanner/SBOM execution."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = ROOT / "artifacts"
TRIVY_IMAGE = (
    "aquasec/trivy@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36"
)
SYFT_IMAGE = "anchore/syft@sha256:e97e20b6e6d1699c60296b66ab337941724f9bd06ac279d893eda89601fc4b2a"
TRIVY_VERSION = "0.77.0"
SYFT_VERSION = "1.57.2"

SKIP_DIRS = (
    "datasets",
    "data",
    "models",
    "checkpoints",
    "artifacts",
    ".git",
    ".venv",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "__pycache__",
    "build",
    "dist",
    "logs",
    "tmp",
)
SKIP_FILE_GLOBS = (
    "*.zip",
    "**/*.zip",
    "*.csv",
    "**/*.csv",
    "*.parquet",
    "**/*.parquet",
    "*.xls",
    "**/*.xls",
    "*.xlsx",
    "**/*.xlsx",
    "*.xlsm",
    "**/*.xlsm",
    "*.ods",
    "**/*.ods",
    "*.gguf",
    "**/*.gguf",
    "*.safetensors",
    "**/*.safetensors",
    "*.onnx",
    "**/*.onnx",
    "*.h5",
    "**/*.h5",
    "*.keras",
    "**/*.keras",
    "*.ckpt",
    "**/*.ckpt",
    "*.bin",
    "**/*.bin",
    "*.pt",
    "**/*.pt",
    "*.pth",
    "**/*.pth",
    "*.pkl",
    "**/*.pkl",
    "*.pickle",
    "**/*.pickle",
    "*.joblib",
    "**/*.joblib",
)


def _run(command: list[str]) -> int:
    print(f"RUN: {' '.join(command)}")
    # Scanner output may contain matched credential material. Reports are
    # written to private files and reduced to aggregate metadata below.
    try:
        return subprocess.run(
            command,
            cwd=ROOT,
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ).returncode
    except OSError:
        return 127


def _write_json_report(path: Path, payload: dict[str, object]) -> None:
    """Atomically replace a report without following a pre-existing symlink."""

    path.parent.mkdir(parents=True, exist_ok=True)
    if path.parent.is_symlink() or not path.parent.is_dir():
        raise OSError("report parent must be a real directory")
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}-", dir=path.parent)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, indent=2, sort_keys=True)
            stream.write("\n")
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


def _capture(command: list[str]) -> tuple[int, str]:
    try:
        result = subprocess.run(
            command,
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError as exc:
        return 127, f"{type(exc).__name__}: {exc}"
    return result.returncode, result.stdout + result.stderr


def _scanner_command(
    executable: str,
    image: str,
    version_command: list[str],
    expected_version: str,
    local_scan_args: list[str],
    container_scan_args: list[str],
    *,
    mount_artifacts: bool = False,
    temporary_dir: Path | None = None,
    cache_dir: Path | None = None,
) -> tuple[list[str] | None, str | None]:
    """Use an exactly versioned local scanner or a digest-pinned official image."""
    if shutil.which(executable) is not None:
        code, output = _capture([executable, *version_command])
        if code == 0 and expected_version in output:
            return [executable, *local_scan_args], expected_version
        print(
            f"INFO: local {executable} does not match pinned {expected_version}; "
            "using the digest-pinned container image"
        )

    if shutil.which("docker") is None:
        return None, None

    command = [
        "docker",
        "run",
        "--rm",
        "--volume",
        f"{ROOT}:/workspace:ro",
    ]
    if executable == "trivy":
        # A top-level bind mount is writable by the non-root scanner UID; /root
        # is intentionally inaccessible in this container profile.
        if cache_dir is None or cache_dir.is_symlink() or not cache_dir.is_dir():
            return None, None
        if temporary_dir is None or temporary_dir.is_symlink() or not temporary_dir.is_dir():
            return None, None
        command.extend(
            [
                "--env",
                "TRIVY_CACHE_DIR=/trivy-cache",
                "--volume",
                f"{cache_dir}:/trivy-cache:rw",
                "--env",
                "TMPDIR=/trivy-tmp",
                "--volume",
                f"{temporary_dir}:/trivy-tmp:rw",
            ]
        )
    if mount_artifacts:
        ARTIFACTS.mkdir(parents=True, exist_ok=True)
        command.extend(
            [
                "--user",
                f"{os.getuid()}:{os.getgid()}",
                "--env",
                "HOME=/tmp",
                "--tmpfs",
                f"/tmp:rw,noexec,nosuid,size=32m,uid={os.getuid()},gid={os.getgid()},mode=0700",
            ]
        )
        command.extend(["--volume", f"{ARTIFACTS}:/artifacts:rw"])
    command.extend([image, *container_scan_args])
    return command, expected_version


def _read_trivy_summary(path: Path) -> dict[str, object]:
    """Return a parseable, secret-safe summary of a Trivy JSON report."""

    if path.is_symlink() or not path.is_file():
        raise ValueError("Trivy report file is missing or is not a regular file")
    try:
        content = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Trivy report file is unreadable or malformed") from exc
    if not content.strip():
        raise ValueError("Trivy report file is empty")
    try:
        document = json.loads(content)
    except json.JSONDecodeError as exc:
        raise ValueError("Trivy report file does not contain valid JSON") from exc
    if (
        not isinstance(document, dict)
        or type(document.get("SchemaVersion")) is not int
        or document["SchemaVersion"] < 2
        or "Results" not in document
    ):
        raise ValueError("Trivy report header is invalid")
    results = document.get("Results")
    if results is not None and not isinstance(results, list):
        raise ValueError("Trivy report results are invalid")

    categories = {
        "Vulnerabilities": "vulnerabilities",
        "Misconfigurations": "misconfigurations",
        "Secrets": "secrets",
        "Licenses": "licenses",
    }
    counts: dict[str, dict[str, int]] = {name: {} for name in categories.values()}
    total = 0
    for result in results or []:
        if not isinstance(result, dict):
            raise ValueError("Trivy report contains an invalid result")
        for field, category in categories.items():
            findings = result.get(field, [])
            if findings is None:
                findings = []
            if not isinstance(findings, list):
                raise ValueError("Trivy report contains an invalid finding collection")
            for finding in findings:
                if not isinstance(finding, dict):
                    raise ValueError("Trivy report contains an invalid finding")
                severity = finding.get("Severity", "UNKNOWN")
                if not isinstance(severity, str):
                    severity = "UNKNOWN"
                severity = severity.upper()
                if severity not in {
                    "UNKNOWN",
                    "LOW",
                    "MEDIUM",
                    "HIGH",
                    "CRITICAL",
                    "NEGLIGIBLE",
                }:
                    severity = "UNKNOWN"
                counts[category][severity] = counts[category].get(severity, 0) + 1
                total += 1
    return {
        "schema_version": document["SchemaVersion"],
        "total_findings": total,
        "findings_by_category_and_severity": counts,
    }


def _read_sbom_metadata(path: Path) -> dict[str, object]:
    """Validate the generated CycloneDX document without copying package data."""

    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Syft did not produce a valid JSON SBOM") from exc
    if (
        not isinstance(document, dict)
        or document.get("bomFormat") != "CycloneDX"
        or not isinstance(document.get("specVersion"), str)
        or re.fullmatch(r"\d+\.\d+", document["specVersion"]) is None
        or not isinstance(document.get("components"), list)
        or not document["components"]
        or any(
            not isinstance(component, dict)
            or not isinstance(component.get("name"), str)
            or not component["name"]
            for component in document["components"]
        )
    ):
        raise ValueError("Syft output is not a non-empty CycloneDX SBOM")
    return {
        "format": "CycloneDX",
        "spec_version": document["specVersion"],
        "component_count": len(document["components"]),
    }


def main() -> int:
    failures: list[str] = []
    report: dict[str, object] = {
        "schema_version": 1,
        "git_sha": "UNKNOWN",
        "trivy_image": TRIVY_IMAGE,
        "syft_image": SYFT_IMAGE,
        "status": "BLOCKED",
        "failures": failures,
    }
    sha_code, sha_output = _capture(["git", "rev-parse", "HEAD"])
    revision = sha_output.strip()
    if sha_code == 0 and re.fullmatch(r"[0-9a-f]{40,64}", revision):
        report["git_sha"] = revision
    else:
        failures.append("security evidence could not be bound to a valid Git commit SHA")

    try:
        compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    except OSError:
        failures.append("Compose or Dockerfile security input is unavailable")
        compose = ""
        dockerfile = ""
    images = re.findall(r"^\s+image:\s*([^\s]+)", compose, re.MULTILINE)
    if not images or any("@sha256:" not in image for image in images):
        failures.append("all Compose images must be pinned by sha256 digest")
    else:
        print(f"PASS: {len(images)} Compose image reference(s) pinned by digest")

    base_images = re.findall(r"^FROM\s+(?:--platform=\S+\s+)?([^\s]+)", dockerfile, re.MULTILINE)
    if not base_images or any("@sha256:" not in image for image in base_images):
        failures.append("all Dockerfile base images must be pinned by sha256 digest")
    else:
        print(f"PASS: {len(base_images)} Dockerfile base image reference(s) pinned by digest")

    lock = ROOT / "uv.lock"
    if not lock.is_file():
        failures.append("uv.lock is missing")
    elif shutil.which("uv") is None:
        failures.append("uv is unavailable; lock consistency was not checked")
    elif _run(["uv", "lock", "--check"]) != 0:
        failures.append("uv.lock is stale or invalid")
    else:
        print("PASS: uv.lock is current")

    if ARTIFACTS.is_symlink() or (ARTIFACTS.exists() and not ARTIFACTS.is_dir()):
        failures.append("security artifact directory must be a real directory")
        report["status"] = "FAIL"
        _write_json_report(ROOT / "security-check.json", report)
        print("BLOCKED: security artifact directory must be a real directory", file=sys.stderr)
        return 2
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    if not ARTIFACTS.is_dir():
        failures.append("security artifact directory must be a real directory")
        report["status"] = "FAIL"
        _write_json_report(ROOT / "security-check.json", report)
        print("BLOCKED: security artifact directory must be a real directory", file=sys.stderr)
        return 2

    sbom_path = ARTIFACTS / "sbom.cyclonedx.json"
    sbom_path_safe = True
    if sbom_path.exists() or sbom_path.is_symlink():
        sbom_path.lstat()
        if not sbom_path.is_file() or sbom_path.is_symlink():
            failures.append("existing SBOM path is not a regular file")
            sbom_path_safe = False
        else:
            sbom_path.unlink()
    with tempfile.NamedTemporaryFile(
        prefix=".trivy-report-", suffix=".json", dir=ARTIFACTS, delete=False
    ) as temporary_report:
        trivy_report_path = Path(temporary_report.name)

    trivy_args = [
        "fs",
        "--scanners",
        "vuln,misconfig,secret,license",
        "--exit-code",
        "1",
        "--format",
        "json",
    ]
    for directory in SKIP_DIRS:
        trivy_args.extend(["--skip-dirs", directory])
    for pattern in SKIP_FILE_GLOBS:
        trivy_args.extend(["--skip-files", pattern])
    trivy_container_args = [
        *trivy_args,
        "--output",
        f"/artifacts/{trivy_report_path.name}",
        "/workspace",
    ]
    trivy_local_args = [*trivy_args, "--output", str(trivy_report_path), "."]
    try:
        # The vulnerability DB archive is much larger than the 32 MiB /tmp
        # tmpfs below. Keep transient downloads on an ephemeral disk-backed mount.
        # Never reuse artifacts/trivy-cache: it may contain root-owned files from
        # an earlier container run. A private per-run cache is owned by this UID
        # and remains disk-backed, as does TMPDIR for the large DB archive.
        with (
            tempfile.TemporaryDirectory(prefix="trivy-tmp-", dir=ARTIFACTS) as temporary,
            tempfile.TemporaryDirectory(prefix="trivy-cache-", dir=ARTIFACTS) as cache,
        ):
            temporary_path = Path(temporary)
            cache_path = Path(cache)
            temporary_path.chmod(0o700)
            cache_path.chmod(0o700)
            trivy_command, trivy_version = _scanner_command(
                "trivy",
                TRIVY_IMAGE,
                ["--version"],
                TRIVY_VERSION,
                trivy_local_args,
                trivy_container_args,
                mount_artifacts=True,
                temporary_dir=temporary_path,
                cache_dir=cache_path,
            )
            if trivy_command is None:
                failures.append("Trivy unavailable: install the pinned binary or Docker")
            else:
                trivy_code = _run(trivy_command)
                report["trivy_exit_code"] = trivy_code
                try:
                    trivy_summary = _read_trivy_summary(trivy_report_path)
                    report["trivy_report"] = trivy_summary
                    if trivy_summary["total_findings"] != 0:
                        failures.append("Trivy found unresolved vulnerabilities or policy findings")
                    if trivy_code != 0:
                        failures.append("Trivy scanner did not complete successfully")
                    if trivy_code == 0 and trivy_summary["total_findings"] == 0:
                        report["trivy_version"] = trivy_version
                        print("PASS: Trivy JSON report parsed with zero findings")
                except ValueError as exc:
                    failures.append(str(exc))
    except OSError:
        failures.append("Trivy temporary workspace could not be created")
    finally:
        trivy_report_path.unlink(missing_ok=True)

    syft_container_args = ["scan", "dir:/workspace"]
    syft_local_args = ["scan", "."]
    for directory in SKIP_DIRS:
        pattern = f"./{directory}/**"
        syft_container_args.extend(["--exclude", pattern])
        syft_local_args.extend(["--exclude", pattern])
    for pattern in SKIP_FILE_GLOBS:
        normalized = f"./{pattern}" if pattern.startswith("*.") else pattern
        syft_container_args.extend(["--exclude", normalized])
        syft_local_args.extend(["--exclude", normalized])
    syft_container_args.extend(
        [
            "--source-name",
            "creditshield-core-api",
            "--source-version",
            "0.1.0",
            "-o",
            "cyclonedx-json=/artifacts/sbom.cyclonedx.json",
        ]
    )
    syft_local_args.extend(
        [
            "--source-name",
            "creditshield-core-api",
            "--source-version",
            "0.1.0",
            "-o",
            f"cyclonedx-json={sbom_path}",
        ]
    )
    if sbom_path_safe:
        syft_command, syft_version = _scanner_command(
            "syft",
            SYFT_IMAGE,
            ["version"],
            SYFT_VERSION,
            syft_local_args,
            syft_container_args,
            mount_artifacts=True,
        )
        if syft_command is None:
            failures.append("Syft unavailable: install the pinned binary or Docker")
        elif _run(syft_command) != 0:
            failures.append("Syft SBOM generation failed")
        else:
            try:
                if (
                    not sbom_path.is_file()
                    or sbom_path.is_symlink()
                    or sbom_path.stat().st_size == 0
                ):
                    raise ValueError("Syft did not produce a non-empty regular SBOM file")
                report["sbom"] = _read_sbom_metadata(sbom_path)
                report["syft_version"] = syft_version
                report["sbom_path"] = "artifacts/sbom.cyclonedx.json"
                report["sbom_sha256"] = hashlib.sha256(sbom_path.read_bytes()).hexdigest()
            except ValueError as exc:
                failures.append(str(exc))
    report["excluded_directories"] = list(SKIP_DIRS)
    report["excluded_file_patterns"] = list(SKIP_FILE_GLOBS)

    report["status"] = "FAIL" if failures else "PASS"
    report_path = ARTIFACTS / "security-check.json"
    _write_json_report(report_path, report)

    if failures:
        for failure in failures:
            print(f"BLOCKED: {failure}", file=sys.stderr)
        return 2
    print("PASS: pinned supply-chain preflight, scan and SBOM completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
