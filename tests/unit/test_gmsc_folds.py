import hashlib
import json
import stat
from pathlib import Path

import pytest

pytest.importorskip("sklearn")

from creditshield.adapters.modeling.folds import (
    create_development_fold_manifest,
    read_private_fold_manifest,
    write_private_fold_manifest,
)


def _groups(size: int) -> list[str]:
    return [hashlib.sha256(f"group-{index // 2}".encode()).hexdigest() for index in range(size)]


def test_five_folds_are_deterministic_grouped_and_cover_each_row_once() -> None:
    groups = _groups(200)
    labels = [int(index % 10 == 0) for index in range(200)]

    first = create_development_fold_manifest(labels, groups)
    second = create_development_fold_manifest(labels, groups)

    assert first == second
    assert len(first.folds) == 5
    assert first.manifest_sha256
    validation_indices = [index for fold in first.folds for index in fold.validation_indices]
    assert sorted(validation_indices) == list(range(200))
    for fold in first.folds:
        train_groups = {groups[index] for index in fold.train_indices}
        validation_groups = {groups[index] for index in fold.validation_indices}
        assert not train_groups & validation_groups
        assert fold.train_positive_rows > 0
        assert fold.validation_positive_rows > 0


def test_five_fold_assignment_rejects_non_hash_group_ids() -> None:
    with pytest.raises(ValueError, match="SHA-256 canonical-vector digests"):
        create_development_fold_manifest([0, 1] * 25, [f"group-{i}" for i in range(50)])


def test_five_fold_assignment_rejects_a_seed_outside_the_preregistration() -> None:
    with pytest.raises(ValueError, match="seed is fixed at 7331"):
        create_development_fold_manifest([0, 1] * 50, _groups(100), seed=17)


def test_five_fold_assignment_fails_closed_when_grouping_cannot_preserve_classes() -> None:
    groups = _groups(50)
    labels = [0] * 49 + [1]

    with (
        pytest.warns(UserWarning, match="least populated class"),
        pytest.raises(ValueError, match="both target classes"),
    ):
        create_development_fold_manifest(labels, groups)


def test_fold_manifest_is_written_only_with_private_mode_and_no_overwrite(tmp_path: Path) -> None:
    groups = _groups(100)
    labels = [int(index % 8 == 0) for index in range(100)]
    manifest = create_development_fold_manifest(labels, groups)
    destination = tmp_path / "private" / "folds.json"

    digest = write_private_fold_manifest(manifest, destination)

    assert digest == hashlib.sha256(destination.read_bytes()).hexdigest()
    assert stat.S_IMODE(destination.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(destination.stat().st_mode) == 0o600
    stored = json.loads(destination.read_text(encoding="utf-8"))
    assert stored["manifest_sha256"] == manifest.manifest_sha256
    loaded = read_private_fold_manifest(destination, labels, groups)
    assert loaded == manifest
    with pytest.raises(FileExistsError):
        write_private_fold_manifest(manifest, destination)


def test_fold_manifest_rejects_tampered_indices_and_pack_binding(tmp_path: Path) -> None:
    groups = _groups(100)
    labels = [int(index % 8 == 0) for index in range(100)]
    manifest = create_development_fold_manifest(labels, groups)
    destination = tmp_path / "private" / "folds.json"
    write_private_fold_manifest(manifest, destination)

    with pytest.raises(ValueError, match="group binding"):
        read_private_fold_manifest(destination, labels, _groups(100)[::-1])

    payload = json.loads(destination.read_text(encoding="utf-8"))
    payload["folds"][0]["validation_indices"][0] = 9999
    payload_without_digest = dict(payload)
    payload_without_digest.pop("manifest_sha256")
    payload["manifest_sha256"] = hashlib.sha256(
        json.dumps(
            payload_without_digest,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()
    destination.write_text(json.dumps(payload) + "\n", encoding="utf-8")
    destination.chmod(0o600)

    with pytest.raises(ValueError, match="partition the development pack"):
        read_private_fold_manifest(destination, labels, groups)


def test_fold_manifest_rejects_a_rehashed_seed_change(tmp_path: Path) -> None:
    groups = _groups(100)
    labels = [int(index % 8 == 0) for index in range(100)]
    manifest = create_development_fold_manifest(labels, groups)
    destination = tmp_path / "private" / "folds.json"
    write_private_fold_manifest(manifest, destination)

    payload = json.loads(destination.read_text(encoding="utf-8"))
    payload["seed"] = 17
    unsigned = dict(payload)
    unsigned.pop("manifest_sha256")
    payload["manifest_sha256"] = hashlib.sha256(
        json.dumps(unsigned, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    destination.write_text(json.dumps(payload) + "\n", encoding="utf-8")
    destination.chmod(0o600)

    with pytest.raises(ValueError, match="seed differs from the preregistration"):
        read_private_fold_manifest(destination, labels, groups)
