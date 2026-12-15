import importlib.util
from pathlib import Path

import pytest

from creditshield.adapters.ops.recovery import FileRecoveryJournal, RestoreQuarantine

MODULE_PATH = Path(__file__).resolve().parents[2] / "scripts" / "init_smoke_recovery.py"
SPEC = importlib.util.spec_from_file_location("creditshield_smoke_recovery_init", MODULE_PATH)
assert SPEC is not None and SPEC.loader is not None
smoke_init = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(smoke_init)


def test_smoke_fixture_opens_only_after_synthetic_reconciliation(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(smoke_init, "set_api_read_only_permissions", lambda *_args, **_kwargs: None)
    smoke_init.initialize(tmp_path)
    quarantine = RestoreQuarantine(
        tmp_path / "quarantine.json", FileRecoveryJournal(tmp_path / "journal.jsonl")
    )
    assert quarantine.quarantined is False
    assert (tmp_path / "journal.jsonl").is_file()
    assert (tmp_path / "quarantine.json").is_file()
    assert (tmp_path / ".quarantine.json.lock").is_file()


def test_smoke_initializer_refuses_to_reuse_nonempty_recovery_storage(
    tmp_path: Path, monkeypatch
) -> None:
    marker = tmp_path / "quarantine.json"
    marker.write_text("preserve-existing-state", encoding="utf-8")
    monkeypatch.setattr(smoke_init, "set_api_read_only_permissions", lambda *_args, **_kwargs: None)
    with pytest.raises(FileExistsError, match="empty directory"):
        smoke_init.initialize(tmp_path)
    assert marker.read_text(encoding="utf-8") == "preserve-existing-state"


def test_smoke_initializer_refuses_symbolic_link_root(tmp_path: Path, monkeypatch) -> None:
    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "recovery-link"
    link.symlink_to(target, target_is_directory=True)
    monkeypatch.setattr(smoke_init, "set_api_read_only_permissions", lambda *_args, **_kwargs: None)
    with pytest.raises(ValueError, match="symbolic link"):
        smoke_init.initialize(link)
    assert list(target.iterdir()) == []


def test_read_only_permissions_require_root(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(smoke_init.os, "geteuid", lambda: 10001)
    with pytest.raises(PermissionError):
        smoke_init.set_api_read_only_permissions(tmp_path)


def test_read_only_permissions_assign_api_group_without_api_write_bits(
    monkeypatch, tmp_path: Path
) -> None:
    root = tmp_path / "recovery"
    root.mkdir()
    (root / "journal.jsonl").touch()
    (root / "quarantine.json").touch()
    (root / ".quarantine.json.lock").touch()
    ownership: list[tuple[Path, int, int]] = []
    modes: list[tuple[Path, int]] = []
    monkeypatch.setattr(smoke_init.os, "geteuid", lambda: 0)
    monkeypatch.setattr(
        smoke_init.os, "chown", lambda path, uid, gid: ownership.append((Path(path), uid, gid))
    )
    monkeypatch.setattr(smoke_init.os, "chmod", lambda path, mode: modes.append((Path(path), mode)))
    smoke_init.set_api_read_only_permissions(root, reader_gid=10001)
    assert set(ownership) == {
        (root / "journal.jsonl", 0, 10001),
        (root / "quarantine.json", 0, 10001),
        (root / ".quarantine.json.lock", 0, 10001),
        (root, 0, 10001),
    }
    assert set(modes) == {
        (root / "journal.jsonl", 0o440),
        (root / "quarantine.json", 0o440),
        (root / ".quarantine.json.lock", 0o440),
        (root, 0o550),
    }
