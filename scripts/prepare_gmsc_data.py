"""Build hash-bound GMSC staging packs after local admission and access gates pass.

This utility reads the approved training member, data dictionary and the
header of cs-test.csv. Its private directories and file modes are defense in
depth only: they do not establish physical preparation/training/evaluator
trust-zone isolation. Run it only as the separately provisioned preparation
identity after local source/terms admission (BLK-004), physical isolation evidence
(BLK-005), and explicit authorization to proceed. Model Owner approval applies to
the first accepted model, not to each experiment.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import stat
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING
from zipfile import BadZipFile, ZipFile

if TYPE_CHECKING:
    import pandas as pd

from creditshield.adapters.datasets.archive import EXPECTED_ARCHIVE_SHA256, audit_archive
from creditshield.adapters.datasets.preregistration import load_plan, require_gmsc_payload_access
from creditshield.domain.features import FEATURE_KEYS
from creditshield.domain.gmsc_features import DELINQUENCY_FEATURES
from creditshield.domain.grouped_split import (
    SPLIT_NAMES,
    TARGET_KEY,
    GroupedSplitResult,
    canonical_feature_group_ids,
    grouped_stratified_split,
)

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA_ROOT = ROOT / "artifacts" / "private-data" / "gmsc"
EXPECTED_ROWS = 150_000
EXPECTED_POSITIVES = 10_026
EXPECTED_NEGATIVES = 139_974
SOURCE_INDEX_COLUMN = "Unnamed: 0"
PACK_COLUMNS = (*FEATURE_KEYS, TARGET_KEY, "__group_id")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_json(path: Path, payload: object, *, mode: int = 0o600) -> None:
    encoded = (
        json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False).encode(
            "utf-8"
        )
        + b"\n"
    )
    temporary = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        with os.fdopen(fd, "wb", closefd=False) as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
    finally:
        os.close(fd)
    os.replace(temporary, path)
    os.chmod(path, mode)


def _private_directory(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.is_symlink() or not path.is_dir():
        raise ValueError(f"private data zone must be a real directory: {path}")
    os.chmod(path, 0o700)
    if stat.S_IMODE(path.stat().st_mode) != 0o700:
        raise PermissionError(f"private data zone is not mode 0700: {path}")


def _read_xls_dictionary(payload: bytes) -> dict[str, object]:
    import xlrd

    workbook = xlrd.open_workbook(file_contents=payload, on_demand=True)
    sheets: list[dict[str, object]] = []
    try:
        for sheet_name in workbook.sheet_names():
            sheet = workbook.sheet_by_name(sheet_name)
            rows: list[list[str]] = []
            for row_index in range(sheet.nrows):
                values = [str(value).strip() for value in sheet.row_values(row_index)]
                if any(values):
                    rows.append(values)
            sheets.append({"name": sheet_name, "rows": rows})
    finally:
        workbook.release_resources()
    if not sheets:
        raise ValueError("Data Dictionary.xls contains no readable sheets")
    return {"sheet_count": len(sheets), "sheets": sheets}


def _profile(frame: pd.DataFrame, split: GroupedSplitResult) -> dict[str, object]:
    import pandas as pd

    targets = frame[TARGET_KEY].astype("int8")
    special_values = frame.loc[:, list(DELINQUENCY_FEATURES)].apply(pd.to_numeric, errors="coerce")
    special_values = (
        special_values.where(special_values.isin([96, 98]), 0).fillna(0).astype("int16")
    )
    joint_patterns = Counter(
        tuple(int(value) for value in row) for row in special_values.to_numpy()
    )
    profile: dict[str, object] = {
        "rows": int(len(frame)),
        "positive_rows": int(targets.sum()),
        "negative_rows": int(len(frame) - targets.sum()),
        "positive_prevalence": float(targets.mean()),
        "missing_by_feature": {
            key: int(frame[key].replace("", pd.NA).isna().sum()) for key in FEATURE_KEYS
        },
        "special_96_98_by_counter": {
            key: {
                "96": int((pd.to_numeric(frame[key], errors="coerce") == 96).sum()),
                "98": int((pd.to_numeric(frame[key], errors="coerce") == 98).sum()),
            }
            for key in DELINQUENCY_FEATURES
        },
        "joint_special_code_patterns": {
            ",".join(str(value) for value in pattern): count
            for pattern, count in joint_patterns.items()
            if any(pattern)
        },
        "age_zero_rows": int((pd.to_numeric(frame["age"], errors="coerce") == 0).sum()),
        "age_quantiles": {
            str(q): float(pd.to_numeric(frame["age"], errors="coerce").quantile(q))
            for q in (0.0, 0.1, 0.25, 0.5, 0.75, 0.9, 1.0)
        },
        "debt_ratio_quantiles": {
            str(q): float(pd.to_numeric(frame["DebtRatio"], errors="coerce").quantile(q))
            for q in (0.0, 0.5, 0.9, 0.95, 0.99, 1.0)
        },
        "debt_ratio_by_income_state": {},
        "duplicate_statistics": {
            "raw_unique_vectors": split.duplicates.raw_unique_vectors,
            "canonical_unique_vectors": split.duplicates.canonical_unique_vectors,
            "raw_duplicate_rows": split.duplicates.raw_duplicate_rows,
            "canonical_duplicate_rows": split.duplicates.canonical_duplicate_rows,
            "raw_duplicate_groups": split.duplicates.raw_duplicate_groups,
            "canonical_duplicate_groups": split.duplicates.canonical_duplicate_groups,
            "canonical_groups_with_raw_variants": (
                split.duplicates.canonical_groups_with_raw_variants
            ),
        },
        "split_statistics": {
            name: {
                "rows": getattr(split, name).rows,
                "positives": getattr(split, name).positives,
                "negatives": getattr(split, name).negatives,
                "prevalence": getattr(split, name).prevalence,
            }
            for name in SPLIT_NAMES
        },
        "leakage_check": {
            "raw_vectors_crossing_splits": split.leakage.raw_vectors_crossing_splits,
            "canonical_vectors_crossing_splits": split.leakage.canonical_vectors_crossing_splits,
            "rows_missing_from_split": split.leakage.rows_missing_from_split,
            "duplicate_row_assignments": split.leakage.duplicate_row_assignments,
        },
    }
    income = pd.to_numeric(frame["MonthlyIncome"].replace("", pd.NA), errors="coerce")
    debt = pd.to_numeric(frame["DebtRatio"], errors="coerce")
    income_states = {
        "missing": income.isna(),
        "zero": income.eq(0),
        "positive": income.gt(0),
    }
    profile["debt_ratio_by_income_state"] = {
        label: {
            "rows": int(mask.sum()),
            "median_debt_ratio": (
                float(debt[mask].median()) if mask.any() and debt[mask].notna().any() else None
            ),
            "p95_debt_ratio": (
                float(debt[mask].quantile(0.95))
                if mask.any() and debt[mask].notna().any()
                else None
            ),
        }
        for label, mask in income_states.items()
    }
    return profile


def prepare(archive_path: Path, data_root: Path) -> dict[str, object]:
    # This gate runs before even the first ZIP member is opened. A user/project
    # authorization alone cannot replace confirmed source/terms and physical
    # isolation evidence. Model Owner approves the first accepted model, not each run.
    require_gmsc_payload_access(load_plan())
    # Optional data-science dependencies are imported only after the access gate.
    import pandas as pd

    audit = audit_archive(archive_path, expected_sha256=EXPECTED_ARCHIVE_SHA256)
    try:
        with ZipFile(archive_path) as archive:
            training_bytes = archive.read("cs-training.csv")
            dictionary_bytes = archive.read("Data Dictionary.xls")
            with archive.open("cs-test.csv") as test_stream:
                header_line = test_stream.readline().decode("utf-8-sig").rstrip("\r\n")
    except (OSError, BadZipFile, KeyError, UnicodeDecodeError) as exc:
        raise ValueError("could not read the explicitly allowed GMSC members") from exc

    training_sha = _sha256(training_bytes)
    frame = pd.read_csv(io.BytesIO(training_bytes), dtype=str, keep_default_na=False)
    required = set(FEATURE_KEYS) | {TARGET_KEY, SOURCE_INDEX_COLUMN}
    if set(frame.columns) != required or len(frame.columns) != len(required):
        raise ValueError(
            "unexpected GMSC training columns; "
            f"expected {sorted(required)}, got {list(frame.columns)}"
        )
    if len(frame) != EXPECTED_ROWS:
        raise ValueError(f"expected {EXPECTED_ROWS} training rows, got {len(frame)}")
    for feature_name in FEATURE_KEYS:
        frame[feature_name] = frame[feature_name].str.strip().replace({"NA": ""})
    target_numeric = pd.to_numeric(frame[TARGET_KEY], errors="raise")
    if not target_numeric.isin([0, 1]).all():
        raise ValueError("target must contain only binary 0/1 values")
    positives = int(target_numeric.sum())
    negatives = int(len(frame) - positives)
    if (positives, negatives) != (EXPECTED_POSITIVES, EXPECTED_NEGATIVES):
        raise ValueError(
            f"target distribution mismatch: expected ({EXPECTED_POSITIVES}, {EXPECTED_NEGATIVES}), "
            f"got ({positives}, {negatives})"
        )
    frame[TARGET_KEY] = target_numeric.astype("int8")

    test_header = next(csv.reader([header_line]))
    expected_test_columns = {"", TARGET_KEY, *FEATURE_KEYS}
    if (
        not test_header
        or test_header[0] != ""
        or set(test_header) != expected_test_columns
        or len(test_header) != len(expected_test_columns)
    ):
        raise ValueError("cs-test.csv header does not match the expected inference contract")

    raw_records = frame.loc[:, list(FEATURE_KEYS)].to_dict(orient="records")
    for row in raw_records:
        for key in FEATURE_KEYS:
            if row[key] == "":
                row[key] = None
    # Keep one immutable grouping assignment over the exact raw feature vector.
    split = grouped_stratified_split(
        [
            {**row, TARGET_KEY: int(target_numeric.iloc[index])}
            for index, row in enumerate(raw_records)
        ],
        seed=7331,
    )
    raw_only_split = grouped_stratified_split(
        [
            {**row, TARGET_KEY: int(target_numeric.iloc[index])}
            for index, row in enumerate(raw_records)
        ],
        seed=7331,
        grouping_policy="raw",
    )
    canonical_assignments = {
        index: name for name, indices in split.indices_by_split().items() for index in indices
    }
    raw_only_assignments = {
        index: name
        for name, indices in raw_only_split.indices_by_split().items()
        for index in indices
    }
    grouping_sensitivity = {
        "seed": 7331,
        "canonical_grouping": {
            "group_count": split.group_count,
            "split_rows": {name: getattr(split, name).rows for name in SPLIT_NAMES},
            "canonical_vectors_crossing_splits": (split.leakage.canonical_vectors_crossing_splits),
        },
        "raw_token_grouping": {
            "group_count": raw_only_split.group_count,
            "split_rows": {name: getattr(raw_only_split, name).rows for name in SPLIT_NAMES},
            "canonical_vectors_crossing_splits": (
                raw_only_split.leakage.canonical_vectors_crossing_splits
            ),
            "raw_vectors_crossing_splits": raw_only_split.leakage.raw_vectors_crossing_splits,
        },
        "rows_assigned_to_different_split": sum(
            canonical_assignments[index] != raw_only_assignments[index]
            for index in range(len(frame))
        ),
        "selected_policy": "canonical_numeric_full_feature_vector",
        "reason": "raw-token grouping can let numerically equal vectors cross split boundaries",
    }
    group_ids = canonical_feature_group_ids(raw_records)

    _private_directory(data_root)
    training_zone = data_root / "training"
    evaluator_zone = data_root / "evaluator"
    reports_zone = data_root / "reports"
    manifests_zone = data_root / "manifests"
    for zone in (training_zone, evaluator_zone, reports_zone, manifests_zone):
        _private_directory(zone)

    private_frame = frame.loc[:, [*FEATURE_KEYS, TARGET_KEY]].copy()
    private_frame["__group_id"] = group_ids
    split_paths = {
        "development": training_zone / "development.csv",
        "calibration": training_zone / "calibration.csv",
        "final": evaluator_zone / "locked_final.csv",
    }
    split_digests: dict[str, str] = {}
    for name, path in split_paths.items():
        indices = list(split.indices_by_split()[name])
        temporary = path.with_suffix(".csv.tmp")
        private_frame.iloc[indices].loc[:, list(PACK_COLUMNS)].to_csv(
            temporary, index=False, lineterminator="\n"
        )
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
        os.chmod(path, 0o400 if name == "final" else 0o444)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        split_digests[name] = digest

    manifest = {
        "schema_version": "gmsc-data-split-manifest.v1",
        "source_archive_sha256": audit.sha256,
        "training_member_sha256": training_sha,
        "dictionary_member_sha256": _sha256(dictionary_bytes),
        "cs_test_header_sha256": _sha256(header_line.encode("utf-8")),
        "prepared_at": datetime.now(UTC).isoformat(),
        "feature_keys": list(FEATURE_KEYS),
        "target_key": TARGET_KEY,
        "seed": 7331,
        "ratios": {"development": 0.7, "calibration": 0.15, "locked_final": 0.15},
        "split_pack_sha256": split_digests,
        "split_pack_paths": {
            "development": "training/development.csv",
            "calibration": "training/calibration.csv",
            "locked_final": "evaluator/locked_final.csv",
        },
        "split_statistics": {
            name: {
                "rows": getattr(split, name).rows,
                "positives": getattr(split, name).positives,
                "negatives": getattr(split, name).negatives,
                "prevalence": getattr(split, name).prevalence,
            }
            for name in SPLIT_NAMES
        },
        "duplicate_statistics": {
            "raw_unique_vectors": split.duplicates.raw_unique_vectors,
            "canonical_unique_vectors": split.duplicates.canonical_unique_vectors,
            "raw_duplicate_rows": split.duplicates.raw_duplicate_rows,
            "canonical_duplicate_rows": split.duplicates.canonical_duplicate_rows,
            "raw_duplicate_groups": split.duplicates.raw_duplicate_groups,
            "canonical_duplicate_groups": split.duplicates.canonical_duplicate_groups,
            "canonical_groups_with_raw_variants": (
                split.duplicates.canonical_groups_with_raw_variants
            ),
        },
        "grouping_sensitivity": grouping_sensitivity,
        "leakage_check": {
            "raw_vectors_crossing_splits": split.leakage.raw_vectors_crossing_splits,
            "canonical_vectors_crossing_splits": split.leakage.canonical_vectors_crossing_splits,
            "rows_missing_from_split": split.leakage.rows_missing_from_split,
            "duplicate_row_assignments": split.leakage.duplicate_row_assignments,
        },
        "access_policy": {
            "training_zone": ["development.csv", "calibration.csv"],
            "training_must_not_mount": ["source ZIP", "locked_final.csv"],
            "evaluator_zone": ["locked_final.csv"],
            "locked_final_readable_by_training": False,
        },
    }
    manifest_hash = _sha256(
        json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
    )
    manifest["manifest_sha256"] = manifest_hash
    _write_json(manifests_zone / "split_manifest.json", manifest, mode=0o444)
    dictionary = _read_xls_dictionary(dictionary_bytes)
    _write_json(reports_zone / "data_dictionary.json", dictionary)
    profile = _profile(frame, split)
    profile.update(
        {
            "source_archive_sha256": audit.sha256,
            "training_member_sha256": training_sha,
            "dictionary_member_sha256": _sha256(dictionary_bytes),
            "cs_test_header_only_verified": True,
            "cs_test_rows_or_values_read": False,
            "payload_source": "GiveMeSomeCredit.zip / cs-training.csv",
            "research_scope": "LOCAL_HACKATHON_RESEARCH_ONLY",
            "commercial_or_bank_decision_validation": False,
            "grouping_sensitivity": grouping_sensitivity,
        }
    )
    _write_json(reports_zone / "data_profile.json", profile)
    return {
        "status": "PREPARED",
        "data_root": str(data_root),
        "manifest_sha256": manifest_hash,
        "source_archive_sha256": audit.sha256,
        "training_member_sha256": training_sha,
        "split_pack_sha256": split_digests,
        "split_statistics": manifest["split_statistics"],
        "duplicate_statistics": manifest["duplicate_statistics"],
        "leakage_check": manifest["leakage_check"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zip", type=Path, default=ROOT / "GiveMeSomeCredit.zip")
    parser.add_argument("--data-root", type=Path, default=DEFAULT_DATA_ROOT)
    args = parser.parse_args()
    try:
        result = prepare(args.zip, args.data_root)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"status": "REJECTED", "detail": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
