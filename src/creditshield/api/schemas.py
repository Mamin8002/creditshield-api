"""Strict transport models for the versioned CreditShield integration contract.

These models define and validate the contract surface. They do not implement the
application workflows represented by the contract-only OpenAPI operations.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictFloat,
    StrictInt,
    StringConstraints,
    model_validator,
)

StrictNumber = StrictInt | StrictFloat
NonNegativeCount = Annotated[StrictInt, Field(ge=0)]
OpaqueId = Annotated[str, StringConstraints(min_length=1, max_length=128)]
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
FeatureName = Literal[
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
]
DisclosureMode = Literal["FACTS_ONLY", "INDEPENDENT", "VERIFIED"]
ExplanationStatus = Literal["COMPLETED", "LIMITED"]
ReviewState = Literal[
    "CREATED",
    "QUEUED",
    "DELIVERED",
    "IN_REVIEW",
    "ADDITIONAL_INFO_REQUIRED",
    "RESOLVED",
    "REJECTED",
    "CANCELLED",
]


class StrictTransportModel(BaseModel):
    """Base class: reject unknown properties and implicit type coercion."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        allow_inf_nan=False,
        populate_by_name=False,
    )


class DecisionFeatures(StrictTransportModel):
    """The exact ten-field model vector; trusted metadata is never part of it."""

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


class BankReasonReference(StrictTransportModel):
    """A bank-owned code reference, not client-ready text or a trusted reason yet."""

    code: Annotated[str, StringConstraints(min_length=1, max_length=96)]
    catalog_version: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    source_record_ref: Annotated[str, StringConstraints(min_length=1, max_length=160)]
    title: Annotated[str, StringConstraints(min_length=1, max_length=240)] | None = None
    explanation: Annotated[str, StringConstraints(min_length=1, max_length=2000)] | None = None
    observed_at: AwareDatetime | None = Field(default=None, strict=False)
    resource_version: Annotated[str, StringConstraints(min_length=1, max_length=100)] | None = None
    permission_id: Annotated[str, StringConstraints(min_length=1, max_length=80)] | None = None

    @model_validator(mode="after")
    def validate_disclosure_metadata(self) -> BankReasonReference:
        values = (
            self.title,
            self.explanation,
            self.observed_at,
            self.resource_version,
            self.permission_id,
        )
        if any(value is not None for value in values) and any(
            value is None or (isinstance(value, str) and not value.strip()) for value in values
        ):
            raise ValueError("official reason disclosure metadata must be complete and non-empty")
        if self.title is not None and not self.title.strip():
            raise ValueError("official reason title must not be empty")
        if self.explanation is not None and not self.explanation.strip():
            raise ValueError("official reason explanation must not be empty")
        return self


class FeatureEvidenceReference(StrictTransportModel):
    """Opaque bank provenance for one exact feature field; contains no feature value."""

    field: FeatureName
    source_ref: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    observed_at: AwareDatetime = Field(strict=False)
    resource_version: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    permission_id: Annotated[str, StringConstraints(min_length=1, max_length=80)]
    catalog_version: Annotated[str, StringConstraints(min_length=1, max_length=64)] | None = None
    title: Annotated[str, StringConstraints(min_length=1, max_length=240)] | None = None
    explanation: Annotated[str, StringConstraints(min_length=1, max_length=2000)] | None = None
    unit: Literal["percent"] | None = None

    @model_validator(mode="after")
    def validate_disclosure_metadata(self) -> FeatureEvidenceReference:
        values = (self.catalog_version, self.title, self.explanation)
        if any(value is not None for value in values) and any(
            value is None or (isinstance(value, str) and not value.strip()) for value in values
        ):
            raise ValueError(
                "feature disclosure metadata requires catalog_version, title and explanation"
            )
        if self.unit is not None and self.catalog_version is None:
            raise ValueError("feature unit requires complete disclosure metadata")
        if self.title is not None and not self.title.strip():
            raise ValueError("feature title must not be empty")
        if self.explanation is not None and not self.explanation.strip():
            raise ValueError("feature explanation must not be empty")
        if self.unit == "percent" and self.field not in {
            "DebtRatio",
            "RevolvingUtilizationOfUnsecuredLines",
        }:
            raise ValueError("percent is only supported for ratio feature fields")
        return self


class AdditionalAmount(StrictTransportModel):
    """A bank-supplied amount with an explicit meaning and currency."""

    amount_type: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    amount: Annotated[StrictInt, Field(ge=0)] | Annotated[StrictFloat, Field(ge=0)]
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]


class TrustedDecisionMetadata(StrictTransportModel):
    """Bank-attested decision metadata, kept outside the feature vector."""

    decision_outcome: Literal["DECLINED"]
    external_decision_id: OpaqueId | None = Field(
        default=None,
        description="Stable bank-side decision identity; required by the approved usage profile.",
    )
    decision_at: AwareDatetime | None = Field(
        default=None,
        description="Bank decision time. Never inferred from CreditShield received_at.",
        strict=False,
    )
    source_system: Annotated[str, StringConstraints(min_length=1, max_length=96)]
    official_reason_refs: list[BankReasonReference] = Field(default_factory=list, max_length=64)
    additional_amounts: list[AdditionalAmount] = Field(default_factory=list, max_length=64)
    feature_evidence: list[FeatureEvidenceReference] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def validate_feature_evidence(self) -> TrustedDecisionMetadata:
        fields = [item.field for item in self.feature_evidence]
        if len(fields) != len(set(fields)):
            raise ValueError("feature_evidence must not contain duplicate fields")
        reason_codes = [item.code for item in self.official_reason_refs]
        reason_refs = [item.source_record_ref for item in self.official_reason_refs]
        if len(reason_codes) != len(set(reason_codes)) or len(reason_refs) != len(set(reason_refs)):
            raise ValueError(
                "official_reason_refs must not contain duplicate codes or source references"
            )
        display_catalog_versions = {
            item.catalog_version for item in self.feature_evidence if item.title is not None
        } | {item.catalog_version for item in self.official_reason_refs if item.title is not None}
        if len(display_catalog_versions) > 1:
            raise ValueError(
                "displayable features and official reasons must use one catalog_version"
            )
        return self


class DecisionContextCreateRequest(StrictTransportModel):
    """Immutable context registration; tenant and integration are derived from auth."""

    schema_version: Literal["decision-context.v1"]
    data_hash: Sha256
    subject_ref: Annotated[str, StringConstraints(min_length=1, max_length=160)] = Field(
        description="Pseudonymous bank-side subject reference; no direct borrower identity."
    )
    subject_binding_ref: Annotated[str, StringConstraints(min_length=1, max_length=160)] = Field(
        description="Bank-attested subject binding used for client delivery authorization."
    )
    product_code: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    profile_version: Annotated[str, StringConstraints(min_length=1, max_length=96)]
    target_operation: Literal["REGISTER_DECISION", "REVISE_DECISION"]
    related_decision_id: OpaqueId | None = None
    trusted_metadata: TrustedDecisionMetadata

    @model_validator(mode="after")
    def validate_operation_binding(self) -> DecisionContextCreateRequest:
        if self.target_operation == "REVISE_DECISION" and self.related_decision_id is None:
            raise ValueError("related_decision_id is required for REVISE_DECISION")
        if (
            self.target_operation == "REGISTER_DECISION"
            and "related_decision_id" in self.model_fields_set
        ):
            raise ValueError("related_decision_id is forbidden for REGISTER_DECISION")
        return self


class DecisionContextCreateResponse(StrictTransportModel):
    id: OpaqueId
    schema_version: Literal["decision-context.v1"]
    context_version: Annotated[StrictInt, Field(ge=1)]
    data_hash: Sha256
    target_operation: Literal["REGISTER_DECISION", "REVISE_DECISION"]
    subject_binding_status: Literal["VERIFIED", "UNVERIFIED"]
    registered_at: AwareDatetime


class DecisionCreatedResponse(StrictTransportModel):
    id: OpaqueId
    revision_id: OpaqueId
    revision_version: Literal[1]
    data_hash: Sha256
    received_at: AwareDatetime


class DecisionRevisionRequest(StrictTransportModel):
    previous_revision_id: OpaqueId
    expected_version: Annotated[StrictInt, Field(ge=1)]
    reason_code: Annotated[str, StringConstraints(min_length=1, max_length=96)]
    features: DecisionFeatures


class DecisionRevisionResponse(StrictTransportModel):
    decision_id: OpaqueId
    revision_id: OpaqueId
    revision_version: Annotated[StrictInt, Field(ge=2)]
    superseded_revision_id: OpaqueId
    data_hash: Sha256
    received_at: AwareDatetime


class ExplanationAcceptedResponse(StrictTransportModel):
    id: OpaqueId
    decision_id: OpaqueId
    revision_id: OpaqueId
    revision_version: Annotated[StrictInt, Field(ge=1)]
    status: Literal["QUEUED"]
    accepted_at: AwareDatetime


class OfficialReasonProjection(StrictTransportModel):
    code: Annotated[str, StringConstraints(min_length=1, max_length=96)]
    title: Annotated[str, StringConstraints(min_length=1, max_length=240)]
    explanation: Annotated[str, StringConstraints(min_length=1, max_length=2000)]
    evidence_refs: list[OpaqueId] = Field(min_length=1, max_length=32)


class RiskFactorProjection(StrictTransportModel):
    code: Annotated[str, StringConstraints(min_length=1, max_length=96)]
    direction: Literal["INCREASES_RISK", "DECREASES_RISK", "NEUTRAL"]
    title: Annotated[str, StringConstraints(min_length=1, max_length=240)]
    explanation: Annotated[str, StringConstraints(min_length=1, max_length=2000)]
    fact_refs: list[OpaqueId] = Field(min_length=1, max_length=32)


class FactProjection(StrictTransportModel):
    field: FeatureName
    value: StrictNumber | None


class RecommendationProjection(StrictTransportModel):
    code: Annotated[str, StringConstraints(min_length=1, max_length=96)]
    title: Annotated[str, StringConstraints(min_length=1, max_length=240)]
    explanation: Annotated[str, StringConstraints(min_length=1, max_length=2000)]
    related_factor: OpaqueId | None = None
    related_reason: OpaqueId | None = None

    @model_validator(mode="after")
    def require_related_assertion(self) -> RecommendationProjection:
        supplied = {"related_factor", "related_reason"} & self.model_fields_set
        if len(supplied) != 1 or getattr(self, next(iter(supplied)), None) is None:
            raise ValueError("exactly one non-null related reference is required")
        return self


class Capabilities(StrictTransportModel):
    risk_simulation: bool
    bank_decision_simulation: Literal[False]


class ModelApplicability(StrictTransportModel):
    status: Literal["APPLICABLE", "NOT_APPLICABLE", "NOT_EVALUATED"]
    explanation: Annotated[str, StringConstraints(min_length=1, max_length=1000)]


class ExplanationProjectionBase(StrictTransportModel):
    id: OpaqueId
    official_reasons: list[OfficialReasonProjection]
    official_reason_status: Literal["CONFIRMED", "UNAVAILABLE"]
    risk_factors: list[RiskFactorProjection]
    facts: list[FactProjection]
    model_status: Literal["AVAILABLE", "UNAVAILABLE", "NOT_APPLICABLE"]
    model_version: OpaqueId | None
    applicability: ModelApplicability | None
    summary: Annotated[str, StringConstraints(min_length=1, max_length=4000)]
    recommendations: list[RecommendationProjection]
    capabilities: Capabilities

    @model_validator(mode="after")
    def validate_assertion_sources(self) -> ExplanationProjectionBase:
        if self.official_reason_status == "CONFIRMED" and not self.official_reasons:
            raise ValueError("CONFIRMED requires at least one permitted official reason")
        if self.official_reason_status == "UNAVAILABLE" and self.official_reasons:
            raise ValueError("UNAVAILABLE cannot contain official reasons")

        if self.risk_factors and self.model_status != "AVAILABLE":
            raise ValueError("risk factors require an available and applicable model")
        if self.model_status == "AVAILABLE":
            if self.model_version is None:
                raise ValueError("AVAILABLE requires model_version")
            if self.applicability is None or self.applicability.status != "APPLICABLE":
                raise ValueError("AVAILABLE requires APPLICABLE model applicability")
        elif self.model_version is not None:
            raise ValueError("model_version must be null when the model is not available")
        if (
            self.model_status == "NOT_APPLICABLE"
            and self.applicability is not None
            and self.applicability.status != "NOT_APPLICABLE"
        ):
            raise ValueError("NOT_APPLICABLE model status requires matching applicability")

        mode = getattr(self, "mode", "__projection_mode_not_defined__")
        status = getattr(self, "status", "__projection_status_not_defined__")
        if mode == "VERIFIED" and not self.official_reasons:
            raise ValueError("VERIFIED mode requires a permitted official reason")
        if mode == "INDEPENDENT" and (self.official_reasons or not self.risk_factors):
            raise ValueError("INDEPENDENT mode requires risk factors and no official reasons")
        if mode == "FACTS_ONLY":
            if self.official_reasons or self.risk_factors:
                raise ValueError("FACTS_ONLY mode cannot contain official reasons or model factors")
            if not self.facts:
                raise ValueError("FACTS_ONLY mode requires at least one permitted fact")
        if mode is None:
            if status != "LIMITED":
                raise ValueError("mode=null is only valid for a LIMITED projection")
            if (
                self.official_reasons
                or self.risk_factors
                or self.facts
                or self.recommendations
                or self.capabilities.risk_simulation
            ):
                raise ValueError(
                    "mode=null requires an empty assertion set and disabled simulation"
                )
            if self.official_reason_status != "UNAVAILABLE":
                raise ValueError("mode=null requires official_reason_status=UNAVAILABLE")
            if self.summary != "Объяснение сейчас недоступно.":
                raise ValueError("mode=null requires the neutral unavailable summary")
        return self


class CompletedProjection(ExplanationProjectionBase):
    status: Literal["COMPLETED"]
    mode: DisclosureMode


class LimitedProjectionWithMode(ExplanationProjectionBase):
    status: Literal["LIMITED"]
    mode: DisclosureMode


class LimitedProjectionWithoutMode(ExplanationProjectionBase):
    status: Literal["LIMITED"]
    mode: None


class DeliveryEnvelope(StrictTransportModel):
    delivery_id: OpaqueId
    delivery_token: Annotated[str, StringConstraints(min_length=32, max_length=4096)] = Field(
        repr=False
    )
    revision_id: OpaqueId
    result_version: Annotated[StrictInt, Field(ge=1)]
    projection_id: OpaqueId
    rule_version: Annotated[str, StringConstraints(min_length=1, max_length=96)]
    issued_at: AwareDatetime = Field(strict=False)
    expires_at: AwareDatetime = Field(strict=False)

    @model_validator(mode="after")
    def validate_token_window(self) -> DeliveryEnvelope:
        if self.expires_at <= self.issued_at:
            raise ValueError("expires_at must be later than issued_at")
        return self


class ExplanationPendingResponse(StrictTransportModel):
    id: OpaqueId
    decision_id: OpaqueId
    revision_id: OpaqueId
    revision_version: Annotated[StrictInt, Field(ge=1)]
    status: Literal["QUEUED", "RUNNING"]
    terminal: Literal[False]
    poll_after_ms: Annotated[StrictInt, Field(ge=1, le=60000)]


class ExplanationSupersededResponse(StrictTransportModel):
    id: OpaqueId
    decision_id: OpaqueId
    revision_id: OpaqueId
    revision_version: Annotated[StrictInt, Field(ge=1)]
    status: Literal["SUPERSEDED"]
    terminal: Literal[True]


class ExplanationFailedResponse(StrictTransportModel):
    id: OpaqueId
    decision_id: OpaqueId
    revision_id: OpaqueId
    revision_version: Annotated[StrictInt, Field(ge=1)]
    status: Literal["FAILED"]
    terminal: Literal[True]
    code: Literal["COMPUTATION_FAILED"]


class ExplanationCompletedResponse(StrictTransportModel):
    id: OpaqueId
    decision_id: OpaqueId
    revision_id: OpaqueId
    revision_version: Annotated[StrictInt, Field(ge=1)]
    result_version: Annotated[StrictInt, Field(ge=1)]
    status: Literal["COMPLETED"]
    terminal: Literal[True]
    projection: CompletedProjection
    delivery: DeliveryEnvelope | None = None


class ExplanationLimitedWithModeResponse(StrictTransportModel):
    id: OpaqueId
    decision_id: OpaqueId
    revision_id: OpaqueId
    revision_version: Annotated[StrictInt, Field(ge=1)]
    result_version: Annotated[StrictInt, Field(ge=1)]
    status: Literal["LIMITED"]
    terminal: Literal[True]
    projection: LimitedProjectionWithMode
    delivery: DeliveryEnvelope | None = None


class ExplanationLimitedWithoutModeResponse(StrictTransportModel):
    id: OpaqueId
    decision_id: OpaqueId
    revision_id: OpaqueId
    revision_version: Annotated[StrictInt, Field(ge=1)]
    result_version: Annotated[StrictInt, Field(ge=1)]
    status: Literal["LIMITED"]
    terminal: Literal[True]
    projection: LimitedProjectionWithoutMode


class DeliveryReceiptRequest(StrictTransportModel):
    delivery_id: OpaqueId
    delivery_token: Annotated[str, StringConstraints(min_length=32, max_length=4096)] = Field(
        repr=False
    )
    revision_id: OpaqueId
    result_version: Annotated[StrictInt, Field(ge=1)]
    projection_id: OpaqueId
    rule_version: Annotated[str, StringConstraints(min_length=1, max_length=96)]
    issued_at: AwareDatetime = Field(strict=False)
    expires_at: AwareDatetime = Field(strict=False)
    event: Literal["CLIENT_DISPLAYED"]
    displayed_at: AwareDatetime = Field(strict=False)

    @model_validator(mode="after")
    def validate_token_window(self) -> DeliveryReceiptRequest:
        if self.expires_at <= self.issued_at:
            raise ValueError("expires_at must be later than issued_at")
        return self


class DeliveryReceiptResponse(StrictTransportModel):
    receipt_id: OpaqueId
    delivery_id: OpaqueId
    accepted_at: AwareDatetime
    duplicate: bool
    metering_status: Literal["RECORDED", "NOT_ELIGIBLE", "DISABLED"]
    usage_operation_id: OpaqueId | None = None


class FreeQuestionRequest(StrictTransportModel):
    message: Annotated[str, StringConstraints(min_length=1, max_length=4000)]
    dialog_id: OpaqueId | None = None
    expected_dialog_version: Annotated[StrictInt, Field(ge=1)] | None = None

    @model_validator(mode="after")
    def validate_dialog_precondition(self) -> FreeQuestionRequest:
        _validate_dialog_version(self.dialog_id, self.expected_dialog_version)
        return self


class TypedQuestionParameters(StrictTransportModel):
    calculation_code: Annotated[str, StringConstraints(min_length=1, max_length=96)] | None = None
    field: FeatureName | None = None


class TypedQuestionRequest(StrictTransportModel):
    intent: Literal["REASON", "CALCULATION", "ACTIONS", "DISPUTED_DATA"]
    parameters: TypedQuestionParameters = Field(default_factory=TypedQuestionParameters)
    dialog_id: OpaqueId | None = None
    expected_dialog_version: Annotated[StrictInt, Field(ge=1)] | None = None

    @model_validator(mode="after")
    def validate_typed_intent(self) -> TypedQuestionRequest:
        _validate_dialog_version(self.dialog_id, self.expected_dialog_version)
        if self.intent == "CALCULATION" and self.parameters.calculation_code is None:
            raise ValueError("calculation_code is required for CALCULATION")
        if self.intent != "CALCULATION" and "calculation_code" in self.parameters.model_fields_set:
            raise ValueError("calculation_code is only valid for CALCULATION")
        if self.intent == "DISPUTED_DATA" and self.parameters.field is None:
            raise ValueError("field is required for DISPUTED_DATA")
        if self.intent != "DISPUTED_DATA" and "field" in self.parameters.model_fields_set:
            raise ValueError("field is only valid for DISPUTED_DATA")
        if self.intent == "CALCULATION" and "field" in self.parameters.model_fields_set:
            raise ValueError("field is only valid for DISPUTED_DATA")
        if (
            self.intent == "DISPUTED_DATA"
            and "calculation_code" in self.parameters.model_fields_set
        ):
            raise ValueError("calculation_code is only valid for CALCULATION")
        return self


def _validate_dialog_version(dialog_id: str | None, expected_version: int | None) -> None:
    if dialog_id is not None and expected_version is None:
        raise ValueError("expected_dialog_version is required when dialog_id is supplied")
    if dialog_id is None and expected_version is not None:
        raise ValueError("expected_dialog_version requires dialog_id")


class QuestionResponse(StrictTransportModel):
    dialog_id: OpaqueId
    message_id: OpaqueId
    dialog_version: Annotated[StrictInt, Field(ge=1)]
    decision_id: OpaqueId
    revision_id: OpaqueId
    answer_status: Literal["ANSWERED", "TOPICS_SUGGESTED", "UNAVAILABLE"]
    intent_source: Literal["local_llm", "template"]
    answer: Annotated[str, StringConstraints(min_length=1, max_length=4000)] | None = None
    available_topics: list[Annotated[str, StringConstraints(min_length=1, max_length=96)]]

    @model_validator(mode="after")
    def validate_answer_shape(self) -> QuestionResponse:
        if self.answer_status == "ANSWERED":
            if self.answer is None or self.available_topics:
                raise ValueError("ANSWERED requires an answer and no suggested topics")
        elif self.answer_status == "TOPICS_SUGGESTED":
            if self.answer is not None or not self.available_topics:
                raise ValueError("TOPICS_SUGGESTED requires topics and no answer")
        elif self.answer is not None or self.available_topics:
            raise ValueError("UNAVAILABLE must not contain an answer or suggested topics")
        return self


class ScenarioChanges(StrictTransportModel):
    revolving_utilization: StrictNumber | None = Field(
        default=None, alias="RevolvingUtilizationOfUnsecuredLines"
    )
    age: NonNegativeCount | None = None
    delinquency_30_59: NonNegativeCount | None = Field(
        default=None, alias="NumberOfTime30-59DaysPastDueNotWorse"
    )
    debt_ratio: StrictNumber | None = Field(default=None, alias="DebtRatio")
    monthly_income: StrictNumber | None = Field(default=None, alias="MonthlyIncome")
    open_credit_lines: NonNegativeCount | None = Field(
        default=None, alias="NumberOfOpenCreditLinesAndLoans"
    )
    delinquency_90_plus: NonNegativeCount | None = Field(
        default=None, alias="NumberOfTimes90DaysLate"
    )
    real_estate_loans: NonNegativeCount | None = Field(
        default=None, alias="NumberRealEstateLoansOrLines"
    )
    delinquency_60_89: NonNegativeCount | None = Field(
        default=None, alias="NumberOfTime60-89DaysPastDueNotWorse"
    )
    dependents: NonNegativeCount | None = Field(default=None, alias="NumberOfDependents")

    @model_validator(mode="after")
    def validate_patch(self) -> ScenarioChanges:
        if not self.model_fields_set:
            raise ValueError("at least one scenario change is required")
        for field_name in self.model_fields_set:
            if getattr(self, field_name) is None and field_name not in {
                "monthly_income",
                "dependents",
            }:
                raise ValueError(f"{field_name} does not allow null")
        return self


class ScenarioCreateRequest(StrictTransportModel):
    base_revision_id: OpaqueId
    base_revision_version: Annotated[StrictInt, Field(ge=1)]
    changes: ScenarioChanges


class ScenarioResponse(StrictTransportModel):
    id: OpaqueId
    decision_id: OpaqueId
    revision_id: OpaqueId
    base_revision_version: Annotated[StrictInt, Field(ge=1)]
    status: Literal["SUPPORTED", "UNSUPPORTED"]
    code: Literal["SCENARIO_UNSUPPORTED"] | None = None
    explanation: Annotated[str, StringConstraints(min_length=1, max_length=4000)]
    changed_fields: list[FeatureName]

    @model_validator(mode="after")
    def validate_status_code(self) -> ScenarioResponse:
        if self.status == "SUPPORTED" and self.code is not None:
            raise ValueError("SUPPORTED scenario must not include an unsupported code")
        if self.status == "UNSUPPORTED" and self.code != "SCENARIO_UNSUPPORTED":
            raise ValueError("UNSUPPORTED scenario requires SCENARIO_UNSUPPORTED code")
        return self


class DialogMessage(StrictTransportModel):
    id: OpaqueId
    role: Literal["USER", "ASSISTANT"]
    content: Annotated[str, StringConstraints(min_length=1, max_length=4000)]
    created_at: AwareDatetime


class DialogResponse(StrictTransportModel):
    id: OpaqueId
    explanation_id: OpaqueId
    decision_id: OpaqueId
    revision_id: OpaqueId
    revision_version: Annotated[StrictInt, Field(ge=1)]
    historical: bool
    version: Annotated[StrictInt, Field(ge=1)]
    messages: list[DialogMessage]


class ReviewCreateRequest(StrictTransportModel):
    category: Literal["DATA_INCORRECT", "EXPLANATION_DISPUTED"]
    reason_code: Annotated[str, StringConstraints(min_length=1, max_length=96)]
    disputed_fields: list[FeatureName] = Field(default_factory=list, max_length=10)
    message: Annotated[str, StringConstraints(min_length=1, max_length=4000)] | None = None


class ReviewEventRequest(StrictTransportModel):
    event_id: OpaqueId
    event_version: Annotated[StrictInt, Field(ge=1)]
    expected_state_version: Annotated[StrictInt, Field(ge=1)]
    occurred_at: AwareDatetime = Field(strict=False)
    event_type: Literal["STATE_CHANGED", "RECONCILIATION_CONFIRMED"]
    target_state: (
        Literal[
            "DELIVERED",
            "IN_REVIEW",
            "ADDITIONAL_INFO_REQUIRED",
            "RESOLVED",
            "REJECTED",
            "CANCELLED",
        ]
        | None
    ) = None
    authoritative_state: ReviewState | None = None
    authoritative_state_version: Annotated[StrictInt, Field(ge=1)] | None = None
    reason_code: Annotated[str, StringConstraints(min_length=1, max_length=96)] | None = None
    external_reference: Annotated[str, StringConstraints(min_length=1, max_length=160)] | None = (
        None
    )

    @model_validator(mode="after")
    def validate_event_shape(self) -> ReviewEventRequest:
        if self.event_type == "STATE_CHANGED":
            if self.target_state is None:
                raise ValueError("target_state is required for STATE_CHANGED")
            if {
                "authoritative_state",
                "authoritative_state_version",
            } & self.model_fields_set:
                raise ValueError("authoritative state is only valid for reconciliation")
        else:
            if self.authoritative_state is None or self.authoritative_state_version is None:
                raise ValueError("authoritative state and version are required for reconciliation")
            if "target_state" in self.model_fields_set:
                raise ValueError("target_state is forbidden for reconciliation")
        return self


class ReviewCreatedResponse(StrictTransportModel):
    id: OpaqueId
    decision_id: OpaqueId
    revision_id: OpaqueId
    state: Literal["CREATED"]
    state_version: Literal[1]
    created_at: AwareDatetime


class ReviewHistoryEntry(StrictTransportModel):
    state: ReviewState
    state_version: Annotated[StrictInt, Field(ge=1)]
    occurred_at: AwareDatetime
    source: Literal["CREDITSHIELD", "BANK"]


class ReviewResponse(StrictTransportModel):
    id: OpaqueId
    decision_id: OpaqueId
    revision_id: OpaqueId
    state: ReviewState
    state_version: Annotated[StrictInt, Field(ge=1)]
    created_at: AwareDatetime
    updated_at: AwareDatetime
    history: list[ReviewHistoryEntry]


class ReviewEventAcceptedResponse(StrictTransportModel):
    review_id: OpaqueId
    event_id: OpaqueId
    state: ReviewState
    state_version: Annotated[StrictInt, Field(ge=1)]
    duplicate: bool
    accepted_at: AwareDatetime


class ApiFieldError(StrictTransportModel):
    path: Annotated[str, StringConstraints(min_length=1, max_length=256)]
    code: Annotated[str, StringConstraints(min_length=1, max_length=96)]


class ApiErrorResponse(StrictTransportModel):
    """Safe error envelope; never echoes submitted values or foreign object IDs."""

    code: Annotated[str, StringConstraints(min_length=1, max_length=96)]
    detail: Annotated[str, StringConstraints(min_length=1, max_length=1000)]
    trace_id: OpaqueId
    field_errors: list[ApiFieldError] = Field(default_factory=list, max_length=20)


class HealthResponse(StrictTransportModel):
    status: Literal["live", "ready"]


class ExplanationReadyEvent(StrictTransportModel):
    schema_version: Literal["creditshield.explanation-ready.v1"]
    event_id: OpaqueId
    event_type: Literal["explanation.ready"]
    organization_ref: OpaqueId
    decision_id: OpaqueId
    revision_id: OpaqueId
    result_version: Annotated[StrictInt, Field(ge=1)]
    occurred_at: AwareDatetime


class UsageRecordedEvent(StrictTransportModel):
    schema_version: Literal["creditshield.usage-recorded.v1"]
    event_id: OpaqueId
    event_type: Literal["usage.recorded"]
    organization_ref: OpaqueId
    usage_operation_id: OpaqueId
    decision_id: OpaqueId
    receipt_id: OpaqueId
    delivery_id: OpaqueId
    usage_unit: Literal["DECISION"]
    mode: DisclosureMode
    explanation_status: ExplanationStatus
    rule_version: Annotated[str, StringConstraints(min_length=1, max_length=96)]
    occurred_at: AwareDatetime


# Contract proposal only. The bank/product owners still have to approve role and
# terminal-state semantics; these transitions are not executed by the current API.
REVIEW_ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "CREATED": frozenset({"QUEUED", "CANCELLED"}),
    "QUEUED": frozenset({"DELIVERED", "CANCELLED"}),
    "DELIVERED": frozenset({"IN_REVIEW", "REJECTED", "CANCELLED"}),
    "IN_REVIEW": frozenset({"ADDITIONAL_INFO_REQUIRED", "RESOLVED", "REJECTED", "CANCELLED"}),
    "ADDITIONAL_INFO_REQUIRED": frozenset({"IN_REVIEW", "REJECTED", "CANCELLED"}),
    "RESOLVED": frozenset(),
    "REJECTED": frozenset(),
    "CANCELLED": frozenset(),
}
