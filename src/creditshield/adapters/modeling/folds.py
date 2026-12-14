"""Frozen, reusable StratifiedGroupKFold assignments for model comparison."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sklearn.model_selection import StratifiedGroupKFold  # type: ignore[import-untyped]

from creditshield.adapters.modeling.registry import _canonical_json

DEFAULT_N_SPLITS = 5
DEFAULT_SEED = 7331


@dataclass(frozen=True, slots=True)
class FoldAssignment:
    fold_index: int
    train_indices: tuple[int, ...]
    validation_indices: tuple[int, ...]
    train_rows: int
    validation_rows: int
    train_positive_rows: int
    validation_positive_rows: int
    train_group_count: int
    validation_group_count: int
    train_indices_sha256: str
    validation_indices_sha256: str


@dataclass(frozen=True, slots=True)
class DevelopmentFoldManifest:
    schema_version: str
    algorithm: str
    n_splits: int
    seed: int
    rows: int
    positive_rows: int
    group_count: int
    group_ids_sha256: str
    folds: tuple[FoldAssignment, ...]
    manifest_sha256: str

    def private_payload(self) -> dict[str, Any]:
        """Return row-index assignments for a private training artifact only."""

        return {
            "schema_version": self.schema_version,
            "algorithm": self.algorithm,
            "n_splits": self.n_splits,
            "seed": self.seed,
            "rows": self.rows,
            "positive_rows": self.positive_rows,
            "group_count": self.group_count,
            "group_ids_sha256": self.group_ids_sha256,
            "folds": [
                {
                    "fold_index": fold.fold_index,
                    "train_indices": list(fold.train_indices),
                    "validation_indices": list(fold.validation_indices),
                    "train_rows": fold.train_rows,
                    "validation_rows": fold.validation_rows,
                    "train_positive_rows": fold.train_positive_rows,
                    "validation_positive_rows": fold.validation_positive_rows,
                    "train_group_count": fold.train_group_count,
                    "validation_group_count": fold.validation_group_count,
                    "train_indices_sha256": fold.train_indices_sha256,
                    "validation_indices_sha256": fold.validation_indices_sha256,
                }
                for fold in self.folds
            ],
            "manifest_sha256": self.manifest_sha256,
        }


def _index_hash(indices: Sequence[int]) -> str:
    payload = json.dumps(list(indices), separators=(",", ":")).encode("ascii")
    return hashlib.sha256(payload).hexdigest()


def create_development_fold_manifest(
    labels: Sequence[int],
    group_ids: Sequence[str],
    *,
    seed: int = DEFAULT_SEED,
    n_splits: int = DEFAULT_N_SPLITS,
) -> DevelopmentFoldManifest:
    """Create one immutable fold assignment reused across all model families."""

    if len(labels) == 0 or len(labels) != len(group_ids):
        raise ValueError("labels and group IDs must have the same non-zero length")
    if seed != DEFAULT_SEED:
        raise ValueError("the preregistered development CV seed is fixed at 7331")
    if n_splits != DEFAULT_N_SPLITS:
        raise ValueError("the preregistered development CV requires exactly five folds")
    checked_labels: list[int] = []
    for label in labels:
        if isinstance(label, bool) or not isinstance(label, int) or label not in (0, 1):
            raise ValueError("labels must contain only integer 0/1 values")
        checked_labels.append(label)
    if sum(checked_labels) in (0, len(checked_labels)):
        raise ValueError("development CV requires both target classes")
    if any(
        not isinstance(group_id, str)
        or len(group_id) != 64
        or any(char not in "0123456789abcdef" for char in group_id)
        for group_id in group_ids
    ):
        raise ValueError("group IDs must be lowercase SHA-256 canonical-vector digests")
    groups = sorted(set(group_ids))
    if len(groups) < n_splits:
        raise ValueError("at least five distinct canonical groups are required")

    splitter = StratifiedGroupKFold(n_splits=n_splits, shuffle=True, random_state=seed)
    group_array = list(group_ids)
    all_indices = set(range(len(checked_labels)))
    validation_seen: list[int] = []
    fold_assignments: list[FoldAssignment] = []
    for fold_number, (train_array, validation_array) in enumerate(
        splitter.split([0] * len(checked_labels), checked_labels, group_array),
        start=1,
    ):
        train_indices = tuple(int(index) for index in train_array)
        validation_indices = tuple(int(index) for index in validation_array)
        train_set = set(train_indices)
        validation_set = set(validation_indices)
        if train_set & validation_set:
            raise AssertionError("a row appears in both train and validation fold")
        if train_set | validation_set != all_indices:
            raise AssertionError("fold train/validation does not cover the development rows")
        train_groups = {group_array[index] for index in train_indices}
        validation_groups = {group_array[index] for index in validation_indices}
        if train_groups & validation_groups:
            raise ValueError("canonical duplicate group crosses a CV fold")
        train_positive_rows = sum(checked_labels[index] for index in train_indices)
        validation_positive_rows = sum(checked_labels[index] for index in validation_indices)
        if train_positive_rows in (0, len(train_indices)) or validation_positive_rows in (
            0,
            len(validation_indices),
        ):
            raise ValueError("each CV train/validation fold must contain both target classes")
        validation_seen.extend(validation_indices)
        fold_assignments.append(
            FoldAssignment(
                fold_index=fold_number,
                train_indices=train_indices,
                validation_indices=validation_indices,
                train_rows=len(train_indices),
                validation_rows=len(validation_indices),
                train_positive_rows=train_positive_rows,
                validation_positive_rows=validation_positive_rows,
                train_group_count=len(train_groups),
                validation_group_count=len(validation_groups),
                train_indices_sha256=_index_hash(train_indices),
                validation_indices_sha256=_index_hash(validation_indices),
            )
        )
    if sorted(validation_seen) != list(range(len(checked_labels))):
        raise AssertionError("every development row must appear in validation exactly once")

    groups_digest = hashlib.sha256(
        json.dumps(list(group_ids), separators=(",", ":")).encode("ascii")
    ).hexdigest()
    manifest_without_hash = {
        "schema_version": "gmsc-development-folds.v1",
        "algorithm": "StratifiedGroupKFold",
        "n_splits": n_splits,
        "seed": seed,
        "rows": len(checked_labels),
        "positive_rows": sum(checked_labels),
        "group_count": len(groups),
        "group_ids_sha256": groups_digest,
        "folds": [
            {
                "fold_index": fold.fold_index,
                "train_indices": list(fold.train_indices),
                "validation_indices": list(fold.validation_indices),
                "train_rows": fold.train_rows,
                "validation_rows": fold.validation_rows,
                "train_positive_rows": fold.train_positive_rows,
                "validation_positive_rows": fold.validation_positive_rows,
                "train_group_count": fold.train_group_count,
                "validation_group_count": fold.validation_group_count,
                "train_indices_sha256": fold.train_indices_sha256,
                "validation_indices_sha256": fold.validation_indices_sha256,
            }
            for fold in fold_assignments
        ],
    }
    manifest_digest = hashlib.sha256(_canonical_json(manifest_without_hash)).hexdigest()
    return DevelopmentFoldManifest(
        schema_version="gmsc-development-folds.v1",
        algorithm="StratifiedGroupKFold",
        n_splits=n_splits,
        seed=seed,
        rows=len(checked_labels),
        positive_rows=sum(checked_labels),
        group_count=len(groups),
        group_ids_sha256=groups_digest,
        folds=tuple(fold_assignments),
        manifest_sha256=manifest_digest,
    )


def write_private_fold_manifest(
    manifest: DevelopmentFoldManifest,
    destination: Path,
) -> str:
    """Write row-index assignments under a private (0700/0600) artifact root."""

    if destination.is_symlink():
        raise ValueError("fold manifest destination must not be a symbolic link")
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if destination.parent.is_symlink() or stat.S_IMODE(destination.parent.stat().st_mode) & 0o077:
        raise PermissionError("fold manifest directory must be private (0700)")
    payload = _canonical_json(manifest.private_payload()) + b"\n"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(destination, flags, 0o600)
    try:
        remaining = memoryview(payload)
        while remaining:
            written = os.write(fd, remaining)
            if written <= 0:
                raise OSError("short write while persisting fold manifest")
            remaining = remaining[written:]
        os.fsync(fd)
    finally:
        os.close(fd)
    return hashlib.sha256(payload).hexdigest()


def _strict_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate fold manifest key: {key}")
        result[key] = value
    return result


def read_private_fold_manifest(
    source: Path,
    labels: Sequence[int],
    group_ids: Sequence[str],
) -> DevelopmentFoldManifest:
    """Load a private frozen manifest and verify its data/fold binding.

    The supplied labels and opaque canonical group IDs must come from the same
    approved development pack. No split regeneration or data-row access is
    performed by this verifier.
    """

    if source.is_symlink() or not source.is_file():
        raise ValueError("fold manifest must be a regular, non-symlink file")
    if source.parent.is_symlink() or stat.S_IMODE(source.parent.stat().st_mode) & 0o077:
        raise PermissionError("fold manifest parent directory must be private (0700)")
    if stat.S_IMODE(source.stat().st_mode) & 0o077:
        raise PermissionError("fold manifest must be private (0600)")
    try:
        payload = json.loads(source.read_text(encoding="utf-8"), object_pairs_hook=_strict_pairs)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError("fold manifest is invalid JSON") from exc
    if not isinstance(payload, dict) or set(payload) != {
        "schema_version",
        "algorithm",
        "n_splits",
        "seed",
        "rows",
        "positive_rows",
        "group_count",
        "group_ids_sha256",
        "folds",
        "manifest_sha256",
    }:
        raise ValueError("fold manifest has an unsupported schema")
    digest_payload = dict(payload)
    recorded_digest = digest_payload.pop("manifest_sha256")
    actual_digest = hashlib.sha256(_canonical_json(digest_payload)).hexdigest()
    if recorded_digest != actual_digest:
        raise ValueError("fold manifest SHA-256 mismatch")
    if payload["schema_version"] != "gmsc-development-folds.v1":
        raise ValueError("unsupported fold manifest version")
    if payload["algorithm"] != "StratifiedGroupKFold" or payload["n_splits"] != DEFAULT_N_SPLITS:
        raise ValueError("fold manifest algorithm or fold count differs from the preregistration")
    if payload["seed"] != DEFAULT_SEED:
        raise ValueError("fold manifest seed differs from the preregistration")
    if len(labels) == 0 or len(labels) != len(group_ids) or payload["rows"] != len(labels):
        raise ValueError("fold manifest is bound to a different development pack size")
    checked_labels: list[int] = []
    for label in labels:
        if isinstance(label, bool) or not isinstance(label, int) or label not in (0, 1):
            raise ValueError("labels must contain only integer 0/1 values")
        checked_labels.append(label)
    if payload["positive_rows"] != sum(checked_labels):
        raise ValueError("fold manifest target prevalence binding does not match the pack")
    if any(
        not isinstance(group_id, str)
        or len(group_id) != 64
        or any(char not in "0123456789abcdef" for char in group_id)
        for group_id in group_ids
    ):
        raise ValueError("group IDs must be lowercase SHA-256 canonical-vector digests")
    group_count = len(set(group_ids))
    group_digest = hashlib.sha256(
        json.dumps(list(group_ids), separators=(",", ":")).encode("ascii")
    ).hexdigest()
    if payload["group_count"] != group_count or payload["group_ids_sha256"] != group_digest:
        raise ValueError("fold manifest canonical group binding does not match the pack")
    if not isinstance(payload["folds"], list) or len(payload["folds"]) != DEFAULT_N_SPLITS:
        raise ValueError("fold manifest must contain exactly five folds")

    all_indices = set(range(len(checked_labels)))
    validation_seen: list[int] = []
    folds: list[FoldAssignment] = []
    expected_fold_keys = {
        "fold_index",
        "train_indices",
        "validation_indices",
        "train_rows",
        "validation_rows",
        "train_positive_rows",
        "validation_positive_rows",
        "train_group_count",
        "validation_group_count",
        "train_indices_sha256",
        "validation_indices_sha256",
    }
    for fold_number, fold in enumerate(payload["folds"], start=1):
        if not isinstance(fold, dict) or set(fold) != expected_fold_keys:
            raise ValueError("fold entry has an unsupported schema")
        if fold["fold_index"] != fold_number:
            raise ValueError("fold indices must be numbered 1 through 5")
        train_raw = fold["train_indices"]
        validation_raw = fold["validation_indices"]
        if not isinstance(train_raw, list) or not isinstance(validation_raw, list):
            raise ValueError("fold row indices must be arrays")
        if any(isinstance(i, bool) or not isinstance(i, int) for i in train_raw + validation_raw):
            raise ValueError("fold row indices must be integers")
        train_indices = tuple(train_raw)
        validation_indices = tuple(validation_raw)
        if len(set(train_indices)) != len(train_indices) or len(set(validation_indices)) != len(
            validation_indices
        ):
            raise ValueError("fold row indices contain duplicates")
        train_set = set(train_indices)
        validation_set = set(validation_indices)
        if train_set & validation_set or train_set | validation_set != all_indices:
            raise ValueError("fold train/validation indices do not partition the development pack")
        if any(
            index < 0 or index >= len(checked_labels)
            for index in train_indices + validation_indices
        ):
            raise ValueError("fold row index is outside the development pack")
        train_groups = {group_ids[index] for index in train_indices}
        validation_groups = {group_ids[index] for index in validation_indices}
        if train_groups & validation_groups:
            raise ValueError("canonical duplicate group crosses a frozen CV fold")
        train_positive_rows = sum(checked_labels[index] for index in train_indices)
        validation_positive_rows = sum(checked_labels[index] for index in validation_indices)
        values = (
            len(train_indices),
            len(validation_indices),
            train_positive_rows,
            validation_positive_rows,
            len(train_groups),
            len(validation_groups),
            _index_hash(train_indices),
            _index_hash(validation_indices),
        )
        recorded = (
            fold["train_rows"],
            fold["validation_rows"],
            fold["train_positive_rows"],
            fold["validation_positive_rows"],
            fold["train_group_count"],
            fold["validation_group_count"],
            fold["train_indices_sha256"],
            fold["validation_indices_sha256"],
        )
        if values != recorded:
            raise ValueError("fold manifest aggregate/index digest does not match its indices")
        if train_positive_rows in (0, len(train_indices)) or validation_positive_rows in (
            0,
            len(validation_indices),
        ):
            raise ValueError("each CV train/validation fold must contain both target classes")
        validation_seen.extend(validation_indices)
        folds.append(
            FoldAssignment(
                fold_index=fold_number,
                train_indices=train_indices,
                validation_indices=validation_indices,
                train_rows=len(train_indices),
                validation_rows=len(validation_indices),
                train_positive_rows=train_positive_rows,
                validation_positive_rows=validation_positive_rows,
                train_group_count=len(train_groups),
                validation_group_count=len(validation_groups),
                train_indices_sha256=values[6],
                validation_indices_sha256=values[7],
            )
        )
    if sorted(validation_seen) != list(range(len(checked_labels))):
        raise ValueError("each development row must appear in validation exactly once")

    return DevelopmentFoldManifest(
        schema_version=payload["schema_version"],
        algorithm=payload["algorithm"],
        n_splits=payload["n_splits"],
        seed=payload["seed"],
        rows=payload["rows"],
        positive_rows=payload["positive_rows"],
        group_count=payload["group_count"],
        group_ids_sha256=payload["group_ids_sha256"],
        folds=tuple(folds),
        manifest_sha256=recorded_digest,
    )
