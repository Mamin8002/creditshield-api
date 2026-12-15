from __future__ import annotations

from enum import Enum
from typing import Optional
import math
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


INTEGER_FEATURES = {
    "age",
    "NumberOfTime30-59DaysPastDueNotWorse",
    "NumberOfOpenCreditLinesAndLoans",
    "NumberOfTimes90DaysLate",
    "NumberRealEstateLoansOrLines",
    "NumberOfTime60-89DaysPastDueNotWorse",
    "NumberOfDependents",
}


class CustomerFeatures(BaseModel):
    model_config = ConfigDict(extra="forbid")
    RevolvingUtilizationOfUnsecuredLines: Optional[float] = Field(..., description="Доля использованного необеспеченного возобновляемого лимита.")
    age: Optional[float] = Field(..., ge=0, le=120, description="Возраст в годах.")
    NumberOfTime30_59DaysPastDueNotWorse: Optional[float] = Field(..., alias="NumberOfTime30-59DaysPastDueNotWorse", ge=0)
    DebtRatio: Optional[float] = Field(..., ge=0, description="Коэффициент долговой нагрузки из датасета.")
    MonthlyIncome: Optional[float] = Field(..., ge=0, description="Ежемесячный доход; валюта зависит от исходного источника.")
    NumberOfOpenCreditLinesAndLoans: Optional[float] = Field(..., ge=0)
    NumberOfTimes90DaysLate: Optional[float] = Field(..., ge=0)
    NumberRealEstateLoansOrLines: Optional[float] = Field(..., ge=0)
    NumberOfTime60_89DaysPastDueNotWorse: Optional[float] = Field(..., alias="NumberOfTime60-89DaysPastDueNotWorse", ge=0)
    NumberOfDependents: Optional[float] = Field(..., ge=0)

    @model_validator(mode="after")
    def finite_values(self):
        for name, value in self.model_dump(by_alias=True).items():
            if value is not None and not math.isfinite(value):
                raise ValueError(f"{name} должен быть конечным числом")
            if value is not None and name in INTEGER_FEATURES and not float(value).is_integer():
                raise ValueError(f"{name} должен быть целым числом")
        return self


class ExplainRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={
        "example": {
            "features": {
                "RevolvingUtilizationOfUnsecuredLines": 0.72,
                "age": 43,
                "NumberOfTime30-59DaysPastDueNotWorse": 1,
                "DebtRatio": 0.36,
                "MonthlyIncome": 5200,
                "NumberOfOpenCreditLinesAndLoans": 8,
                "NumberOfTimes90DaysLate": 0,
                "NumberRealEstateLoansOrLines": 1,
                "NumberOfTime60-89DaysPastDueNotWorse": 0,
                "NumberOfDependents": 1
            }
        }
    })
    features: CustomerFeatures


class BankReasonCode(str, Enum):
    """Partner-neutral reason categories; bank-specific codes must be mapped upstream."""

    PAYMENT_HISTORY = "payment_history"
    CREDIT_UTILIZATION = "credit_utilization"
    DEBT_BURDEN = "debt_burden"
    INCOME_VERIFICATION = "income_verification"
    ACTIVE_CREDIT_COMMITMENTS = "active_credit_commitments"
    CREDIT_HISTORY_COMPLETENESS = "credit_history_completeness"
    APPLICATION_DATA = "application_data"


class BankExplainRequest(ExplainRequest):
    model_config = ConfigDict(extra="forbid", json_schema_extra={
        "example": {
            "features": ExplainRequest.model_config["json_schema_extra"]["example"]["features"],
            "official_reason_codes": ["payment_history", "debt_burden"],
        }
    })
    official_reason_codes: list[BankReasonCode] = Field(default_factory=list, max_length=7)

    @field_validator("official_reason_codes")
    @classmethod
    def unique_reason_codes(cls, value):
        if len(set(value)) != len(value):
            raise ValueError("Коды официальных причин не должны повторяться")
        return value


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={
        "example": {
            "dialog_id": "8f9b2d1f-54d8-4668-9011-123456789abc",
            "message": "Что больше всего повлияло на оценку?",
            "feature_changes": {}
        }
    })
    dialog_id: str = Field(..., min_length=16, max_length=64)
    message: str = Field(..., min_length=1, max_length=2000)
    feature_changes: dict[str, float] = Field(default_factory=dict, description="Необязательные точные значения для сценарного пересчёта; ключи — имена 10 признаков.")

    @field_validator("feature_changes")
    @classmethod
    def validate_changes(cls, value):
        allowed = {
            "RevolvingUtilizationOfUnsecuredLines", "age",
            "NumberOfTime30-59DaysPastDueNotWorse", "DebtRatio", "MonthlyIncome",
            "NumberOfOpenCreditLinesAndLoans", "NumberOfTimes90DaysLate",
            "NumberRealEstateLoansOrLines", "NumberOfTime60-89DaysPastDueNotWorse",
            "NumberOfDependents",
        }
        unknown = set(value) - allowed
        if unknown:
            raise ValueError(f"Неизвестные признаки: {', '.join(sorted(unknown))}")
        if any(not math.isfinite(v) or v < 0 for v in value.values()):
            raise ValueError("Изменения должны быть конечными неотрицательными числами")
        fractional = sorted(name for name, number in value.items() if name in INTEGER_FEATURES and not number.is_integer())
        if fractional:
            raise ValueError(f"Целочисленные признаки не могут содержать дроби: {', '.join(fractional)}")
        if "age" in value and value["age"] > 120:
            raise ValueError("Возраст должен быть не больше 120 лет")
        return value
