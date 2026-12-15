import hashlib
import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from creditshield.adapters.ops.recovery import (
    FileRecoveryJournal,
    Reconciliation,
    RecoveryStateError,
    RestoreQuarantine,
)


def test_missing_or_unknown_marker_fails_closed(tmp_path) -> None:
    journal = FileRecoveryJournal(tmp_path / "journal.jsonl")
    quarantine = RestoreQuarantine(tmp_path / "outside" / "marker.json", journal)
    assert quarantine.quarantined
    quarantine.marker_path.parent.mkdir(parents=True)
    quarantine.marker_path.write_text('{"state":"UNKNOWN"}', encoding="utf-8")
    assert quarantine.quarantined


def test_open_marker_without_matching_recovery_record_fails_closed(tmp_path) -> None:
    journal = FileRecoveryJournal(tmp_path / "journal.jsonl")
    marker = tmp_path / "outside" / "marker.json"
    marker.parent.mkdir(parents=True)
    marker.write_text('{"state":"OPEN","journal_id":"restore-1"}', encoding="utf-8")
    assert RestoreQuarantine(marker, journal).quarantined


def test_reconciliation_requires_zero_conflicts_and_verified_journal(tmp_path) -> None:
    journal = FileRecoveryJournal(tmp_path / "independent" / "journal.jsonl")
    quarantine = RestoreQuarantine(tmp_path / "outside" / "marker.json", journal)
    quarantine.quarantine("restore_started")
    with pytest.raises(RecoveryStateError):
        quarantine.open_after_reconciliation(Reconciliation("restore-1", 1, 0, 0, True))
    assert quarantine.quarantined
    journal.append(
        {
            "action": "RECONCILIATION_VERIFIED",
            "journal_id": "restore-1",
            "deleted_resurrections": 0,
            "active_revoked_keys": 0,
            "duplicate_metering_operations": 0,
            "verified": True,
        }
    )
    quarantine.open_after_reconciliation(Reconciliation("restore-1", 0, 0, 0, True))
    assert not quarantine.quarantined
    marker = json.loads(quarantine.marker_path.read_text(encoding="utf-8"))
    assert marker["open_record_hash"] == journal._records()[-1]["record_hash"]
    journal.path.write_text("tampered\n", encoding="utf-8")
    assert quarantine.quarantined


def test_open_marker_is_bound_to_reconciliation_and_later_quarantine_recloses(tmp_path) -> None:
    journal = FileRecoveryJournal(tmp_path / "independent" / "journal.jsonl")
    marker = tmp_path / "outside" / "marker.json"
    quarantine = RestoreQuarantine(marker, journal)
    journal.append(
        {
            "action": "RECONCILIATION_VERIFIED",
            "journal_id": "restore-2",
            "deleted_resurrections": 0,
            "active_revoked_keys": 0,
            "duplicate_metering_operations": 0,
            "verified": True,
        }
    )
    quarantine.open_after_reconciliation(Reconciliation("restore-2", 0, 0, 0, True))
    assert not quarantine.quarantined

    # Ordinary append-only recovery events do not invalidate the open record.
    journal.append({"action": "KEY_REVOKED", "credential_id": "credential-1"})
    assert not quarantine.quarantined

    quarantine.quarantine("new_restore")
    assert quarantine.quarantined
    state = json.loads(marker.read_text(encoding="utf-8"))
    marker.write_text(
        json.dumps(
            {
                "state": "OPEN",
                "journal_id": "restore-2",
                "open_record_hash": state.get("open_record_hash"),
            }
        ),
        encoding="utf-8",
    )
    assert quarantine.quarantined


def test_stale_reconciliation_cannot_reopen_after_a_later_quarantine(tmp_path) -> None:
    journal = FileRecoveryJournal(tmp_path / "independent" / "journal.jsonl")
    quarantine = RestoreQuarantine(tmp_path / "outside" / "marker.json", journal)
    result = Reconciliation("restore-3", 0, 0, 0, True)
    quarantine.quarantine("restore_started")
    journal.append(
        {
            "action": "RECONCILIATION_VERIFIED",
            "journal_id": result.journal_id,
            "deleted_resurrections": 0,
            "active_revoked_keys": 0,
            "duplicate_metering_operations": 0,
            "verified": True,
        }
    )
    quarantine.open_after_reconciliation(result)
    assert not quarantine.quarantined

    quarantine.quarantine("restore_restarted")
    with pytest.raises(RecoveryStateError, match="predates the latest quarantine"):
        quarantine.open_after_reconciliation(result)
    assert quarantine.quarantined

    journal.append(
        {
            "action": "RECONCILIATION_VERIFIED",
            "journal_id": result.journal_id,
            "deleted_resurrections": 0,
            "active_revoked_keys": 0,
            "duplicate_metering_operations": 0,
            "verified": True,
        }
    )
    quarantine.open_after_reconciliation(result)
    assert not quarantine.quarantined


def test_journal_rejects_duplicate_json_keys_and_non_finite_constants(tmp_path) -> None:
    path = tmp_path / "journal.jsonl"
    journal = FileRecoveryJournal(path)
    journal.append({"action": "RECOVERY_CHECK"})
    original = path.read_text(encoding="utf-8").strip()
    duplicate_hash = original[:-1] + ',"record_hash":"' + "0" * 64 + '"}'
    path.write_text(duplicate_hash + "\n", encoding="utf-8")
    with pytest.raises(RecoveryStateError):
        journal.verify()

    path.write_text('{"previous_hash":NaN}\n', encoding="utf-8")
    with pytest.raises(RecoveryStateError):
        journal.verify()


def test_journal_detects_tampering(tmp_path) -> None:
    path = tmp_path / "journal.jsonl"
    journal = FileRecoveryJournal(path)
    journal.append({"action": "REVOKED_KEY", "credential_id": "opaque-1"})
    record = json.loads(path.read_text(encoding="utf-8"))
    record["event"]["credential_id"] = "opaque-2"
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")
    with pytest.raises(RecoveryStateError):
        journal.verify()


def test_journal_rejects_rehashed_records_with_unapproved_event_fields(tmp_path) -> None:
    path = tmp_path / "journal.jsonl"
    journal = FileRecoveryJournal(path)
    journal.append({"action": "RECOVERY_CHECK"})
    record = json.loads(path.read_text(encoding="utf-8"))
    record["event"]["borrower_name"] = "synthetic-private-value"
    body = {"previous_hash": record["previous_hash"], "event": record["event"]}
    record["record_hash"] = hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")
    with pytest.raises(RecoveryStateError):
        journal.verify()


def test_journal_and_quarantine_marker_reject_symbolic_links(tmp_path) -> None:
    journal_target = tmp_path / "journal-target.jsonl"
    journal_target.write_text("not-a-journal\n", encoding="utf-8")
    journal_link = tmp_path / "journal.jsonl"
    journal_link.symlink_to(journal_target)
    linked_journal = FileRecoveryJournal(journal_link)
    with pytest.raises(RecoveryStateError):
        linked_journal.verify()
    with pytest.raises(RecoveryStateError):
        linked_journal.append({"action": "RECOVERY_CHECK"})

    marker_target = tmp_path / "marker-target.json"
    marker_target.write_text(
        json.dumps(
            {
                "state": "OPEN",
                "journal_id": "restore-4",
                "open_record_hash": "0" * 64,
                "at": "2026-12-15T00:00:00+00:00",
            }
        ),
        encoding="utf-8",
    )
    marker_link = tmp_path / "marker.json"
    marker_link.symlink_to(marker_target)
    quarantine = RestoreQuarantine(marker_link, FileRecoveryJournal(tmp_path / "empty.jsonl"))
    assert quarantine.quarantined
    with pytest.raises(RecoveryStateError):
        quarantine.quarantine("symlink_marker")
    assert json.loads(marker_target.read_text(encoding="utf-8"))["state"] == "OPEN"


def test_journal_event_id_is_idempotent_and_rejects_reuse(tmp_path) -> None:
    journal = FileRecoveryJournal(tmp_path / "journal.jsonl")
    first = journal.append({"event_id": "event-1", "action": "KEY_REVOKED"})
    assert journal.append({"event_id": "event-1", "action": "KEY_REVOKED"}) == first
    with pytest.raises(RecoveryStateError):
        journal.append({"event_id": "event-1", "action": "KEY_ISSUED"})


def test_concurrent_journal_appends_preserve_a_valid_hash_chain(tmp_path) -> None:
    journal = FileRecoveryJournal(tmp_path / "journal.jsonl")
    with ThreadPoolExecutor(max_workers=8) as executor:
        hashes = list(
            executor.map(
                lambda index: journal.append(
                    {"event_id": f"event-{index}", "action": "RECOVERY_CHECK"}
                ),
                range(32),
            )
        )
    assert len(set(hashes)) == 32
    assert journal.verify() == hashes[-1] or journal.verify() in hashes


def test_journal_rejects_unapproved_or_personal_metadata(tmp_path) -> None:
    journal = FileRecoveryJournal(tmp_path / "journal.jsonl")
    with pytest.raises(ValueError):
        journal.append({"action": "RECOVERY_CHECK", "borrower_name": "private"})
    with pytest.raises(ValueError):
        journal.append({"action": "RECOVERY_CHECK", "metadata": {"subject": "private"}})
