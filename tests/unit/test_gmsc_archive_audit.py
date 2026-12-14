import runpy
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from creditshield.adapters.datasets.archive import EXPECTED_MEMBERS, audit_archive

_PREPARE_GMSC_DATA = runpy.run_path(
    str(Path(__file__).resolve().parents[2] / "scripts" / "prepare_gmsc_data.py")
)["prepare"]


def _make_archive(path: Path, members: dict[str, bytes]) -> str:
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
        for name, payload in members.items():
            archive.writestr(name, payload)
    return sha256(path.read_bytes()).hexdigest()


def test_metadata_audit_does_not_read_member_payload(tmp_path: Path) -> None:
    path = tmp_path / "sample.zip"
    digest = _make_archive(path, {name: b"fixture-only" for name in EXPECTED_MEMBERS})

    report = audit_archive(path, expected_sha256=digest)

    assert report.sha256 == digest
    assert report.member_count == 4
    assert {member.name for member in report.members} == EXPECTED_MEMBERS
    assert report.payload_read is False
    assert report.signed_admission_verified is False


def test_preparation_rejects_pending_approvals_before_opening_archive_or_writing_packs(
    tmp_path: Path,
) -> None:
    missing_archive = tmp_path / "must-not-be-opened.zip"
    data_root = tmp_path / "must-not-be-created"

    with pytest.raises(PermissionError, match="blocked by BLK-004/005/011"):
        _PREPARE_GMSC_DATA(missing_archive, data_root)

    assert not data_root.exists()


def test_metadata_audit_rejects_wrong_digest(tmp_path: Path) -> None:
    path = tmp_path / "sample.zip"
    _make_archive(path, {name: b"fixture-only" for name in EXPECTED_MEMBERS})

    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        audit_archive(path, expected_sha256="0" * 64)


def test_metadata_audit_rejects_unexpected_members(tmp_path: Path) -> None:
    path = tmp_path / "sample.zip"
    members = {name: b"fixture-only" for name in EXPECTED_MEMBERS}
    members["../../escape.csv"] = b"not extracted"
    digest = _make_archive(path, members)

    with pytest.raises(ValueError, match="exact allowlist"):
        audit_archive(path, expected_sha256=digest)


def test_metadata_audit_rejects_duplicate_member_names(tmp_path: Path) -> None:
    path = tmp_path / "sample.zip"
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
        for name in sorted(EXPECTED_MEMBERS):
            archive.writestr(name, b"first")
        with pytest.warns(UserWarning, match="Duplicate name"):
            archive.writestr("cs-training.csv", b"second")
    digest = sha256(path.read_bytes()).hexdigest()

    with pytest.raises(ValueError, match="duplicate member"):
        audit_archive(path, expected_sha256=digest)
