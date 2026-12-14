"""Append-only, hash-chained model experiment registry.

Registry files are private runtime artifacts and must remain under an ignored
artifact root. The JSON Schema prevents ad-hoc row-level data and secrets from
being added as unknown fields. Each record is immutable once appended.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker  # type: ignore[import-untyped]
from jsonschema.exceptions import ValidationError  # type: ignore[import-untyped]

ROOT = Path(__file__).resolve().parents[4]
DEFAULT_REGISTRY_PATH = (
    ROOT / "artifacts" / "experiments" / "creditshield-gmsc-risk-v1" / "registry.jsonl"
)
DEFAULT_SCHEMA_PATH = ROOT / "schemas" / "gmsc_experiment_record.schema.json"


@dataclass(frozen=True, slots=True)
class RegistryReceipt:
    position: int
    experiment_id: str
    record_sha256: str
    previous_record_sha256: str | None


def _canonical_json(value: Any) -> bytes:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError("registry values must be finite JSON data") from exc


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _strict_object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON object key: {key}")
        result[key] = value
    return result


def _validate_private_directory(path: Path) -> None:
    if path.is_symlink() or not path.is_dir():
        raise ValueError("registry parent must be a non-symlink directory")
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise PermissionError("registry parent directory must not grant group/other access")


def _read_registry_fd(fd: int, validator: Draft202012Validator) -> tuple[int, str | None, set[str]]:
    os.lseek(fd, 0, os.SEEK_SET)
    chunks: list[bytes] = []
    while True:
        block = os.read(fd, 1024 * 1024)
        if not block:
            break
        chunks.append(block)
    raw = b"".join(chunks)
    if not raw:
        return 0, None, set()
    if not raw.endswith(b"\n"):
        raise ValueError("registry has a truncated final line; refusing append")

    previous: str | None = None
    experiment_ids: set[str] = set()
    count = 0
    for line_number, line in enumerate(raw.splitlines(), start=1):
        try:
            envelope = json.loads(line, object_pairs_hook=_strict_object_pairs)
        except (json.JSONDecodeError, ValueError) as exc:
            raise ValueError(f"registry line {line_number} is invalid JSON") from exc
        if not isinstance(envelope, dict) or set(envelope) != {
            "record",
            "previous_record_sha256",
            "record_sha256",
        }:
            raise ValueError(f"registry line {line_number} has an invalid envelope")
        record = envelope["record"]
        if not isinstance(record, dict):
            raise ValueError(f"registry line {line_number} record must be an object")
        try:
            validator.validate(record)
        except ValidationError as exc:
            raise ValueError(f"registry line {line_number} fails the record schema") from exc
        if envelope["previous_record_sha256"] != previous:
            raise ValueError(f"registry hash chain breaks at line {line_number}")
        hash_input = {
            "record": record,
            "previous_record_sha256": previous,
        }
        expected = _sha256(_canonical_json(hash_input))
        if envelope["record_sha256"] != expected:
            raise ValueError(f"registry record hash mismatch at line {line_number}")
        experiment_id = record["experiment_id"]
        if experiment_id in experiment_ids:
            raise ValueError(f"duplicate experiment_id in registry: {experiment_id}")
        experiment_ids.add(experiment_id)
        previous = expected
        count += 1
    return count, previous, experiment_ids


def verify_registry(
    registry_path: Path = DEFAULT_REGISTRY_PATH,
    schema_path: Path = DEFAULT_SCHEMA_PATH,
) -> tuple[int, str | None]:
    """Verify schema and complete hash chain; missing registry is empty."""

    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    if not registry_path.exists():
        return 0, None
    if registry_path.is_symlink() or not registry_path.is_file():
        raise ValueError("registry must be a regular, non-symlink file")
    _validate_private_directory(registry_path.parent)
    if stat.S_IMODE(registry_path.stat().st_mode) & 0o077:
        raise PermissionError("registry file must not grant group/other access")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(registry_path, flags)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH)
        count, digest, _ = _read_registry_fd(fd, validator)
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)
    return count, digest


def main() -> int:
    """Verify the private default experiment registry without modifying it."""

    try:
        count, digest = verify_registry()
    except (OSError, PermissionError, ValueError, json.JSONDecodeError) as exc:
        print(f"GMSC experiment registry rejected: {exc}")
        return 2
    print(f"registry_records={count}")
    print(f"registry_head_sha256={digest or 'EMPTY'}")
    if count == 0:
        print("No experiment records exist; no model training result is implied.")
    return 0


def append_registry_record(
    record: Mapping[str, object],
    *,
    registry_path: Path = DEFAULT_REGISTRY_PATH,
    schema_path: Path = DEFAULT_SCHEMA_PATH,
) -> RegistryReceipt:
    """Validate and append exactly one record while holding an exclusive lock."""

    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    record_dict = dict(record)
    try:
        validator.validate(record_dict)
    except ValidationError as exc:
        raise ValueError(f"experiment record fails schema at {list(exc.path)}") from exc
    if (
        record_dict.get("status") == "SUCCESS"
        and record_dict.get("run_goal") == "independent_locked_evaluation"
    ) and record_dict.get("evaluator_receipt_sha256") is None:
        raise ValueError("successful locked evaluation requires an evaluator receipt")

    registry_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    _validate_private_directory(registry_path.parent)
    flags = os.O_RDWR | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(registry_path, flags, 0o600)
    try:
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("registry file must be regular")
        if stat.S_IMODE(info.st_mode) & 0o077:
            raise PermissionError("registry file permissions are too broad")
        count, previous, experiment_ids = _read_registry_fd(fd, validator)
        experiment_id = str(record_dict["experiment_id"])
        if experiment_id in experiment_ids:
            raise ValueError(f"experiment_id already exists: {experiment_id}")
        envelope_without_hash = {
            "record": record_dict,
            "previous_record_sha256": previous,
        }
        digest = _sha256(_canonical_json(envelope_without_hash))
        envelope = {
            **envelope_without_hash,
            "record_sha256": digest,
        }
        line = _canonical_json(envelope) + b"\n"
        os.lseek(fd, 0, os.SEEK_END)
        remaining = memoryview(line)
        while remaining:
            written = os.write(fd, remaining)
            if written <= 0:
                raise OSError("short write while appending experiment registry")
            remaining = remaining[written:]
        os.fsync(fd)
        return RegistryReceipt(
            position=count + 1,
            experiment_id=experiment_id,
            record_sha256=digest,
            previous_record_sha256=previous,
        )
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)
