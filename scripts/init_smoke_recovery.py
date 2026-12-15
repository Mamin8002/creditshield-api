"""Create a synthetic, test-only open recovery state for Compose smoke tests."""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from creditshield.adapters.ops.recovery import (
    FileRecoveryJournal,
    Reconciliation,
    RestoreQuarantine,
)


def set_api_read_only_permissions(root: Path, *, reader_gid: int = 10001) -> None:
    """Make the state readable by API's group and immutable to the API UID."""

    if os.geteuid() != 0:
        raise PermissionError("Compose smoke recovery permissions must be finalized by root")
    if isinstance(reader_gid, bool) or not isinstance(reader_gid, int) or reader_gid < 0:
        raise ValueError("reader GID must be a non-negative integer")
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Compose smoke recovery root must be a real directory")
    paths = (
        root / "journal.jsonl",
        root / "quarantine.json",
        root / ".quarantine.json.lock",
    )
    if {path.name for path in root.iterdir()} != {path.name for path in paths}:
        raise ValueError("Compose smoke recovery root contains unexpected files")
    for path in paths:
        if path.is_symlink() or not path.is_file():
            raise ValueError("Compose smoke recovery state must use regular files")
        os.chown(path, 0, reader_gid)
        os.chmod(path, 0o440)
    os.chown(root, 0, reader_gid)
    os.chmod(root, 0o550)


def initialize(root: Path, *, reader_gid: int = 10001) -> None:
    """Write synthetic reconciliation evidence and finalize read-only access."""

    if root.is_symlink():
        raise ValueError("Compose smoke recovery root must not be a symbolic link")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not root.is_dir() or any(root.iterdir()):
        raise FileExistsError("Compose smoke recovery root must be an empty directory")
    journal = FileRecoveryJournal(root / "journal.jsonl")
    quarantine = RestoreQuarantine(root / "quarantine.json", journal)
    quarantine.quarantine("SMOKE_TEST")
    journal_id = "compose-smoke-reconciliation-v1"
    journal.append(
        {
            "action": "RECONCILIATION_VERIFIED",
            "journal_id": journal_id,
            "deleted_resurrections": 0,
            "active_revoked_keys": 0,
            "duplicate_metering_operations": 0,
            "verified": True,
        }
    )
    quarantine.open_after_reconciliation(
        Reconciliation(
            journal_id=journal_id,
            deleted_resurrections=0,
            active_revoked_keys=0,
            duplicate_metering_operations=0,
            verified=True,
        )
    )
    if quarantine.quarantined:
        raise RuntimeError("synthetic recovery fixture did not open cleanly")
    set_api_read_only_permissions(root, reader_gid=reader_gid)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("/var/lib/creditshield/recovery"))
    parser.add_argument("--reader-gid", type=int, default=10001)
    args = parser.parse_args()
    initialize(args.root, reader_gid=args.reader_gid)
    print("synthetic_recovery_fixture=OPEN_READ_ONLY_FOR_API")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
