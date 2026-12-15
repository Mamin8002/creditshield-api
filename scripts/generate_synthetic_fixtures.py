"""Generate bounded, deterministic CreditShield feature fixtures (never labels)."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import random
import stat
import sys
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "creditshield.synthetic-features.v1"
CASE_NAMES = ("good", "limited", "disputed", "unavailable")
FEATURE_KEYS = (
    "RevolvingUtilizationOfUnsecuredLines",
    "age",
    "NumberOfTime30-59DaysPastDueNotWorse",
    "DebtRatio",
    "MonthlyIncome",
    "NumberOfOpenCreditLinesAndLoans",
    "NumberOfTimes90DaysLate",
    "NumberRealEstateLoansOrLines",
    "NumberOfTime60-89DaysPastDueNotWorse",
    "NumberOfDependents",
)


def _features(rng: random.Random, case: str) -> dict[str, int | float | None]:
    """Return a conservative synthetic subset of the strict ten-field schema."""
    return {
        "RevolvingUtilizationOfUnsecuredLines": round(rng.uniform(0.0, 3.0), 4),
        "age": rng.randint(18, 90),
        "NumberOfTime30-59DaysPastDueNotWorse": rng.randint(0, 8),
        "DebtRatio": round(rng.uniform(0.0, 8.0), 4),
        "MonthlyIncome": None if case == "limited" else rng.randint(0, 300_000),
        "NumberOfOpenCreditLinesAndLoans": rng.randint(0, 30),
        "NumberOfTimes90DaysLate": rng.randint(0, 6),
        "NumberRealEstateLoansOrLines": rng.randint(0, 8),
        "NumberOfTime60-89DaysPastDueNotWorse": rng.randint(0, 8),
        "NumberOfDependents": None if case == "limited" else rng.randint(0, 8),
    }


def generate_rows(*, seed: int, row_count: int) -> list[dict[str, Any]]:
    """Build deterministic synthetic-only examples with no outcome/target labels."""
    if row_count < len(CASE_NAMES) or row_count > 10_000:
        raise ValueError("row_count must be between 4 and 10000")
    rng = random.Random(seed)
    rows: list[dict[str, Any]] = []
    for index in range(row_count):
        case = CASE_NAMES[index % len(CASE_NAMES)]
        rows.append({"fixture_case": case, "features": _features(rng, case)})
    return rows


def _validate_output_path(raw_path: str) -> Path:
    candidate = Path(raw_path).expanduser()
    if not raw_path.strip() or ".." in candidate.parts:
        raise ValueError("output path must be explicit and must not contain '..'")
    absolute = candidate if candidate.is_absolute() else Path.cwd() / candidate
    current = Path(absolute.anchor)
    for part in absolute.parts[1:-1]:
        current = current / part
        if current.is_symlink():
            raise ValueError("output path must not traverse a symbolic link")
    parent = absolute.parent
    if not parent.exists() or not parent.is_dir():
        raise ValueError("output directory must already exist")
    if absolute.exists() and absolute.is_symlink():
        raise ValueError("output file must not be a symbolic link")
    return absolute


def _write_file(path: Path, payload: bytes, *, force: bool) -> None:
    flags = os.O_WRONLY | os.O_CREAT
    flags |= os.O_TRUNC if force else os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(path, flags, stat.S_IRUSR | stat.S_IWUSR)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        with contextlib.suppress(OSError):
            path.unlink()
        raise


def write_fixtures(
    *, output: str, seed: int, row_count: int, force: bool = False
) -> tuple[Path, Path]:
    """Write JSONL rows and a sibling manifest, refusing overwrite by default."""
    destination = _validate_output_path(output)
    manifest_path = destination.with_name(destination.name + ".manifest.json")
    if manifest_path.is_symlink():
        raise ValueError("manifest path must not be a symbolic link")
    if not force and (destination.exists() or manifest_path.exists()):
        raise FileExistsError("output or manifest already exists; pass --force to overwrite")

    rows = generate_rows(seed=seed, row_count=row_count)
    content = "".join(
        json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
        for row in rows
    ).encode("utf-8")
    manifest = {
        "synthetic": True,
        "seed": seed,
        "row_count": row_count,
        "schema_version": SCHEMA_VERSION,
        "sha256": hashlib.sha256(content).hexdigest(),
    }
    manifest_bytes = (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode("utf-8")

    created_output = False
    try:
        _write_file(destination, content, force=force)
        created_output = True
        _write_file(manifest_path, manifest_bytes, force=force)
    except BaseException:
        if created_output and not force:
            destination.unlink(missing_ok=True)
        raise
    return destination, manifest_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, help="explicit JSONL output path")
    parser.add_argument("--seed", type=int, default=20261215)
    parser.add_argument("--rows", type=int, default=40)
    parser.add_argument("--force", action="store_true", help="replace existing output and manifest")
    args = parser.parse_args(argv)
    try:
        output_path, manifest_path = write_fixtures(
            output=args.output, seed=args.seed, row_count=args.rows, force=args.force
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"Wrote {args.rows} synthetic rows to {output_path}")
    print(f"Manifest: {manifest_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
