"""Transport schemas only. Domain entities will be introduced in P2."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt

StrictNumber = StrictInt | StrictFloat
NonNegativeCount = Annotated[StrictInt, Field(ge=0)]


class DecisionFeatures(BaseModel):
    """Exact ten-field request vector from the technical specification §4.1."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        allow_inf_nan=False,
    )

    revolving_utilization: StrictNumber = Field(alias="RevolvingUtilizationOfUnsecuredLines")
    age: NonNegativeCount
    delinquency_30_59: NonNegativeCount = Field(alias="NumberOfTime30-59DaysPastDueNotWorse")
    debt_ratio: StrictNumber = Field(alias="DebtRatio")
    monthly_income: StrictNumber | None = Field(alias="MonthlyIncome")
    open_credit_lines: NonNegativeCount = Field(alias="NumberOfOpenCreditLinesAndLoans")
    delinquency_90_plus: NonNegativeCount = Field(alias="NumberOfTimes90DaysLate")
    real_estate_loans: NonNegativeCount = Field(alias="NumberRealEstateLoansOrLines")
    delinquency_60_89: NonNegativeCount = Field(alias="NumberOfTime60-89DaysPastDueNotWorse")
    dependents: NonNegativeCount | None = Field(alias="NumberOfDependents")


class ApiErrorResponse(BaseModel):
    """Stable machine-readable error envelope; never contains request values."""

    model_config = ConfigDict(extra="forbid")

    code: str
    detail: str
    trace_id: str
    fields: list[str] | None = None


class HealthResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["live", "ready"]
