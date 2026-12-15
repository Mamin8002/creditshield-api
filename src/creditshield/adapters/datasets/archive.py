"""Metadata-only audit adapter for the approved GiveMeSomeCredit ZIP archive.

This command hashes the ZIP bytes and inspects the central directory. It does
not extract or read any CSV/XLS member and does not establish the recorded
source, confirmed terms-of-use or physical isolation required for local research
(BLK-004/005).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import stat
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

EXPECTED_ARCHIVE_SHA256 = "e7fab05b971f058cbf73df3839bae2e16ae366de41c142c55064344c0b9ccac8"
EXPECTED_MEMBERS = frozenset(
    {"Data Dictionary.xls", "cs-test.csv", "cs-training.csv", "sampleEntry.csv"}
)
MAX_ARCHIVE_BYTES = 16 * 1024 * 1024
MAX_MEMBER_BYTES = 16 * 1024 * 1024
MAX_TOTAL_UNCOMPRESSED_BYTES = 32 * 1024 * 1024
MAX_COMPRESSION_RATIO = 100.0


@dataclass(frozen=True, slots=True)
class ArchiveMember:
    name: str
    compressed_bytes: int
    uncompressed_bytes: int
    compression_ratio: float
    crc32: str


@dataclass(frozen=True, slots=True)
class ArchiveAudit:
    sha256: str
    archive_bytes: int
    total_uncompressed_bytes: int
    member_count: int
    members: tuple[ArchiveMember, ...]
    payload_read: bool = False
    signed_admission_verified: bool = False


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def audit_archive(
    path: Path,
    *,
    expected_sha256: str = EXPECTED_ARCHIVE_SHA256,
) -> ArchiveAudit:
    """Validate byte identity and ZIP metadata without opening member payloads."""

    if path.is_symlink() or not path.is_file():
        raise ValueError("archive path must be a regular, non-symlink file")
    archive_bytes = path.stat().st_size
    if archive_bytes <= 0 or archive_bytes > MAX_ARCHIVE_BYTES:
        raise ValueError("archive size is outside the configured safety limit")
    actual_sha256 = _sha256_file(path)
    if actual_sha256 != expected_sha256:
        raise ValueError(
            f"archive SHA-256 mismatch: expected {expected_sha256}, got {actual_sha256}"
        )

    try:
        with ZipFile(path) as archive:
            infos = archive.infolist()
            names = [info.filename for info in infos]
            if len(names) != len(set(names)):
                raise ValueError("archive contains duplicate member names")
            if set(names) != EXPECTED_MEMBERS or len(names) != len(EXPECTED_MEMBERS):
                raise ValueError("archive members do not match the exact allowlist")

            members: list[ArchiveMember] = []
            total_uncompressed = 0
            for info in infos:
                name = info.filename
                if not name or "/" in name or "\\" in name or name in {".", ".."} or info.is_dir():
                    raise ValueError("archive contains a path, directory, or invalid member")
                mode = info.external_attr >> 16
                if stat.S_ISLNK(mode):
                    raise ValueError("archive contains a symbolic link")
                if info.flag_bits & 0x1:
                    raise ValueError("encrypted ZIP members are not allowed")
                if info.compress_type not in {ZIP_STORED, ZIP_DEFLATED}:
                    raise ValueError("unsupported ZIP compression method")
                if info.file_size < 0 or info.file_size > MAX_MEMBER_BYTES:
                    raise ValueError("ZIP member exceeds the configured size limit")
                if info.compress_size < 0:
                    raise ValueError("invalid compressed member size")
                if info.compress_size:
                    ratio = info.file_size / info.compress_size
                elif info.file_size:
                    ratio = float("inf")
                else:
                    ratio = 0.0
                if info.file_size and ratio > MAX_COMPRESSION_RATIO:
                    raise ValueError("ZIP member exceeds the configured compression ratio")
                total_uncompressed += info.file_size
                members.append(
                    ArchiveMember(
                        name=name,
                        compressed_bytes=info.compress_size,
                        uncompressed_bytes=info.file_size,
                        compression_ratio=round(ratio, 4) if ratio != float("inf") else ratio,
                        crc32=f"{info.CRC:08x}",
                    )
                )
            if total_uncompressed > MAX_TOTAL_UNCOMPRESSED_BYTES:
                raise ValueError("ZIP total uncompressed size exceeds the configured limit")
    except BadZipFile as exc:
        raise ValueError("invalid ZIP archive") from exc

    return ArchiveAudit(
        sha256=actual_sha256,
        archive_bytes=archive_bytes,
        total_uncompressed_bytes=total_uncompressed,
        member_count=len(members),
        members=tuple(sorted(members, key=lambda member: member.name)),
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zip", type=Path, required=True, help="path to GiveMeSomeCredit.zip")
    args = parser.parse_args()
    try:
        result = audit_archive(args.zip)
    except (OSError, ValueError) as exc:
        print(json.dumps({"status": "REJECTED", "detail": str(exc)}, ensure_ascii=False))
        return 2
    payload = {"status": "ARCHIVE_METADATA_VERIFIED", **asdict(result)}
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    print(
        "Admission status: BLOCKED for local research until source provenance, confirmed "
        "terms-of-use (BLK-004) and physical isolation (BLK-005) are evidenced. A signed "
        "Data Owner manifest is a production-only requirement. No member payload was read.",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
