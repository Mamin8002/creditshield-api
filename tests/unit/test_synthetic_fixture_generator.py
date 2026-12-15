"""Tests for deterministic, synthetic-only feature fixture generation."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import pytest

_GENERATOR_PATH = Path(__file__).resolve().parents[2] / "scripts" / "generate_synthetic_fixtures.py"
_SPEC = importlib.util.spec_from_file_location("synthetic_fixture_generator", _GENERATOR_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_GENERATOR = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = _GENERATOR
_SPEC.loader.exec_module(_GENERATOR)

CASE_NAMES = _GENERATOR.CASE_NAMES
FEATURE_KEYS = _GENERATOR.FEATURE_KEYS
SCHEMA_VERSION = _GENERATOR.SCHEMA_VERSION
generate_rows = _GENERATOR.generate_rows
write_fixtures = _GENERATOR.write_fixtures


def test_generation_is_deterministic_and_contains_all_demo_cases() -> None:
    first = generate_rows(seed=42, row_count=12)
    second = generate_rows(seed=42, row_count=12)

    assert first == second
    assert {row["fixture_case"] for row in first} == set(CASE_NAMES)


def test_feature_objects_have_exact_keys_and_strict_bounded_values() -> None:
    rows = generate_rows(seed=7, row_count=40)
    for row in rows:
        assert set(row) == {"fixture_case", "features"}
        features = row["features"]
        assert set(features) == set(FEATURE_KEYS)
        assert 0.0 <= features["RevolvingUtilizationOfUnsecuredLines"] <= 3.0
        assert 0.0 <= features["DebtRatio"] <= 8.0
        assert 18 <= features["age"] <= 90
        for key in (
            "NumberOfTime30-59DaysPastDueNotWorse",
            "NumberOfOpenCreditLinesAndLoans",
            "NumberOfTimes90DaysLate",
            "NumberRealEstateLoansOrLines",
            "NumberOfTime60-89DaysPastDueNotWorse",
        ):
            assert type(features[key]) is int
            assert features[key] >= 0
        assert features["NumberOfTime30-59DaysPastDueNotWorse"] <= 8
        assert features["NumberOfOpenCreditLinesAndLoans"] <= 30
        assert features["NumberOfTimes90DaysLate"] <= 6
        assert features["NumberRealEstateLoansOrLines"] <= 8
        assert features["NumberOfTime60-89DaysPastDueNotWorse"] <= 8
        for key in ("MonthlyIncome", "NumberOfDependents"):
            assert features[key] is None or type(features[key]) is int
        assert features["MonthlyIncome"] is None or 0 <= features["MonthlyIncome"] <= 300_000
        assert features["NumberOfDependents"] is None or 0 <= features["NumberOfDependents"] <= 8
        if row["fixture_case"] == "limited":
            assert features["MonthlyIncome"] is None
            assert features["NumberOfDependents"] is None
        else:
            assert features["MonthlyIncome"] is not None
            assert features["NumberOfDependents"] is not None
        assert "label" not in row and "target" not in row


def test_manifest_records_metadata_and_content_hash(tmp_path: Path) -> None:
    output = tmp_path / "rows.jsonl"
    written, manifest_path = write_fixtures(output=str(output), seed=11, row_count=8)

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert written == output
    assert manifest == {
        "synthetic": True,
        "seed": 11,
        "row_count": 8,
        "schema_version": SCHEMA_VERSION,
        "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
    }
    assert len(output.read_text(encoding="utf-8").splitlines()) == 8


def test_existing_output_or_manifest_requires_force(tmp_path: Path) -> None:
    output = tmp_path / "rows.jsonl"
    write_fixtures(output=str(output), seed=1, row_count=4)
    original = output.read_bytes()

    with pytest.raises(FileExistsError):
        write_fixtures(output=str(output), seed=2, row_count=4)
    assert output.read_bytes() == original

    write_fixtures(output=str(output), seed=2, row_count=4, force=True)
    assert output.read_bytes() != original


@pytest.mark.parametrize("bad_path", ["../escape.jsonl", "nested/../escape.jsonl", ""])
def test_output_path_rejects_traversal_and_empty_values(tmp_path: Path, bad_path: str) -> None:
    with pytest.raises(ValueError):
        write_fixtures(output=bad_path, seed=1, row_count=4)


def test_output_path_rejects_symlink_parent(tmp_path: Path) -> None:
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    link_dir = tmp_path / "linked"
    link_dir.symlink_to(real_dir, target_is_directory=True)

    with pytest.raises(ValueError, match="symbolic link"):
        write_fixtures(output=str(link_dir / "rows.jsonl"), seed=1, row_count=4)


def test_row_count_must_include_each_case_and_be_bounded() -> None:
    with pytest.raises(ValueError):
        generate_rows(seed=1, row_count=3)
    with pytest.raises(ValueError):
        generate_rows(seed=1, row_count=10_001)
