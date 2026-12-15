"""Fail-closed restore quarantine and an independently stored recovery journal.

The marker directory must be mounted/configured outside the database backup. The
journal path must live on independent durable storage in a real restore exercise.
This module supplies local primitives; it does not claim that a local file is an
independent production trust root.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import stat
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

GENESIS = "0" * 64
_EVENT_FIELDS = frozenset(
    {
        "event_id",
        "action",
        "reason",
        "at",
        "journal_id",
        "deleted_resurrections",
        "active_revoked_keys",
        "duplicate_metering_operations",
        "verified",
        "operation_id",
        "deletion_id",
        "credential_id",
        "usage_operation_id",
    }
)
_COUNT_FIELDS = frozenset(
    {"deleted_resurrections", "active_revoked_keys", "duplicate_metering_operations"}
)
_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}$")
_ACTION = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")


class RecoveryStateError(RuntimeError):
    """Recovery state is missing, malformed, or cannot be reconciled safely."""


@dataclass(frozen=True, slots=True)
class Reconciliation:
    """Counts independently reconciled against the external recovery journal."""

    journal_id: str
    deleted_resurrections: int
    active_revoked_keys: int
    duplicate_metering_operations: int
    verified: bool

    @property
    def clean(self) -> bool:
        return (
            self.verified is True
            and isinstance(self.journal_id, str)
            and _IDENTIFIER.fullmatch(self.journal_id) is not None
            and type(self.deleted_resurrections) is int
            and self.deleted_resurrections == 0
            and type(self.active_revoked_keys) is int
            and self.active_revoked_keys == 0
            and type(self.duplicate_metering_operations) is int
            and self.duplicate_metering_operations == 0
        )


class FileRecoveryJournal:
    """Append-only hash-chained journal stored independently from restored data."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def append(self, event: dict[str, Any]) -> str:
        event = dict(event)
        event.setdefault("event_id", uuid4().hex)
        _validate_event(event)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            descriptor = os.open(
                self.path,
                os.O_RDWR | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0),
                0o600,
            )
        except OSError as exc:
            raise RecoveryStateError("recovery journal path is unavailable") from exc
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            os.close(descriptor)
            raise RecoveryStateError("recovery journal must be a regular file")
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            previous = self._verify_records()
            if event_id := event.get("event_id"):
                for existing in self._records():
                    if existing["event"].get("event_id") == event_id:
                        candidate = dict(event)
                        if "at" not in candidate:
                            candidate["at"] = existing["event"].get("at")
                        if existing["event"] != candidate:
                            raise RecoveryStateError("journal event_id was reused with new content")
                        existing_hash = existing.get("record_hash")
                        if not isinstance(existing_hash, str):
                            raise RecoveryStateError("journal record hash is invalid")
                        return existing_hash
            event.setdefault("at", _now())
            _validate_event(event)
            body = {"previous_hash": previous, "event": event}
            digest = hashlib.sha256(_canonical(body)).hexdigest()
            record = {**body, "record_hash": digest}
            stream = os.fdopen(descriptor, "a", encoding="utf-8")
            descriptor = -1
            with stream:
                stream.write(_canonical(record).decode("utf-8") + "\n")
                stream.flush()
                os.fsync(stream.fileno())
        finally:
            if descriptor >= 0:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
                os.close(descriptor)
        return digest

    def verify(self) -> str:
        try:
            descriptor = os.open(self.path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        except FileNotFoundError:
            return GENESIS
        except OSError as exc:
            raise RecoveryStateError("recovery journal path is unavailable") from exc
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            os.close(descriptor)
            raise RecoveryStateError("recovery journal must be a regular file")
        try:
            fcntl.flock(descriptor, fcntl.LOCK_SH)
            return self._verify_records()
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
            os.close(descriptor)

    def _verify_records(self) -> str:
        previous = GENESIS
        try:
            for record in self._records():
                if set(record) != {"previous_hash", "event", "record_hash"}:
                    raise ValueError("record contains unsupported fields")
                if not isinstance(record.get("event"), dict):
                    raise ValueError("record event is not an object")
                _validate_event(record["event"])
                if not isinstance(record.get("previous_hash"), str) or not isinstance(
                    record.get("record_hash"), str
                ):
                    raise ValueError("record hashes are invalid")
                if (
                    re.fullmatch(r"[0-9a-f]{64}", record["previous_hash"]) is None
                    or re.fullmatch(r"[0-9a-f]{64}", record["record_hash"]) is None
                ):
                    raise ValueError("record hashes are malformed")
                body = {"previous_hash": record["previous_hash"], "event": record["event"]}
                expected = hashlib.sha256(_canonical(body)).hexdigest()
                if body["previous_hash"] != previous or record["record_hash"] != expected:
                    raise ValueError("hash chain mismatch")
                previous = expected
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
            raise RecoveryStateError("recovery journal verification failed") from exc
        return previous

    def _records(self) -> list[dict[str, Any]]:
        try:
            descriptor = os.open(self.path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        except FileNotFoundError:
            return []
        except OSError as exc:
            raise ValueError("journal path is not a readable regular file") from exc
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            os.close(descriptor)
            raise ValueError("journal path is not a regular file")
        records: list[dict[str, Any]] = []
        with os.fdopen(descriptor, encoding="utf-8") as stream:
            for line in stream:
                record = json.loads(
                    line,
                    object_pairs_hook=_reject_duplicate_keys,
                    parse_constant=_reject_non_finite_constant,
                )
                if not isinstance(record, dict):
                    raise ValueError("record is not an object")
                records.append(record)
        return records


class RestoreQuarantine:
    """Persistent fail-closed marker; an absent or invalid marker means quarantined."""

    def __init__(self, marker_path: Path, journal: FileRecoveryJournal) -> None:
        self.marker_path = marker_path
        self.journal = journal

    @contextmanager
    def _state_lock(self) -> Iterator[None]:
        """Serialize marker and journal transitions across processes."""

        self.marker_path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self.marker_path.with_name(f".{self.marker_path.name}.lock")
        try:
            descriptor = os.open(
                lock_path,
                os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0),
                0o600,
            )
        except OSError as exc:
            raise RecoveryStateError("recovery state lock is unavailable") from exc
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            os.close(descriptor)
            raise RecoveryStateError("recovery state lock must be a regular file")
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
            os.close(descriptor)

    def _read_marker(self) -> dict[str, Any]:
        try:
            descriptor = os.open(self.marker_path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        except FileNotFoundError:
            raise
        except OSError as exc:
            raise RecoveryStateError("quarantine marker path is unavailable") from exc
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            os.close(descriptor)
            raise ValueError("quarantine marker must be a regular file")
        if os.fstat(descriptor).st_size > 4096:
            os.close(descriptor)
            raise ValueError("quarantine marker exceeds the allowed size")
        with os.fdopen(descriptor, encoding="utf-8") as stream:
            state = json.load(
                stream,
                object_pairs_hook=_reject_duplicate_keys,
                parse_constant=_reject_non_finite_constant,
            )
        if not isinstance(state, dict):
            raise ValueError("quarantine marker must be a JSON object")
        return state

    @property
    def quarantined(self) -> bool:
        try:
            state = self._read_marker()
            if state.get("state") != "OPEN":
                return True
            if set(state) != {"state", "journal_id", "open_record_hash", "at"}:
                return True
            journal_id = state.get("journal_id")
            open_record_hash = state.get("open_record_hash")
            if (
                not isinstance(journal_id, str)
                or _IDENTIFIER.fullmatch(journal_id) is None
                or not isinstance(open_record_hash, str)
                or re.fullmatch(r"[0-9a-f]{64}", open_record_hash) is None
                or not _valid_timestamp(state.get("at"))
            ):
                return True
            self.journal.verify()
            records = self.journal._records()
            open_index = next(
                (
                    index
                    for index, record in enumerate(records)
                    if record.get("record_hash") == open_record_hash
                    and record.get("event", {}).get("action") == "RECONCILED_OPEN"
                    and record["event"].get("journal_id") == journal_id
                ),
                None,
            )
            if open_index is None:
                return True
            return any(
                record.get("event", {}).get("action") == "QUARANTINE"
                for record in records[open_index + 1 :]
            )
        except (OSError, ValueError, KeyError, TypeError, RecoveryStateError):
            return True

    def quarantine(self, reason: str) -> None:
        if not reason or len(reason) > 80:
            raise ValueError("reason must contain 1..80 characters")
        with self._state_lock():
            journal_id: str | None = None
            try:
                existing = self._read_marker()
                if (
                    isinstance(existing.get("journal_id"), str)
                    and _IDENTIFIER.fullmatch(existing["journal_id"]) is not None
                ):
                    journal_id = existing["journal_id"]
            except FileNotFoundError:
                pass
            except (ValueError, TypeError):
                # An unreadable marker is already closed; replace it with an
                # explicit QUARANTINED state and require fresh reconciliation.
                pass
            event: dict[str, Any] = {"action": "QUARANTINE", "reason": reason, "at": _now()}
            if journal_id is not None:
                event["journal_id"] = journal_id
            self._write_marker({"state": "QUARANTINED", "reason": reason, "at": _now()})
            self.journal.append(event)

    def open_after_reconciliation(self, result: Reconciliation) -> None:
        if not result.clean:
            raise RecoveryStateError("reconciliation is incomplete or contains conflicts")
        with self._state_lock():
            self.journal.verify()
            records = self.journal._records()
            matching_reconciliation = [
                index
                for index, record in enumerate(records)
                if record["event"].get("action") == "RECONCILIATION_VERIFIED"
                and record["event"].get("journal_id") == result.journal_id
                and record["event"].get("deleted_resurrections") == 0
                and record["event"].get("active_revoked_keys") == 0
                and record["event"].get("duplicate_metering_operations") == 0
                and record["event"].get("verified") is True
            ]
            if not matching_reconciliation:
                raise RecoveryStateError("independent reconciliation evidence is missing")
            latest_quarantine = max(
                (
                    index
                    for index, record in enumerate(records)
                    if record["event"].get("action") == "QUARANTINE"
                ),
                default=-1,
            )
            if max(matching_reconciliation) <= latest_quarantine:
                raise RecoveryStateError("reconciliation evidence predates the latest quarantine")
            if self.journal.verify() == GENESIS:
                raise RecoveryStateError("independent recovery journal is empty")
            open_record_hash = self.journal.append(
                {
                    "action": "RECONCILED_OPEN",
                    "journal_id": result.journal_id,
                    "at": _now(),
                }
            )
            self._write_marker(
                {
                    "state": "OPEN",
                    "journal_id": result.journal_id,
                    "open_record_hash": open_record_hash,
                    "at": _now(),
                }
            )

    def _write_marker(self, state: dict[str, str]) -> None:
        self.marker_path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix=".quarantine-", dir=self.marker_path.parent)
        try:
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(state, stream, sort_keys=True, separators=(",", ":"))
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.marker_path)
            directory_fd = os.open(self.marker_path.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)


def _canonical(value: dict[str, Any]) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON keys are forbidden in recovery journal")
        result[key] = value
    return result


def _reject_non_finite_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON constant {value} is forbidden")


def _valid_timestamp(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return False
    return parsed.tzinfo is not None


def _validate_event(event: dict[str, Any]) -> None:
    if not isinstance(event, dict) or not event or set(event) - _EVENT_FIELDS:
        raise ValueError("journal event contains unsupported fields")
    if not isinstance(event.get("action"), str) or _ACTION.fullmatch(event["action"]) is None:
        raise ValueError("journal event requires a stable action code")
    if (
        not isinstance(event.get("event_id"), str)
        or _IDENTIFIER.fullmatch(event["event_id"]) is None
    ):
        raise ValueError("journal event requires a bounded event ID")
    if event["action"] in {"RECONCILIATION_VERIFIED", "RECONCILED_OPEN"} and not event.get(
        "journal_id"
    ):
        raise ValueError("reconciliation events require a journal ID")
    for key, value in event.items():
        if key in _COUNT_FIELDS:
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError("journal reconciliation counts must be non-negative integers")
        elif key == "verified":
            if not isinstance(value, bool):
                raise ValueError("journal verification state must be boolean")
        elif key == "at":
            if not isinstance(value, str):
                raise ValueError("journal timestamp must be an ISO-8601 string")
            try:
                parsed = datetime.fromisoformat(value)
            except ValueError as exc:
                raise ValueError("journal timestamp must be an ISO-8601 string") from exc
            if parsed.tzinfo is None:
                raise ValueError("journal timestamp must include a timezone")
        elif not isinstance(value, str) or _IDENTIFIER.fullmatch(value) is None:
            raise ValueError("journal event values must be bounded technical identifiers")
    if "action" in event and _ACTION.fullmatch(event["action"]) is None:
        raise ValueError("journal action must be a stable uppercase code")


def _now() -> str:
    return datetime.now(UTC).isoformat()
