"""Deterministic GMSC feature transformation shared by training and serving.

This module deliberately does not fit imputers, scalers, encoders, or outlier
thresholds. Learned preprocessing belongs inside each training fold and must
be serialized with the resulting model bundle.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from math import isfinite

from creditshield.domain.features import FEATURE_KEYS

FEATURE_PIPELINE_VERSION = "gmsc-feature-pipeline-v1"

COUNT_FEATURES: tuple[str, ...] = (
    "age",
    "NumberOfTime30-59DaysPastDueNotWorse",
    "NumberOfOpenCreditLinesAndLoans",
    "NumberOfTimes90DaysLate",
    "NumberRealEstateLoansOrLines",
    "NumberOfTime60-89DaysPastDueNotWorse",
    "NumberOfDependents",
)
DELINQUENCY_FEATURES: tuple[str, ...] = (
    "NumberOfTime30-59DaysPastDueNotWorse",
    "NumberOfTimes90DaysLate",
    "NumberOfTime60-89DaysPastDueNotWorse",
)
NULLABLE_FEATURES = frozenset({"MonthlyIncome", "NumberOfDependents"})
SPECIAL_DELINQUENCY_CODES = frozenset({96, 98})

MODEL_FEATURE_KEYS: tuple[str, ...] = (
    *FEATURE_KEYS,
    "MonthlyIncome__is_missing",
    "MonthlyIncome__is_zero",
    "NumberOfDependents__is_missing",
    "age__is_zero_suspect",
    *(f"{name}__is_special_96" for name in DELINQUENCY_FEATURES),
    *(f"{name}__is_special_98" for name in DELINQUENCY_FEATURES),
)

NumericValue = int | float
TransformedValue = NumericValue | None


@dataclass(frozen=True, slots=True)
class TransformedFeatures:
    """Immutable, ordered model inputs with a pinned transformation version."""

    version: str
    names: tuple[str, ...]
    values: tuple[TransformedValue, ...]

    def as_mapping(self) -> dict[str, TransformedValue]:
        return dict(zip(self.names, self.values, strict=True))


def transform_gmsc_features(features: Mapping[str, object]) -> TransformedFeatures:
    """Apply the same deterministic semantic rules for train-time and serving.

    The ten source fields remain the only accepted inputs. Delinquency values
    96/98 are treated as unresolved special codes, not literal event counts;
    they become null numeric values plus explicit indicators. No clipping,
    imputation, scaling, or learned threshold is applied here.
    """

    if set(features) != set(FEATURE_KEYS):
        missing = sorted(set(FEATURE_KEYS) - set(features))
        extra = sorted(set(features) - set(FEATURE_KEYS))
        raise ValueError(f"feature keys mismatch; missing={missing}, extra={extra}")

    source: dict[str, NumericValue | None] = {}
    for name in FEATURE_KEYS:
        value = features[name]
        if value is None:
            if name not in NULLABLE_FEATURES:
                raise ValueError(f"{name} does not allow null")
            source[name] = None
            continue
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ValueError(f"{name} must be a strict finite number")
        if isinstance(value, float) and not isfinite(value):
            raise ValueError(f"{name} must be a strict finite number")
        if name in COUNT_FEATURES and (not isinstance(value, int) or value < 0):
            raise ValueError(f"{name} must be a non-negative integer")
        source[name] = value

    transformed = dict(source)

    # 96/98 are unresolved data codes in the three delinquency counters.
    # Preserve their meaning as flags, never as 96 or 98 delinquency events.
    for name in DELINQUENCY_FEATURES:
        value = source[name]
        if value in SPECIAL_DELINQUENCY_CODES:
            transformed[name] = None

    income = source["MonthlyIncome"]
    dependents = source["NumberOfDependents"]
    transformed["MonthlyIncome__is_missing"] = int(income is None)
    transformed["MonthlyIncome__is_zero"] = int(income == 0)
    transformed["NumberOfDependents__is_missing"] = int(dependents is None)
    transformed["age__is_zero_suspect"] = int(source["age"] == 0)

    for code in (96, 98):
        suffix = str(code)
        for name in DELINQUENCY_FEATURES:
            transformed[f"{name}__is_special_{suffix}"] = int(source[name] == code)

    return TransformedFeatures(
        version=FEATURE_PIPELINE_VERSION,
        names=MODEL_FEATURE_KEYS,
        values=tuple(transformed[name] for name in MODEL_FEATURE_KEYS),
    )
