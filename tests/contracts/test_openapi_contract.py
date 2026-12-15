from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator, ValidationError
from openapi_spec_validator import validate
from pydantic import ValidationError as PydanticValidationError

from creditshield.api.schemas import (
    AdditionalAmount,
    CompletedProjection,
    DecisionContextCreateRequest,
    DecisionFeatures,
    DeliveryEnvelope,
    FreeQuestionRequest,
    LimitedProjectionWithoutMode,
    QuestionResponse,
    RecommendationProjection,
    ReviewEventRequest,
    ScenarioResponse,
    TypedQuestionRequest,
)

ROOT = Path(__file__).resolve().parents[2]
FEATURE_NAMES = {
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
}


@pytest.fixture(scope="module")
def contract() -> dict[str, Any]:
    return json.loads((ROOT / "contracts" / "openapi.json").read_text(encoding="utf-8"))


def _resolve_refs(schema: Any, contract: dict[str, Any]) -> Any:
    """Inline local component refs so standalone JSON Schema validation is deterministic."""

    if isinstance(schema, list):
        return [_resolve_refs(item, contract) for item in schema]
    if not isinstance(schema, dict):
        return schema
    if "$ref" in schema:
        reference = schema["$ref"]
        if not reference.startswith("#/components/"):
            raise AssertionError(f"Unexpected non-local schema reference: {reference}")
        target: Any = contract
        for part in reference.removeprefix("#/").split("/"):
            target = target[part.replace("~1", "/").replace("~0", "~")]
        resolved = _resolve_refs(target, contract)
        siblings = {key: value for key, value in schema.items() if key != "$ref"}
        if not siblings:
            return resolved
        if isinstance(resolved, dict):
            return {**resolved, **_resolve_refs(siblings, contract)}
        return resolved
    return {key: _resolve_refs(value, contract) for key, value in schema.items()}


def _schema_for_component(contract: dict[str, Any], name: str) -> dict[str, Any]:
    return _resolve_refs(contract["components"]["schemas"][name], contract)


def _matches(schema: dict[str, Any], value: Any) -> bool:
    return Draft202012Validator(schema).is_valid(value)


def test_static_openapi_exists_and_uses_unique_operation_ids(contract: dict[str, Any]) -> None:
    assert contract["openapi"] == "3.1.0"
    assert contract["info"]["version"] == "1.0.0"
    operation_ids = [
        operation["operationId"]
        for path in contract["paths"].values()
        for operation in path.values()
    ]
    assert len(operation_ids) == len(set(operation_ids))
    assert {
        "getLiveness",
        "getReadiness",
        "registerDecisionContext",
        "createDecision",
        "createDecisionRevision",
        "createExplanation",
        "getExplanation",
        "createDeliveryReceipt",
        "askExplanationQuestion",
        "getDialog",
        "createScenario",
        "createReview",
        "getReview",
        "acceptReviewEvent",
    } <= set(operation_ids)


def test_openapi_contract_is_valid_openapi_31(contract: dict[str, Any]) -> None:
    validate(contract)


def test_v1_runtime_status_is_declared_per_operation_and_versioned(
    contract: dict[str, Any],
) -> None:
    assert contract["security"] == [{"ServiceBearer": []}]
    expected_runtime_status = {
        "registerDecisionContext": "implemented",
        "createDecision": "implemented",
        "createDecisionRevision": "implemented",
        "createExplanation": "implemented",
        "getExplanation": "partial",
        "createDeliveryReceipt": "partial",
        "askExplanationQuestion": "partial",
        "getDialog": "implemented",
        "createScenario": "partial",
        "createReview": "implemented",
        "getReview": "implemented",
        "acceptReviewEvent": "partial",
    }
    for path, path_item in contract["paths"].items():
        for method, operation in path_item.items():
            if path.startswith("/v1/"):
                assert (
                    operation["x-creditshield-runtime-status"]
                    == expected_runtime_status[operation["operationId"]]
                ), (path, method)
                assert operation["security"] == [{"ServiceBearer": []}]
                assert operation["x-required-permission"]
                for response in operation["responses"].values():
                    assert response["headers"]["API-Version"]["schema"]["const"] == "1"
                    assert "X-Request-ID" in response["headers"]

    assert {
        operation["operationId"]
        for path, path_item in contract["paths"].items()
        if path.startswith("/v1/")
        for operation in path_item.values()
    } == set(expected_runtime_status)

    for path in ("/health/live", "/health/ready"):
        health = contract["paths"][path]["get"]
        assert health["security"] == []
        for response in health["responses"].values():
            assert "API-Version" not in response["headers"]
            assert "X-Request-ID" in response["headers"]


def test_exact_ten_feature_schema_matches_pydantic(contract: dict[str, Any]) -> None:
    schema = contract["components"]["schemas"]["DecisionFeatures"]
    expected = DecisionFeatures.model_json_schema(mode="validation", by_alias=True)
    assert schema == expected
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == FEATURE_NAMES
    assert set(schema["properties"]) == FEATURE_NAMES
    assert set(
        contract["components"]["schemas"]["TrustedDecisionMetadata"]["properties"]
    ).isdisjoint(FEATURE_NAMES)


def test_trusted_context_never_accepts_caller_supplied_tenant(contract: dict[str, Any]) -> None:
    context = _schema_for_component(contract, "DecisionContextCreateRequest")
    assert context["additionalProperties"] is False
    assert "organization_id" not in context["properties"]
    assert "tenant_id" not in context["properties"]
    assert context["properties"]["profile_version"]["type"] == "string"
    assert context["properties"]["data_hash"]["pattern"] == "^[0-9a-f]{64}$"


def test_trusted_context_operation_binding_is_disjoint_and_non_nullable(
    contract: dict[str, Any],
) -> None:
    schema = _schema_for_component(contract, "DecisionContextCreateRequest")
    sample = json.loads(
        (ROOT / "contracts" / "examples" / "decision-context-request.json").read_text()
    )
    assert _matches(schema, sample)
    sample["target_operation"] = "REVISE_DECISION"
    assert not _matches(schema, sample)
    sample["related_decision_id"] = None
    assert not _matches(schema, sample)
    sample["related_decision_id"] = "dec_demo_01"
    assert _matches(schema, sample)
    sample["target_operation"] = "REGISTER_DECISION"
    assert not _matches(schema, sample)


def test_contract_has_strict_revision_precondition(contract: dict[str, Any]) -> None:
    schema = _schema_for_component(contract, "DecisionRevisionRequest")
    assert set(schema["required"]) == {
        "previous_revision_id",
        "expected_version",
        "reason_code",
        "features",
    }
    assert schema["properties"]["expected_version"]["minimum"] == 1
    features_schema = schema["properties"]["features"]
    assert features_schema["additionalProperties"] is False
    assert set(features_schema["required"]) == FEATURE_NAMES


def test_get_explanation_has_disjoint_one_of_status_branches(contract: dict[str, Any]) -> None:
    response_schema = contract["paths"]["/v1/explanations/{explanation_id}"]["get"]["responses"][
        "200"
    ]["content"]["application/json"]["schema"]
    assert response_schema == {"$ref": "#/components/schemas/ExplanationGetResponse"}
    schema = _schema_for_component(contract, "ExplanationGetResponse")
    assert len(schema["oneOf"]) == 5
    limited_branch = next(branch for branch in schema["oneOf"] if "oneOf" in branch)
    branches = [branch for branch in schema["oneOf"] if "oneOf" not in branch]
    branches.extend(limited_branch["oneOf"])
    assert {branch["properties"]["status"].get("const") for branch in branches} == {
        "SUPERSEDED",
        "FAILED",
        "COMPLETED",
        "LIMITED",
        None,
    }
    pending = next(branch for branch in branches if "enum" in branch["properties"]["status"])
    assert pending["properties"]["status"]["enum"] == ["QUEUED", "RUNNING"]


def test_each_get_example_matches_exactly_one_branch(contract: dict[str, Any]) -> None:
    schema = _schema_for_component(contract, "ExplanationGetResponse")
    examples = {
        "explanation-queued.json",
        "explanation-running.json",
        "explanation-superseded.json",
        "explanation-failed.json",
        "explanation-completed-with-delivery.json",
        "explanation-completed-facts-only.json",
        "explanation-limited-facts-only.json",
        "explanation-limited-null-mode.json",
    }
    for filename in examples:
        value = json.loads((ROOT / "contracts" / "examples" / filename).read_text(encoding="utf-8"))
        matches = sum(_matches(branch, value) for branch in schema["oneOf"])
        assert matches == 1, (filename, matches)
        Draft202012Validator(schema).validate(value)


@pytest.mark.parametrize(
    "mutation",
    [
        "running_with_delivery",
        "failed_with_projection",
        "superseded_with_projection",
        "completed_with_limited_projection",
        "null_mode_with_delivery",
        "public_review_required",
    ],
)
def test_mixed_or_internal_get_responses_match_no_one_of_branch(
    contract: dict[str, Any], mutation: str
) -> None:
    schema = _schema_for_component(contract, "ExplanationGetResponse")
    if mutation == "running_with_delivery":
        value = json.loads(
            (ROOT / "contracts" / "examples" / "explanation-running.json").read_text()
        )
        value["delivery"] = json.loads(
            (
                ROOT / "contracts" / "examples" / "explanation-completed-with-delivery.json"
            ).read_text()
        )["delivery"]
    elif mutation == "failed_with_projection":
        value = json.loads(
            (ROOT / "contracts" / "examples" / "explanation-failed.json").read_text()
        )
        value["projection"] = json.loads(
            (ROOT / "contracts" / "examples" / "explanation-completed-facts-only.json").read_text()
        )["projection"]
    elif mutation == "superseded_with_projection":
        value = json.loads(
            (ROOT / "contracts" / "examples" / "explanation-superseded.json").read_text()
        )
        value["projection"] = json.loads(
            (ROOT / "contracts" / "examples" / "explanation-completed-facts-only.json").read_text()
        )["projection"]
    elif mutation == "completed_with_limited_projection":
        value = json.loads(
            (ROOT / "contracts" / "examples" / "explanation-completed-facts-only.json").read_text()
        )
        value["projection"]["status"] = "LIMITED"
    elif mutation == "null_mode_with_delivery":
        value = json.loads(
            (ROOT / "contracts" / "examples" / "explanation-limited-null-mode.json").read_text()
        )
        value["delivery"] = json.loads(
            (
                ROOT / "contracts" / "examples" / "explanation-completed-with-delivery.json"
            ).read_text()
        )["delivery"]
    else:
        value = json.loads(
            (ROOT / "contracts" / "examples" / "explanation-queued.json").read_text()
        )
        value["review_state"] = "REVIEW_REQUIRED"

    assert sum(_matches(branch, value) for branch in schema["oneOf"]) == 0
    with pytest.raises(ValidationError):
        Draft202012Validator(schema).validate(value)


def test_limited_one_of_separates_mode_and_null_mode_delivery(contract: dict[str, Any]) -> None:
    schema = _schema_for_component(contract, "ExplanationLimited")
    with_mode = json.loads(
        (ROOT / "contracts" / "examples" / "explanation-limited-facts-only.json").read_text()
    )
    null_mode = json.loads(
        (ROOT / "contracts" / "examples" / "explanation-limited-null-mode.json").read_text()
    )
    assert sum(_matches(branch, with_mode) for branch in schema["oneOf"]) == 1
    assert sum(_matches(branch, null_mode) for branch in schema["oneOf"]) == 1
    null_mode["delivery"] = {"delivery_id": "must-not-be-here"}
    assert sum(_matches(branch, null_mode) for branch in schema["oneOf"]) == 0


def test_question_request_one_of_has_two_disjoint_shapes(contract: dict[str, Any]) -> None:
    schema = _schema_for_component(contract, "QuestionRequest")
    free = json.loads((ROOT / "contracts" / "examples" / "question-free-request.json").read_text())
    typed = json.loads(
        (ROOT / "contracts" / "examples" / "question-typed-request.json").read_text()
    )
    assert len(schema["oneOf"]) == 2
    assert sum(_matches(branch, free) for branch in schema["oneOf"]) == 1
    assert sum(_matches(branch, typed) for branch in schema["oneOf"]) == 1
    overlap = {**free, "intent": "REASON"}
    assert sum(_matches(branch, overlap) for branch in schema["oneOf"]) == 0


def test_question_response_reports_real_llm_or_template_source(contract: dict[str, Any]) -> None:
    schema = _schema_for_component(contract, "QuestionResponse")
    example = json.loads((ROOT / "contracts" / "examples" / "question-response.json").read_text())
    assert _matches(schema, example)
    assert example["intent_source"] == "template"
    for source in ("local_llm", "template"):
        candidate = {**example, "intent_source": source}
        assert _matches(schema, candidate)
    invalid = {**example, "intent_source": "unknown"}
    assert not _matches(schema, invalid)


def test_question_response_status_matches_answer_and_available_topics(
    contract: dict[str, Any],
) -> None:
    schema = _schema_for_component(contract, "QuestionResponse")
    answered = json.loads((ROOT / "contracts" / "examples" / "question-response.json").read_text())
    suggested = {
        **answered,
        "answer_status": "TOPICS_SUGGESTED",
        "answer": None,
        "available_topics": ["REASON", "CALCULATION"],
    }
    unavailable = {
        **answered,
        "answer_status": "UNAVAILABLE",
        "answer": None,
        "available_topics": [],
    }
    assert _matches(schema, answered)
    assert _matches(schema, suggested)
    assert _matches(schema, unavailable)
    for value in (answered, suggested, unavailable):
        QuestionResponse.model_validate_json(json.dumps(value))

    invalid_values = (
        {**answered, "answer": None},
        {**answered, "available_topics": ["REASON"]},
        {**suggested, "answer": "must not be present"},
        {**suggested, "available_topics": []},
        {**unavailable, "answer": "must not be present"},
        {**unavailable, "available_topics": ["REASON"]},
    )
    for value in invalid_values:
        assert not _matches(schema, value), value
        with pytest.raises(PydanticValidationError):
            QuestionResponse.model_validate_json(json.dumps(value))


def test_scenario_response_code_matches_status(contract: dict[str, Any]) -> None:
    schema = _schema_for_component(contract, "ScenarioResponse")
    unsupported = json.loads(
        (ROOT / "contracts" / "examples" / "scenario-unsupported-response.json").read_text()
    )
    supported = {**unsupported, "status": "SUPPORTED", "code": None}
    assert _matches(schema, unsupported)
    assert _matches(schema, supported)
    ScenarioResponse.model_validate_json(json.dumps(unsupported))
    ScenarioResponse.model_validate_json(json.dumps(supported))
    invalid_values = (
        {**unsupported, "code": None},
        {**unsupported, "code": "OTHER"},
        {**supported, "code": "SCENARIO_UNSUPPORTED"},
    )
    for value in invalid_values:
        assert not _matches(schema, value), value
        with pytest.raises(PydanticValidationError):
            ScenarioResponse.model_validate_json(json.dumps(value))


def test_typed_question_parameters_are_required_and_non_null_for_specific_intents(
    contract: dict[str, Any],
) -> None:
    schema = _schema_for_component(contract, "TypedQuestionRequest")
    valid_calculation = {
        "intent": "CALCULATION",
        "parameters": {"calculation_code": "UTILIZATION_PERCENT"},
    }
    valid_dispute = {
        "intent": "DISPUTED_DATA",
        "parameters": {"field": "MonthlyIncome"},
    }
    assert _matches(schema, valid_calculation)
    assert _matches(schema, valid_dispute)
    TypedQuestionRequest.model_validate_json(json.dumps(valid_calculation))
    TypedQuestionRequest.model_validate_json(json.dumps(valid_dispute))

    invalid_values = (
        {"intent": "CALCULATION"},
        {"intent": "CALCULATION", "parameters": {}},
        {"intent": "CALCULATION", "parameters": {"calculation_code": None}},
        {"intent": "CALCULATION", "parameters": {"calculation_code": ""}},
        {"intent": "DISPUTED_DATA"},
        {"intent": "DISPUTED_DATA", "parameters": {}},
        {"intent": "DISPUTED_DATA", "parameters": {"field": None}},
    )
    for value in invalid_values:
        assert not _matches(schema, value), value
        with pytest.raises(PydanticValidationError):
            TypedQuestionRequest.model_validate_json(json.dumps(value))


def test_every_openapi_example_validates_against_its_declared_schema(
    contract: dict[str, Any],
) -> None:
    for path, path_item in contract["paths"].items():
        for method, operation in path_item.items():
            request_body = operation.get("requestBody")
            if request_body:
                media = request_body["content"]["application/json"]
                resolved = _resolve_refs(media["schema"], contract)
                for _name, example in media.get("examples", {}).items():
                    Draft202012Validator(resolved).validate(example["value"])
            for status, response in operation["responses"].items():
                media = response.get("content", {}).get("application/json")
                if not media:
                    continue
                resolved = _resolve_refs(media["schema"], contract)
                for name, example in media.get("examples", {}).items():
                    try:
                        Draft202012Validator(resolved).validate(example["value"])
                    except ValidationError as error:
                        raise AssertionError(
                            f"{method.upper()} {path} response {status} "
                            f"example {name}: {error.message}"
                        ) from error


def test_feature_and_error_examples_validate_against_contract(contract: dict[str, Any]) -> None:
    feature_example = json.loads(
        (ROOT / "contracts" / "examples" / "decision-features.json").read_text(encoding="utf-8")
    )
    error_example = json.loads(
        (ROOT / "contracts" / "examples" / "error-dependency-unavailable.json").read_text(
            encoding="utf-8"
        )
    )
    DecisionFeatures.model_validate(feature_example)
    Draft202012Validator(contract["components"]["schemas"]["DecisionFeatures"]).validate(
        feature_example
    )
    Draft202012Validator(contract["components"]["schemas"]["ApiErrorResponse"]).validate(
        error_example
    )


def test_delivery_idempotency_priority_and_duplicate_examples(contract: dict[str, Any]) -> None:
    operation = contract["paths"]["/v1/explanations/{explanation_id}/delivery-receipts"]["post"]
    assert "201" in operation["responses"]
    assert "200" in operation["responses"]
    description = operation["description"]
    assert description.index("occupied Idempotency-Key") < description.index(
        "delivery_id repeat lookup"
    )
    duplicate = json.loads(
        (ROOT / "contracts" / "examples" / "delivery-receipt-duplicate-response.json").read_text()
    )
    Draft202012Validator(_schema_for_component(contract, "DeliveryReceiptResponse")).validate(
        duplicate
    )
    assert duplicate["duplicate"] is True
    assert duplicate["metering_status"] == "DISABLED"


def test_error_contract_has_machine_codes_and_field_error_allowlist(
    contract: dict[str, Any],
) -> None:
    error_schema = contract["components"]["schemas"]["ApiErrorResponse"]
    assert error_schema["additionalProperties"] is False
    assert {"code", "detail", "trace_id"} <= set(error_schema["required"])
    assert "field_errors" in error_schema["properties"]
    assert {"400", "401", "403", "404", "409", "422", "429", "500", "503"} <= set(
        contract["paths"]["/v1/decisions"]["post"]["responses"]
    )
    error = json.loads(
        (ROOT / "contracts" / "examples" / "error-idempotency-conflict.json").read_text()
    )
    Draft202012Validator(error_schema).validate(error)


def test_event_schemas_are_standalone_json_schema_2020_12() -> None:
    for filename in (
        "explanation-ready.v1.schema.json",
        "review-created.v1.schema.json",
        "usage-recorded.v1.schema.json",
    ):
        schema = json.loads((ROOT / "contracts" / "events" / filename).read_text(encoding="utf-8"))
        assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
        Draft202012Validator.check_schema(schema)


def test_context_pydantic_and_json_schema_reject_null_revision_link(
    contract: dict[str, Any],
) -> None:
    sample = json.loads(
        (ROOT / "contracts" / "examples" / "revision-context-request.json").read_text()
    )
    sample["related_decision_id"] = None
    with pytest.raises(PydanticValidationError):
        DecisionContextCreateRequest.model_validate_json(json.dumps(sample))
    schema = _schema_for_component(contract, "DecisionContextCreateRequest")
    assert not _matches(schema, sample)


def test_recommendation_requires_exactly_one_non_null_reference(contract: dict[str, Any]) -> None:
    schema = _schema_for_component(contract, "RecommendationProjection")
    base = {
        "code": "REDUCE_UTILIZATION",
        "title": "Review credit utilization",
        "explanation": "A permitted suggestion based on the referenced assertion.",
    }
    valid_factor = {**base, "related_factor": "factor_demo_01"}
    valid_reason = {**base, "related_reason": "reason_demo_01"}
    invalid_values = (
        base,
        {**base, "related_factor": None},
        {**base, "related_factor": "factor_demo_01", "related_reason": "reason_demo_01"},
        {**base, "related_factor": "factor_demo_01", "related_reason": None},
    )
    assert _matches(schema, valid_factor)
    assert _matches(schema, valid_reason)
    assert all(not _matches(schema, value) for value in invalid_values)
    RecommendationProjection.model_validate(valid_factor)
    RecommendationProjection.model_validate(valid_reason)
    for value in invalid_values:
        with pytest.raises(PydanticValidationError):
            RecommendationProjection.model_validate(value)


def test_question_dialog_id_and_expected_version_are_a_pair(contract: dict[str, Any]) -> None:
    schema = _schema_for_component(contract, "FreeQuestionRequest")
    without_dialog = {"message": "What does this figure mean?"}
    with_dialog = {
        "message": "Can you explain it again?",
        "dialog_id": "dialog_demo_01",
        "expected_dialog_version": 2,
    }
    assert _matches(schema, without_dialog)
    assert _matches(schema, with_dialog)
    for invalid in (
        {**without_dialog, "dialog_id": "dialog_demo_01"},
        {**without_dialog, "expected_dialog_version": 2},
        {**with_dialog, "expected_dialog_version": None},
        {**with_dialog, "dialog_id": None},
    ):
        assert not _matches(schema, invalid)
        with pytest.raises(PydanticValidationError):
            FreeQuestionRequest.model_validate(invalid)


def test_review_event_request_one_of_matches_pydantic_presence_rules(
    contract: dict[str, Any],
) -> None:
    schema = _schema_for_component(contract, "ReviewEventRequest")
    state_change = json.loads(
        (ROOT / "contracts" / "examples" / "review-event-request.json").read_text()
    )
    reconciliation = {
        "event_id": "bank-review-reconciliation-01",
        "event_version": 2,
        "expected_state_version": 3,
        "occurred_at": "2026-12-10T10:01:00Z",
        "event_type": "RECONCILIATION_CONFIRMED",
        "authoritative_state": "IN_REVIEW",
        "authoritative_state_version": 3,
    }
    assert _matches(schema, state_change)
    assert _matches(schema, reconciliation)
    ReviewEventRequest.model_validate_json(json.dumps(state_change))
    ReviewEventRequest.model_validate_json(json.dumps(reconciliation))
    invalid_values = (
        {**state_change, "authoritative_state": None},
        {**reconciliation, "target_state": None},
    )
    for invalid in invalid_values:
        assert not _matches(schema, invalid)
        with pytest.raises(PydanticValidationError):
            ReviewEventRequest.model_validate_json(json.dumps(invalid))


def test_delivery_time_window_is_strictly_increasing() -> None:
    base = {
        "delivery_id": "delivery_demo_01",
        "delivery_token": "opaque-demo-token-that-is-not-a-secret-0123456789",
        "revision_id": "rev_demo_01",
        "result_version": 1,
        "projection_id": "projection_demo_01",
        "rule_version": "local-test-policy-v1",
        "issued_at": "2026-12-10T09:34:00Z",
        "expires_at": "2026-12-10T09:49:00Z",
    }
    DeliveryEnvelope.model_validate_json(json.dumps(base))
    for expiry in ("2026-12-10T09:34:00Z", "2026-12-10T09:33:59Z"):
        with pytest.raises(PydanticValidationError):
            DeliveryEnvelope.model_validate_json(json.dumps({**base, "expires_at": expiry}))


def test_disclosure_mode_and_projection_sources_are_consistent(contract: dict[str, Any]) -> None:
    completed_schema = _schema_for_component(contract, "CompletedProjection")
    facts_only = json.loads(
        (ROOT / "contracts" / "examples" / "explanation-completed-facts-only.json").read_text()
    )["projection"]
    assert _matches(completed_schema, facts_only)
    CompletedProjection.model_validate_json(json.dumps(facts_only))

    verified = {
        **facts_only,
        "mode": "VERIFIED",
        "official_reasons": [
            {
                "code": "BANK_REASON_SYNTHETIC_01",
                "title": "Synthetic confirmed reason",
                "explanation": "A synthetic reason fixture used only for contract validation.",
                "evidence_refs": ["evidence_demo_01"],
            }
        ],
        "official_reason_status": "CONFIRMED",
    }
    assert _matches(completed_schema, verified)
    CompletedProjection.model_validate_json(json.dumps(verified))

    independent = {
        **facts_only,
        "mode": "INDEPENDENT",
        "model_status": "AVAILABLE",
        "model_version": "model-synthetic-fixture-v1",
        "applicability": {
            "status": "APPLICABLE",
            "explanation": "Synthetic schema fixture; not a model result.",
        },
        "risk_factors": [
            {
                "code": "SYNTHETIC_RISK_FACTOR",
                "direction": "INCREASES_RISK",
                "title": "Synthetic risk factor",
                "explanation": "Schema fixture only; not a prediction.",
                "fact_refs": ["fact_demo_01"],
            }
        ],
    }
    assert _matches(completed_schema, independent)
    CompletedProjection.model_validate_json(json.dumps(independent))

    invalid = (
        {**facts_only, "mode": "INDEPENDENT"},
        {**facts_only, "mode": "FACTS_ONLY", "facts": []},
        {**facts_only, "official_reason_status": "CONFIRMED"},
        {**facts_only, "model_status": "AVAILABLE"},
        {**facts_only, "risk_factors": [{"code": "x"}]},
    )
    for value in invalid:
        assert not _matches(completed_schema, value)
        with pytest.raises(PydanticValidationError):
            CompletedProjection.model_validate_json(json.dumps(value))


def test_null_mode_projection_contains_no_assertions_or_delivery(contract: dict[str, Any]) -> None:
    schema = _schema_for_component(contract, "LimitedProjectionWithoutMode")
    sample = json.loads(
        (ROOT / "contracts" / "examples" / "explanation-limited-null-mode.json").read_text()
    )["projection"]
    assert _matches(schema, sample)
    LimitedProjectionWithoutMode.model_validate_json(json.dumps(sample))
    for field in ("facts", "risk_factors", "official_reasons", "recommendations"):
        invalid = {**sample, field: [{"unexpected": "assertion"}]}
        assert not _matches(schema, invalid)
        with pytest.raises(PydanticValidationError):
            LimitedProjectionWithoutMode.model_validate_json(json.dumps(invalid))


def test_error_examples_match_their_http_status_and_dead_locations_are_not_advertised(
    contract: dict[str, Any],
) -> None:
    expected_codes = {
        "400": "INVALID_REQUEST",
        "401": "UNAUTHENTICATED",
        "403": "PERMISSION_DENIED",
        "404": "RESOURCE_NOT_FOUND",
        "409": "IDEMPOTENCY_CONFLICT",
        "422": "VALIDATION_ERROR",
        "429": "RATE_LIMITED",
        "500": "INTERNAL_ERROR",
        "503": "DEPENDENCY_UNAVAILABLE",
    }
    for path, path_item in contract["paths"].items():
        for operation in path_item.values():
            for status, expected_code in expected_codes.items():
                response = operation["responses"].get(status)
                if response is None:
                    continue
                example = response["content"]["application/json"]["examples"]["error"]["value"]
                assert example["code"] == expected_code, (path, status, example)
                assert example["trace_id"]

    context_headers = contract["paths"]["/v1/decision-contexts"]["post"]["responses"]["201"][
        "headers"
    ]
    assert "Location" not in context_headers


def test_idempotency_parameter_exposes_stable_scope_fingerprint_and_order(
    contract: dict[str, Any],
) -> None:
    parameters = contract["components"]["parameters"]
    key = parameters["IdempotencyKey"]
    assert key["x-creditshield-scope"] == [
        "authenticated_organization",
        "stable_integration_id",
        "openapi_operation_id",
        "target_resource_id_or_null",
    ]
    fingerprint = key["x-creditshield-fingerprint"]
    assert fingerprint["algorithm"] == "SHA-256"
    assert fingerprint["schema_version"] == "creditshield.rest.v1"
    assert fingerprint["canonicalization"] == "creditshield.canonical-json.v1"
    assert {
        "Idempotency-Key",
        "Authorization",
        "X-Request-ID",
        "trace_id",
        "delivery_token",
    } <= set(fingerprint["excluded"])
    assert key["x-creditshield-replay-order"] == [
        "current_access_and_object_binding",
        "idempotency_conflict_or_exact_replay",
        "new_operation_version_preconditions",
        "atomic_persist",
    ]
    assert parameters["DecisionContextId"]["x-creditshield-context-ref"] == (
        "[context_id, context_version]"
    )

    expected_targets = {
        "/v1/decision-contexts": None,
        "/v1/decisions": None,
        "/v1/decisions/{decision_id}/revisions": "decision_id",
        "/v1/decisions/{decision_id}/explanations": "decision_id",
        "/v1/explanations/{explanation_id}/delivery-receipts": "explanation_id",
        "/v1/explanations/{explanation_id}/questions": "explanation_id",
        "/v1/explanations/{explanation_id}/scenarios": "explanation_id",
        "/v1/explanations/{explanation_id}/reviews": "explanation_id",
        "/v1/reviews/{review_id}/events": "review_id",
    }
    for path, target in expected_targets.items():
        operation = contract["paths"][path]["post"]
        assert any(
            param.get("$ref") == "#/components/parameters/IdempotencyKey"
            for param in operation["parameters"]
        )
        assert operation["x-creditshield-idempotency-target"] == target
        expected_context_source = (
            "Decision-Context-Id"
            if path
            in {
                "/v1/decisions",
                "/v1/decisions/{decision_id}/revisions",
            }
            else "none"
            if path == "/v1/decision-contexts"
            else "stored_context_for_target_revision"
        )
        assert operation["x-creditshield-idempotency-context-ref-source"] == (
            expected_context_source
        )
        path_names = {
            param["name"] for param in operation["parameters"] if param.get("in") == "path"
        }
        assert (target in path_names) if target is not None else not path_names


def test_canonicalization_reference_vectors_have_consistent_bytes_and_digests() -> None:
    fixture = json.loads(
        (ROOT / "contracts" / "canonicalization-v1.json").read_text(encoding="utf-8")
    )
    assert fixture["contract"] == "creditshield.canonical-json.v1"
    for vector in fixture["vectors"]:
        canonical = vector["canonical_utf8"].encode("utf-8")
        assert canonical.hex() == vector["canonical_bytes_hex"], vector["name"]
        assert hashlib.sha256(canonical).hexdigest() == vector["sha256"], vector["name"]
    decimal_vector = next(
        item for item in fixture["vectors"] if item["name"] == "decimal-lexeme-equivalence"
    )
    assert decimal_vector["raw_number_lexemes"] == ["0.94", "0.940", "9.4e-1"]
    assert {item["kind"] for item in fixture["rejected_inputs"]} == {
        "duplicate-object-key",
        "unpaired-surrogate",
        "non-finite-number",
        "positive-infinity",
        "negative-infinity",
    }


def test_synthetic_context_data_hashes_bind_the_declared_feature_bodies() -> None:
    def data_hash(schema_version: str, operation: str, body: dict[str, Any]) -> str:
        canonical = json.dumps(
            ["bind-v1", schema_version, operation, body],
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(canonical).hexdigest()

    initial_features = json.loads(
        (ROOT / "contracts" / "examples" / "decision-features.json").read_text()
    )
    initial_context = json.loads(
        (ROOT / "contracts" / "examples" / "decision-context-request.json").read_text()
    )
    initial_response = json.loads(
        (ROOT / "contracts" / "examples" / "decision-context-response.json").read_text()
    )
    decision_response = json.loads(
        (ROOT / "contracts" / "examples" / "decision-created-response.json").read_text()
    )
    expected_initial_hash = data_hash(
        "creditshield.decision-features.v1", "REGISTER_DECISION", initial_features
    )
    assert initial_context["data_hash"] == expected_initial_hash
    assert initial_response["data_hash"] == expected_initial_hash
    assert decision_response["data_hash"] == expected_initial_hash

    revision_request = json.loads(
        (ROOT / "contracts" / "examples" / "decision-revision-request.json").read_text()
    )
    revision_body = {
        key: revision_request[key]
        for key in ("previous_revision_id", "expected_version", "reason_code", "features")
    }
    revision_context = json.loads(
        (ROOT / "contracts" / "examples" / "revision-context-request.json").read_text()
    )
    revision_response = json.loads(
        (ROOT / "contracts" / "examples" / "decision-revision-response.json").read_text()
    )
    expected_revision_hash = data_hash(
        "creditshield.decision-revision.v1", "REVISE_DECISION", revision_body
    )
    assert revision_context["data_hash"] == expected_revision_hash
    assert revision_response["data_hash"] == expected_revision_hash


def test_additional_trusted_amounts_reject_negative_values(
    contract: dict[str, Any],
) -> None:
    valid = {"amount_type": "TOTAL_OBLIGATION", "amount": 12500, "currency": "RUB"}
    AdditionalAmount.model_validate(valid)
    with pytest.raises(PydanticValidationError):
        AdditionalAmount.model_validate({**valid, "amount": -1})

    amount_schema = _schema_for_component(contract, "AdditionalAmount")["properties"]["amount"]
    assert amount_schema["anyOf"] == [
        {"minimum": 0, "type": "integer"},
        {"minimum": 0, "type": "number"},
    ]
    assert _matches(_schema_for_component(contract, "AdditionalAmount"), valid)
    assert not _matches(
        _schema_for_component(contract, "AdditionalAmount"),
        {**valid, "amount": -1},
    )
