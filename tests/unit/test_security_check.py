import importlib.util
import json
from pathlib import Path

import pytest

MODULE_PATH = Path(__file__).resolve().parents[2] / "scripts" / "security_check.py"
SPEC = importlib.util.spec_from_file_location("creditshield_security_check", MODULE_PATH)
assert SPEC is not None and SPEC.loader is not None
security_check = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(security_check)


def test_security_check_excludes_restricted_dataset_payloads(monkeypatch, tmp_path) -> None:
    (tmp_path / "compose.yaml").write_text(
        "services:\n  db:\n    image: postgres:17@sha256:abc123\n", encoding="utf-8"
    )
    (tmp_path / "Dockerfile").write_text(
        "FROM python:3.12@sha256:def456 AS runtime\n", encoding="utf-8"
    )
    (tmp_path / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    commands: list[list[str]] = []

    def run(command: list[str]) -> int:
        commands.append(command)
        if command[0] == "trivy":
            output = Path(command[command.index("--output") + 1])
            output.write_text('{"SchemaVersion":2,"Results":[]}', encoding="utf-8")
        if command[0] == "syft":
            output = next(item for item in command if item.startswith("cyclonedx-json="))
            Path(output.split("=", 1)[1]).write_text(
                '{"bomFormat":"CycloneDX","specVersion":"1.6",'
                '"components":[{"name":"creditshield","version":"0.1.0"}]}',
                encoding="utf-8",
            )
        return 0

    monkeypatch.setattr(security_check, "ROOT", tmp_path)
    monkeypatch.setattr(security_check, "ARTIFACTS", tmp_path / "artifacts")
    monkeypatch.setattr(security_check.shutil, "which", lambda _name: "/usr/bin/tool")

    def capture(command: list[str]) -> tuple[int, str]:
        if command[0] == "git":
            return 0, "a" * 40
        return 0, "Version: 0.77.0" if command[0] == "trivy" else "Version: 1.57.2"

    monkeypatch.setattr(security_check, "_capture", capture)
    monkeypatch.setattr(security_check, "_run", run)
    assert security_check.main() == 0
    trivy = next(command for command in commands if command[0] == "trivy")
    syft = next(command for command in commands if command[0] == "syft")
    assert "*.zip" in trivy
    assert "**/*.zip" in trivy
    assert "*.xlsx" in trivy
    assert "*.parquet" in trivy
    assert "*.safetensors" in trivy
    assert "--format" in trivy and trivy[trivy.index("--format") + 1] == "json"
    assert "--output" in trivy
    assert "datasets" in trivy
    assert ".git" in trivy
    assert ".venv" in trivy
    assert "./datasets/**" in syft
    assert "**/*.zip" in syft
    assert "**/*.xlsx" in syft
    assert "**/*.parquet" in syft
    assert "--source-name" in syft
    assert "creditshield-core-api" in syft
    report = (tmp_path / "artifacts" / "security-check.json").read_text(encoding="utf-8")
    assert '"status": "PASS"' in report
    parsed = json.loads(report)
    assert parsed["trivy_report"]["total_findings"] == 0
    assert parsed["sbom"]["format"] == "CycloneDX"
    assert not list((tmp_path / "artifacts").glob(".trivy-report-*.json"))


def test_security_check_fails_and_redacts_secrets_from_trivy_findings(
    monkeypatch, tmp_path
) -> None:
    (tmp_path / "compose.yaml").write_text(
        "services:\n  db:\n    image: postgres:17@sha256:abc123\n", encoding="utf-8"
    )
    (tmp_path / "Dockerfile").write_text(
        "FROM python:3.12@sha256:def456 AS runtime\n", encoding="utf-8"
    )
    (tmp_path / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    raw_secret = "synthetic-secret-must-not-appear-in-artifacts-or-console"

    def run(command: list[str]) -> int:
        if command[0] == "trivy":
            output = Path(command[command.index("--output") + 1])
            output.write_text(
                json.dumps(
                    {
                        "SchemaVersion": 2,
                        "Results": [
                            {
                                "Target": "src/example.py",
                                "Secrets": [
                                    {
                                        "Severity": "CRITICAL",
                                        "RuleID": "generic-secret",
                                        "Match": raw_secret,
                                    }
                                ],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            return 1
        if command[0] == "syft":
            output = next(item for item in command if item.startswith("cyclonedx-json="))
            Path(output.split("=", 1)[1]).write_text(
                '{"bomFormat":"CycloneDX","specVersion":"1.6",'
                '"components":[{"name":"creditshield","version":"0.1.0"}]}',
                encoding="utf-8",
            )
        return 0

    monkeypatch.setattr(security_check, "ROOT", tmp_path)
    monkeypatch.setattr(security_check, "ARTIFACTS", tmp_path / "artifacts")
    monkeypatch.setattr(security_check.shutil, "which", lambda _name: "/usr/bin/tool")

    def capture(command: list[str]) -> tuple[int, str]:
        if command[0] == "git":
            return 0, "a" * 40
        return 0, "Version: 0.77.0" if command[0] == "trivy" else "Version: 1.57.2"

    monkeypatch.setattr(security_check, "_capture", capture)
    monkeypatch.setattr(security_check, "_run", run)
    assert security_check.main() == 2
    report = (tmp_path / "artifacts" / "security-check.json").read_text(encoding="utf-8")
    assert raw_secret not in report
    assert "CRITICAL" in report
    assert '"total_findings": 1' in report
    assert not list((tmp_path / "artifacts").glob(".trivy-report-*.json"))


def test_security_check_fails_when_syft_does_not_emit_a_valid_cyclonedx_sbom(
    monkeypatch, tmp_path
) -> None:
    (tmp_path / "compose.yaml").write_text(
        "services:\n  db:\n    image: postgres:17@sha256:abc123\n", encoding="utf-8"
    )
    (tmp_path / "Dockerfile").write_text(
        "FROM python:3.12@sha256:def456 AS runtime\n", encoding="utf-8"
    )
    (tmp_path / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    commands: list[list[str]] = []

    def run(command: list[str]) -> int:
        commands.append(command)
        if command[0] == "trivy":
            Path(command[command.index("--output") + 1]).write_text(
                '{"SchemaVersion":2,"Results":[]}', encoding="utf-8"
            )
        elif command[0] == "syft":
            output = next(item for item in command if item.startswith("cyclonedx-json="))
            Path(output.split("=", 1)[1]).write_text('{"bomFormat":"SPDX"}', encoding="utf-8")
        return 0

    monkeypatch.setattr(security_check, "ROOT", tmp_path)
    monkeypatch.setattr(security_check, "ARTIFACTS", tmp_path / "artifacts")
    monkeypatch.setattr(security_check.shutil, "which", lambda _name: "/usr/bin/tool")
    monkeypatch.setattr(
        security_check,
        "_capture",
        lambda command: (0, "a" * 40 if command[0] == "git" else "Version: 1.57.2"),
    )
    monkeypatch.setattr(security_check, "_run", run)
    assert security_check.main() == 2
    report = json.loads(
        (tmp_path / "artifacts" / "security-check.json").read_text(encoding="utf-8")
    )
    assert report["status"] == "FAIL"
    assert any("CycloneDX" in failure for failure in report["failures"])


def test_security_check_never_follows_existing_sbom_symlink(monkeypatch, tmp_path) -> None:
    (tmp_path / "compose.yaml").write_text(
        "services:\n  db:\n    image: postgres:17@sha256:abc123\n", encoding="utf-8"
    )
    (tmp_path / "Dockerfile").write_text(
        "FROM python:3.12@sha256:def456 AS runtime\n", encoding="utf-8"
    )
    (tmp_path / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    outside = tmp_path / "outside.json"
    outside.write_text('{"preserve":true}', encoding="utf-8")
    (artifacts / "sbom.cyclonedx.json").symlink_to(outside)
    commands: list[list[str]] = []

    def run(command: list[str]) -> int:
        commands.append(command)
        if command[0] == "trivy":
            Path(command[command.index("--output") + 1]).write_text(
                '{"SchemaVersion":2,"Results":[]}', encoding="utf-8"
            )
        return 0

    monkeypatch.setattr(security_check, "ROOT", tmp_path)
    monkeypatch.setattr(security_check, "ARTIFACTS", artifacts)
    monkeypatch.setattr(security_check.shutil, "which", lambda _name: "/usr/bin/tool")
    monkeypatch.setattr(
        security_check,
        "_capture",
        lambda command: (0, "a" * 40 if command[0] == "git" else "Version: 0.77.0"),
    )
    monkeypatch.setattr(security_check, "_run", run)
    assert security_check.main() == 2
    assert not any(command[0] == "syft" for command in commands)
    assert outside.read_text(encoding="utf-8") == '{"preserve":true}'
    assert (artifacts / "sbom.cyclonedx.json").is_symlink()


def test_trivy_summary_rejects_missing_empty_malformed_and_non_object_reports(tmp_path) -> None:
    report = tmp_path / "trivy.json"
    with pytest.raises(ValueError, match="missing"):
        security_check._read_trivy_summary(report)

    report.write_text("\n", encoding="utf-8")
    with pytest.raises(ValueError, match="empty"):
        security_check._read_trivy_summary(report)

    report.write_text("not-json", encoding="utf-8")
    with pytest.raises(ValueError, match="valid JSON"):
        security_check._read_trivy_summary(report)

    report.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="header"):
        security_check._read_trivy_summary(report)

    report.unlink()
    report.symlink_to(tmp_path / "outside.json")
    with pytest.raises(ValueError, match="missing"):
        security_check._read_trivy_summary(report)


def test_security_check_blocks_when_scanners_are_missing(monkeypatch, tmp_path) -> None:
    (tmp_path / "compose.yaml").write_text(
        "services:\n  db:\n    image: postgres:17@sha256:abc123\n", encoding="utf-8"
    )
    (tmp_path / "Dockerfile").write_text(
        "FROM python:3.12@sha256:def456 AS runtime\n", encoding="utf-8"
    )
    (tmp_path / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    monkeypatch.setattr(security_check, "ROOT", tmp_path)
    monkeypatch.setattr(
        security_check.shutil, "which", lambda name: "/usr/bin/uv" if name == "uv" else None
    )
    monkeypatch.setattr(security_check, "_run", lambda _command: 0)
    assert security_check.main() == 2


def test_container_scanner_uses_private_trivy_cache_and_writable_syft_tmp(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(security_check, "ROOT", tmp_path)
    monkeypatch.setattr(security_check, "ARTIFACTS", tmp_path / "artifacts")
    monkeypatch.setattr(
        security_check.shutil,
        "which",
        lambda name: "/usr/bin/docker" if name == "docker" else None,
    )
    temporary_dir = tmp_path / "artifacts" / "trivy-tmp"
    temporary_dir.mkdir(parents=True)
    cache_dir = tmp_path / "artifacts" / "trivy-cache-run"
    cache_dir.mkdir()

    trivy, _ = security_check._scanner_command(
        "trivy",
        security_check.TRIVY_IMAGE,
        ["--version"],
        security_check.TRIVY_VERSION,
        ["fs", "."],
        ["fs", "/workspace"],
        mount_artifacts=True,
        temporary_dir=temporary_dir,
        cache_dir=cache_dir,
    )
    assert trivy is not None
    assert "TRIVY_CACHE_DIR=/trivy-cache" in trivy
    assert f"{cache_dir}:/trivy-cache:rw" in trivy
    assert "TMPDIR=/trivy-tmp" in trivy
    assert f"{temporary_dir}:/trivy-tmp:rw" in trivy
    assert "/root/.cache/trivy" not in " ".join(trivy)

    syft, _ = security_check._scanner_command(
        "syft",
        security_check.SYFT_IMAGE,
        ["version"],
        security_check.SYFT_VERSION,
        ["scan", "."],
        ["scan", "dir:/workspace"],
        mount_artifacts=True,
    )
    assert syft is not None
    assert "HOME=/tmp" in syft
    assert any(
        item.startswith("/tmp:rw,noexec,nosuid,size=32m,uid=") and item.endswith(",mode=0700")
        for item in syft
    )
    assert any(item.startswith("--user") for item in syft)


def test_security_check_uses_and_cleans_private_cache_when_legacy_cache_is_unwritable(
    monkeypatch, tmp_path
) -> None:
    (tmp_path / "compose.yaml").write_text(
        "services:\n  db:\n    image: postgres:17@sha256:abc123\n", encoding="utf-8"
    )
    (tmp_path / "Dockerfile").write_text(
        "FROM python:3.12@sha256:def456 AS runtime\n", encoding="utf-8"
    )
    (tmp_path / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    # Simulate a cache directory left inaccessible to the current UID by a root run.
    legacy_cache = artifacts / "trivy-cache"
    legacy_cache.mkdir()
    legacy_entry = legacy_cache / "db" / "trivy.db"
    legacy_entry.parent.mkdir()
    legacy_entry.write_text("root-owned cache placeholder", encoding="utf-8")
    legacy_entry.chmod(0o400)
    legacy_cache.chmod(0o500)
    commands: list[list[str]] = []

    monkeypatch.setattr(security_check, "ROOT", tmp_path)
    monkeypatch.setattr(security_check, "ARTIFACTS", artifacts)
    monkeypatch.setattr(
        security_check.shutil,
        "which",
        lambda name: {"docker": "/usr/bin/docker", "uv": "/usr/bin/uv"}.get(name),
    )

    def capture(command: list[str]) -> tuple[int, str]:
        if command[0] == "git":
            return 0, "a" * 40
        return 0, "Version: 0.77.0" if "trivy" in command[0] else "Version: 1.57.2"

    def run(command: list[str]) -> int:
        commands.append(command)
        if security_check.TRIVY_IMAGE in command:
            output = Path(command[command.index("--output") + 1].removeprefix("/artifacts/"))
            (artifacts / output).write_text('{"SchemaVersion":2,"Results":[]}', encoding="utf-8")
        elif security_check.SYFT_IMAGE in command:
            (artifacts / "sbom.cyclonedx.json").write_text(
                '{"bomFormat":"CycloneDX","specVersion":"1.6",'
                '"components":[{"name":"creditshield","version":"0.1.0"}]}',
                encoding="utf-8",
            )
        return 0

    monkeypatch.setattr(security_check, "_capture", capture)
    monkeypatch.setattr(security_check, "_run", run)
    assert security_check.main() == 0

    trivy_command = next(command for command in commands if security_check.TRIVY_IMAGE in command)
    cache_mount = next(item for item in trivy_command if item.endswith(":/trivy-cache:rw"))
    tmp_mount = next(item for item in trivy_command if item.endswith(":/trivy-tmp:rw"))
    cache_path = Path(cache_mount.split(":", 1)[0])
    tmp_path_mount = Path(tmp_mount.split(":", 1)[0])
    assert cache_path != legacy_cache
    assert not cache_path.exists()
    assert not tmp_path_mount.exists()
    assert legacy_entry.read_text(encoding="utf-8") == "root-owned cache placeholder"
    legacy_cache.chmod(0o700)
    legacy_entry.chmod(0o600)
    assert not list(artifacts.glob("trivy-cache-*"))
    assert not list(artifacts.glob("trivy-tmp-*"))
