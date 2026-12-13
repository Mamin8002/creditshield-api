"""Shared test fixtures for synthetic-only checks."""

from __future__ import annotations

from typing import Any

FEATURES: dict[str, Any] = {
    "RevolvingUtilizationOfUnsecuredLines": 0.94,
    "age": 34,
    "NumberOfTime30-59DaysPastDueNotWorse": 3,
    "DebtRatio": 0.72,
    "MonthlyIncome": 85000,
    "NumberOfOpenCreditLinesAndLoans": 7,
    "NumberOfTimes90DaysLate": 1,
    "NumberRealEstateLoansOrLines": 1,
    "NumberOfTime60-89DaysPastDueNotWorse": 2,
    "NumberOfDependents": 2,
}
