"""Deterministic grouped/stratified splitting without model-library state."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from math import isfinite

from creditshield.domain.features import FEATURE_KEYS

TARGET_KEY = "SeriousDlqin2yrs"
SPLIT_NAMES = ("development", "calibration", "final")
DEFAULT_SPLIT_RATIOS = (0.70, 0.15, 0.15)


@dataclass(frozen=True, slots=True)
class _Group:
    key: tuple[str | None, ...]
    row_indices: tuple[int, ...]
    positives: int
    negatives: int

    @property
    def size(self) -> int:
        return len(self.row_indices)

    @property
    def digest(self) -> str:
        payload = json.dumps(self.key, ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class SplitStats:
    rows: int
    positives: int
    negatives: int
    prevalence: float


@dataclass(frozen=True, slots=True)
class DuplicateStats:
    raw_unique_vectors: int
    canonical_unique_vectors: int
    raw_duplicate_rows: int
    canonical_duplicate_rows: int
    raw_duplicate_groups: int
    canonical_duplicate_groups: int
    canonical_groups_with_raw_variants: int


@dataclass(frozen=True, slots=True)
class LeakageStats:
    raw_vectors_crossing_splits: int
    canonical_vectors_crossing_splits: int
    rows_missing_from_split: int
    duplicate_row_assignments: int


@dataclass(frozen=True, slots=True)
class GroupedSplitResult:
    seed: int
    ratios: tuple[float, float, float]
    development_indices: tuple[int, ...]
    calibration_indices: tuple[int, ...]
    final_indices: tuple[int, ...]
    development: SplitStats
    calibration: SplitStats
    final: SplitStats
    duplicates: DuplicateStats
    leakage: LeakageStats
    group_count: int

    def indices_by_split(self) -> dict[str, tuple[int, ...]]:
        return {
            "development": self.development_indices,
            "calibration": self.calibration_indices,
            "final": self.final_indices,
        }


def _canonical_number(token: str | None) -> str | None:
    if token is None or token.strip().upper() in {"", "NA"}:
        return None
    try:
        number = Decimal(token.strip())
    except InvalidOperation as exc:
        raise ValueError(f"non-numeric feature token: {token!r}") from exc
    if not number.is_finite():
        raise ValueError("non-finite feature token")
    if number == 0:
        return "0"
    return format(number.normalize(), "f")


def _row_tokens(row: Mapping[str, object], keys: Sequence[str]) -> tuple[str | None, ...]:
    missing = set(keys) - set(row)
    if missing:
        raise ValueError(f"row is missing required feature columns: {sorted(missing)}")
    tokens: list[str | None] = []
    for key in keys:
        value = row.get(key)
        if value is None:
            tokens.append(None)
        elif isinstance(value, str):
            tokens.append(value)
        else:
            raise ValueError(f"{key} must be a raw CSV token string or null")
    return tuple(tokens)


def canonical_feature_group_ids(
    records: Sequence[Mapping[str, object]],
) -> tuple[str, ...]:
    """Return opaque SHA-256 group IDs for complete canonical feature vectors.

    The digest excludes target and any source row index. It can therefore be
    stored in experiment metadata without persisting raw feature values.
    Equal numeric vectors (including lexical forms such as 0.94/0.940) receive
    the same group ID.
    """

    result: list[str] = []
    for row in records:
        raw = _row_tokens(row, FEATURE_KEYS)
        canonical = tuple(_canonical_number(token) for token in raw)
        payload = json.dumps(canonical, ensure_ascii=False, separators=(",", ":"))
        result.append(hashlib.sha256(payload.encode("utf-8")).hexdigest())
    return tuple(result)


def _target(row: Mapping[str, object]) -> int:
    value = row.get(TARGET_KEY)
    if isinstance(value, bool) or not isinstance(value, str | int) or value not in ("0", "1", 0, 1):
        raise ValueError(f"{TARGET_KEY} must be binary 0/1")
    return int(value)


def _split_stats(indices: Sequence[int], targets: Sequence[int]) -> SplitStats:
    positives = sum(targets[index] for index in indices)
    rows = len(indices)
    negatives = rows - positives
    return SplitStats(
        rows=rows,
        positives=positives,
        negatives=negatives,
        prevalence=positives / rows if rows else 0.0,
    )


def _assignment_cost(
    counts: Sequence[Sequence[int]],
    targets: Sequence[Sequence[float]],
) -> float:
    total = 0.0
    for split_index in range(3):
        for dimension in range(3):
            expected = targets[split_index][dimension]
            observed = counts[split_index][dimension]
            scale = max(expected, 1.0)
            total += ((observed - expected) / scale) ** 2
    return total


def check_split_leakage(
    records: Sequence[Mapping[str, object]],
    split_indices: Mapping[str, Sequence[int]],
    *,
    allow_canonical_crossings: bool = False,
) -> LeakageStats:
    """Assert row, raw-vector and canonical-vector disjointness across splits."""

    if TARGET_KEY in FEATURE_KEYS:
        raise AssertionError("target must never be part of the model feature vector")
    if set(split_indices) != set(SPLIT_NAMES):
        raise ValueError(f"split keys must be exactly {SPLIT_NAMES}")
    owners: dict[int, str] = {}
    duplicate_row_assignments = 0
    for split_name, indices in split_indices.items():
        for index in indices:
            if index < 0 or index >= len(records):
                raise ValueError("split contains an out-of-range row index")
            if index in owners:
                duplicate_row_assignments += 1
            else:
                owners[index] = split_name
    rows_missing = len(records) - len(owners)
    if rows_missing or duplicate_row_assignments:
        raise ValueError("split rows must be assigned exactly once")

    raw_owners: dict[tuple[str | None, ...], set[str]] = defaultdict(set)
    canonical_owners: dict[tuple[str | None, ...], set[str]] = defaultdict(set)
    for index, row in enumerate(records):
        owner = owners[index]
        raw = _row_tokens(row, FEATURE_KEYS)
        canonical = tuple(_canonical_number(token) for token in raw)
        raw_owners[raw].add(owner)
        canonical_owners[canonical].add(owner)

    raw_crossings = sum(len(split_names) > 1 for split_names in raw_owners.values())
    canonical_crossings = sum(len(split_names) > 1 for split_names in canonical_owners.values())
    if raw_crossings or (canonical_crossings and not allow_canonical_crossings):
        raise ValueError("raw or canonical duplicate feature vectors cross data splits")
    return LeakageStats(
        raw_vectors_crossing_splits=raw_crossings,
        canonical_vectors_crossing_splits=canonical_crossings,
        rows_missing_from_split=rows_missing,
        duplicate_row_assignments=duplicate_row_assignments,
    )


def grouped_stratified_split(
    records: Sequence[Mapping[str, object]],
    *,
    seed: int,
    ratios: tuple[float, float, float] = DEFAULT_SPLIT_RATIOS,
    grouping_policy: str = "canonical",
) -> GroupedSplitResult:
    """Group canonical duplicate vectors, then allocate groups by class counts.

    Input records must contain the ten raw feature tokens and the binary target.
    The unnamed source index is intentionally ignored. Raw lexical duplicates
    and canonical numeric duplicates are measured separately. Groups are built
    on canonical vectors by default, so neither kind of duplicate can cross a
    split. ``grouping_policy="raw"`` exists only for preregistered sensitivity
    analysis; it preserves exact raw-token groups and reports canonical
    duplicates which cross between splits instead of raising.
    """

    if grouping_policy not in {"raw", "canonical"}:
        raise ValueError("grouping_policy must be 'raw' or 'canonical'")

    if not records:
        raise ValueError("cannot split an empty dataset")
    if len(ratios) != 3 or any(not isfinite(item) or item <= 0 for item in ratios):
        raise ValueError("ratios must contain three finite positive values")
    if abs(sum(ratios) - 1.0) > 1e-9:
        raise ValueError("split ratios must sum to 1")

    canonical_rows: dict[tuple[str | None, ...], list[int]] = defaultdict(list)
    raw_rows: dict[tuple[str | None, ...], list[int]] = defaultdict(list)
    raw_to_canonical: dict[tuple[str | None, ...], tuple[str | None, ...]] = {}
    raw_counts: dict[tuple[str | None, ...], int] = defaultdict(int)
    targets: list[int] = []
    for index, row in enumerate(records):
        raw = _row_tokens(row, FEATURE_KEYS)
        canonical = tuple(_canonical_number(token) for token in raw)
        raw_counts[raw] += 1
        raw_to_canonical[raw] = canonical
        raw_rows[raw].append(index)
        canonical_rows[canonical].append(index)
        targets.append(_target(row))

    groups: list[_Group] = []
    raw_variants_by_canonical: dict[tuple[str | None, ...], set[tuple[str | None, ...]]] = (
        defaultdict(set)
    )
    for raw, canonical in raw_to_canonical.items():
        raw_variants_by_canonical[canonical].add(raw)
    grouping_rows = canonical_rows if grouping_policy == "canonical" else raw_rows
    for key, row_indices in grouping_rows.items():
        positives = sum(targets[index] for index in row_indices)
        groups.append(
            _Group(
                key=key,
                row_indices=tuple(row_indices),
                positives=positives,
                negatives=len(row_indices) - positives,
            )
        )
    if len(groups) < 3:
        raise ValueError("at least three distinct canonical feature groups are required")

    total_rows = len(records)
    total_positives = sum(targets)
    total_negatives = total_rows - total_positives
    dimension_totals = (total_rows, total_positives, total_negatives)
    desired = [[ratio * float(total) for total in dimension_totals] for ratio in ratios]
    counts = [[0, 0, 0] for _ in range(3)]
    assigned: list[list[int]] = [[], [], []]

    def group_order(group: _Group) -> tuple[int, int, bytes]:
        randomizer = hashlib.sha256(f"{seed}:{group.digest}".encode("ascii")).digest()
        return (-max(group.positives, group.negatives), -group.size, randomizer)

    for group in sorted(groups, key=group_order):
        dimensions = (group.size, group.positives, group.negatives)
        candidates: list[tuple[float, bytes, int]] = []
        for split_index in range(3):
            counts[split_index] = [
                counts[split_index][dimension] + dimensions[dimension] for dimension in range(3)
            ]
            cost = _assignment_cost(counts, desired)
            counts[split_index] = [
                counts[split_index][dimension] - dimensions[dimension] for dimension in range(3)
            ]
            tie = hashlib.sha256(f"{seed}:{group.digest}:{split_index}".encode("ascii")).digest()
            candidates.append((cost, tie, split_index))
        _, _, selected = min(candidates)
        counts[selected] = [
            counts[selected][dimension] + dimensions[dimension] for dimension in range(3)
        ]
        assigned[selected].extend(group.row_indices)

    split_indices = [tuple(sorted(indices)) for indices in assigned]
    all_indices = [index for indices in split_indices for index in indices]
    if sorted(all_indices) != list(range(total_rows)):
        raise AssertionError("split assignment must contain every input row exactly once")
    split_stats = [_split_stats(indices, targets) for indices in split_indices]
    if any(stats.rows == 0 for stats in split_stats):
        raise ValueError(
            "group constraints prevent a non-empty development/calibration/final split"
        )
    if any(stats.positives == 0 or stats.negatives == 0 for stats in split_stats):
        raise ValueError(
            "group constraints prevent both classes from appearing in every split; "
            "do not fall back to row-level splitting"
        )

    def duplicate_group_count(counts_by_signature: Mapping[tuple[str | None, ...], int]) -> int:
        return sum(count > 1 for count in counts_by_signature.values())

    duplicates = DuplicateStats(
        raw_unique_vectors=len(raw_counts),
        canonical_unique_vectors=len(canonical_rows),
        raw_duplicate_rows=total_rows - len(raw_counts),
        canonical_duplicate_rows=total_rows - len(canonical_rows),
        raw_duplicate_groups=duplicate_group_count(raw_counts),
        canonical_duplicate_groups=sum(len(indices) > 1 for indices in canonical_rows.values()),
        canonical_groups_with_raw_variants=sum(
            len(variants) > 1 for variants in raw_variants_by_canonical.values()
        ),
    )
    split_mapping = dict(zip(SPLIT_NAMES, split_indices, strict=True))
    leakage = check_split_leakage(
        records,
        split_mapping,
        allow_canonical_crossings=grouping_policy == "raw",
    )
    return GroupedSplitResult(
        seed=seed,
        ratios=ratios,
        development_indices=split_indices[0],
        calibration_indices=split_indices[1],
        final_indices=split_indices[2],
        development=split_stats[0],
        calibration=split_stats[1],
        final=split_stats[2],
        duplicates=duplicates,
        leakage=leakage,
        group_count=len(groups),
    )
