from copy import deepcopy

import pytest

from conftest import FEATURES
from creditshield.domain.features import FEATURE_KEYS
from creditshield.domain.grouped_split import (
    check_split_leakage,
    grouped_stratified_split,
)


def _raw_row(index: int, target: int) -> dict[str, str]:
    row: dict[str, str] = {}
    for offset, name in enumerate(FEATURE_KEYS):
        value = FEATURES[name]
        if value is None:
            row[name] = ""
        elif isinstance(value, float):
            row[name] = str(value + index / 1000 + offset / 10000)
        else:
            row[name] = str(value + index + offset)
    row["SeriousDlqin2yrs"] = str(target)
    row["Unnamed: 0"] = str(index + 1)
    return row


def _fixture_rows(count: int = 120) -> list[dict[str, str]]:
    return [_raw_row(index, int(index % 10 == 0)) for index in range(count)]


def test_grouped_split_is_reproducible_stratified_and_covers_each_row_once() -> None:
    rows = _fixture_rows()
    first = grouped_stratified_split(rows, seed=7331)
    second = grouped_stratified_split(rows, seed=7331)

    assert first == second
    splits = first.indices_by_split()
    sets = {name: set(indices) for name, indices in splits.items()}
    assert not (sets["development"] & sets["calibration"])
    assert not (sets["development"] & sets["final"])
    assert not (sets["calibration"] & sets["final"])
    assert set.union(*sets.values()) == set(range(len(rows)))
    assert first.development.rows == 84
    assert first.calibration.rows == 18
    assert first.final.rows == 18
    assert first.leakage.raw_vectors_crossing_splits == 0
    assert first.leakage.canonical_vectors_crossing_splits == 0
    assert first.leakage.rows_missing_from_split == 0
    assert all(
        stats.positives > 0 and stats.negatives > 0
        for stats in (
            first.development,
            first.calibration,
            first.final,
        )
    )


def test_raw_and_canonical_duplicate_vectors_never_cross_splits() -> None:
    rows = _fixture_rows(60)
    duplicate = deepcopy(rows[0])
    duplicate["RevolvingUtilizationOfUnsecuredLines"] = (
        rows[0]["RevolvingUtilizationOfUnsecuredLines"] + "0"
    )
    duplicate["SeriousDlqin2yrs"] = "1"
    rows.append(duplicate)
    exact_duplicate = deepcopy(rows[1])
    exact_duplicate["SeriousDlqin2yrs"] = "1"
    rows.append(exact_duplicate)

    result = grouped_stratified_split(rows, seed=42)
    assignment = {
        row_index: split_name
        for split_name, indices in result.indices_by_split().items()
        for row_index in indices
    }

    assert assignment[0] == assignment[60]
    assert assignment[1] == assignment[61]
    assert result.duplicates.raw_duplicate_rows == 1
    assert result.duplicates.canonical_duplicate_rows == 2
    assert result.duplicates.canonical_groups_with_raw_variants == 1
    assert result.leakage.raw_vectors_crossing_splits == 0
    assert result.leakage.canonical_vectors_crossing_splits == 0


def test_na_and_empty_missing_tokens_share_the_same_canonical_group() -> None:
    rows = _fixture_rows(60)
    first = deepcopy(rows[0])
    second = deepcopy(rows[0])
    first["MonthlyIncome"] = "NA"
    second["MonthlyIncome"] = ""
    second["SeriousDlqin2yrs"] = "1"
    rows[0] = first
    rows.append(second)

    result = grouped_stratified_split(rows, seed=42)
    assignment = {
        row_index: split_name
        for split_name, indices in result.indices_by_split().items()
        for row_index in indices
    }

    assert assignment[0] == assignment[60]
    assert result.duplicates.canonical_groups_with_raw_variants >= 1
    assert result.leakage.canonical_vectors_crossing_splits == 0


def test_raw_grouping_policy_reports_canonical_leakage_for_sensitivity_only() -> None:
    rows = _fixture_rows(120)
    numeric_variant = deepcopy(rows[0])
    numeric_variant["RevolvingUtilizationOfUnsecuredLines"] += "0"
    rows.append(numeric_variant)

    raw_result = grouped_stratified_split(rows, seed=1, grouping_policy="raw")
    canonical_result = grouped_stratified_split(rows, seed=1, grouping_policy="canonical")

    assert raw_result.leakage.raw_vectors_crossing_splits == 0
    assert canonical_result.leakage.raw_vectors_crossing_splits == 0
    assert canonical_result.leakage.canonical_vectors_crossing_splits == 0

    duplicate_rows = _fixture_rows(12)
    numeric_variant = deepcopy(duplicate_rows[0])
    numeric_variant["RevolvingUtilizationOfUnsecuredLines"] += "0"
    duplicate_rows.append(numeric_variant)
    sensitivity_leakage = check_split_leakage(
        duplicate_rows,
        {
            "development": tuple(range(0, 6)),
            "calibration": tuple(range(6, 9)) + (12,),
            "final": tuple(range(9, 12)),
        },
        allow_canonical_crossings=True,
    )
    assert sensitivity_leakage.raw_vectors_crossing_splits == 0
    assert sensitivity_leakage.canonical_vectors_crossing_splits == 1


def test_unknown_grouping_policy_is_rejected() -> None:
    with pytest.raises(ValueError, match="grouping_policy"):
        grouped_stratified_split(_fixture_rows(), seed=1, grouping_policy="borrower")


def test_leakage_check_rejects_a_canonical_duplicate_split_across_groups() -> None:
    rows = _fixture_rows(12)
    duplicate = deepcopy(rows[0])
    duplicate["RevolvingUtilizationOfUnsecuredLines"] += "0"
    rows.append(duplicate)

    with pytest.raises(ValueError, match="duplicate feature vectors"):
        check_split_leakage(
            rows,
            {
                "development": tuple(range(0, 6)),
                "calibration": tuple(range(6, 9)) + (12,),
                "final": tuple(range(9, 12)),
            },
        )


def test_split_rejects_bad_target_and_non_numeric_features() -> None:
    rows = _fixture_rows(12)
    bad_target = deepcopy(rows)
    bad_target[0]["SeriousDlqin2yrs"] = "2"
    with pytest.raises(ValueError, match="binary"):
        grouped_stratified_split(bad_target, seed=1)

    bad_feature = deepcopy(rows)
    bad_feature[0]["DebtRatio"] = "not-a-number"
    with pytest.raises(ValueError, match="non-numeric"):
        grouped_stratified_split(bad_feature, seed=1)


def test_split_requires_enough_distinct_groups() -> None:
    rows = _fixture_rows(2)
    with pytest.raises(ValueError, match="three distinct"):
        grouped_stratified_split(rows, seed=1)


def test_split_fails_closed_when_grouping_cannot_preserve_both_classes() -> None:
    rows = _fixture_rows(30)
    for row in rows:
        row["SeriousDlqin2yrs"] = "0"
    rows[0]["SeriousDlqin2yrs"] = "1"

    with pytest.raises(ValueError, match="both classes"):
        grouped_stratified_split(rows, seed=17)
