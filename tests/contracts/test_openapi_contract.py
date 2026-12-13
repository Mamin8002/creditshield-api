import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, ValidationError
from openapi_spec_validator import validate

from creditshield.api.schemas import DecisionFeatures

ROOT = Path(__file__).resolve().parents[2]


def test_static_openapi_exists_and_uses_unique_operation_ids() -> None:
    contract = json.loads((ROOT / "contracts" / "openapi.json").read_text(encoding="utf-8"))
    assert contract["openapi"] == "3.1.0"
    operation_ids = [
        operation["operationId"]
        for path in contract["paths"].values()
        for operation in path.values()
    ]
    assert len(operation_ids) == len(set(operation_ids))
    assert {"getLiveness", "getReadiness", "createDecision", "getExplanation"} <= set(operation_ids)


def test_openapi_contract_is_valid_openapi_31() -> None:
    contract = json.loads((ROOT / "contracts" / "openapi.json").read_text(encoding="utf-8"))
    validate(contract)


def test_feature_schema_in_openapi_matches_runtime_schema() -> None:
    contract = json.loads((ROOT / "contracts" / "openapi.json").read_text(encoding="utf-8"))
    schema = contract["components"]["schemas"]["DecisionFeatures"]
    expected = DecisionFeatures.model_json_schema(mode="validation", by_alias=True)
    assert schema == expected
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(FEATURE_NAMES)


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


def test_get_explanation_has_disjoint_one_of_status_refs() -> None:
    contract = json.loads((ROOT / "contracts" / "openapi.json").read_text(encoding="utf-8"))
    branches = contract["paths"]["/v1/explanations/{explanation_id}"]["get"]["responses"]["200"][
        "content"
    ]["application/json"]["schema"]["oneOf"]
    refs = {branch["$ref"].rsplit("/", 1)[-1] for branch in branches}
    assert refs == {
        "ExplanationPending",
        "ExplanationSuperseded",
        "ExplanationFailed",
        "ExplanationCompleted",
        "ExplanationLimited",
    }


def test_public_projection_is_an_explicit_allowlist() -> None:
    contract = json.loads((ROOT / "contracts" / "openapi.json").read_text(encoding="utf-8"))
    completed = contract["components"]["schemas"]["ExplanationCompleted"]["properties"][
        "projection"
    ]
    assert completed["additionalProperties"] is False
    assert {
        "official_reasons",
        "official_reason_status",
        "risk_factors",
        "facts",
        "model_status",
        "summary",
        "recommendations",
        "capabilities",
    } <= set(completed["properties"])


def test_unimplemented_operations_are_explicitly_marked() -> None:
    contract = json.loads((ROOT / "contracts" / "openapi.json").read_text(encoding="utf-8"))
    for path, path_item in contract["paths"].items():
        for method, operation in path_item.items():
            if path.startswith("/v1/"):
                assert operation["x-creditshield-runtime-status"] == "contract-only", (path, method)


@pytest.mark.parametrize(
    ("example_name", "schema_name"),
    [
        ("explanation-queued.json", "ExplanationPending"),
        ("explanation-superseded.json", "ExplanationSuperseded"),
        ("explanation-failed.json", "ExplanationFailed"),
        ("explanation-completed-facts-only.json", "ExplanationCompleted"),
        ("explanation-limited-null-mode.json", "ExplanationLimited"),
    ],
)
def test_explanation_examples_validate_against_openapi_branches(
    example_name: str, schema_name: str
) -> None:
    contract = json.loads((ROOT / "contracts" / "openapi.json").read_text(encoding="utf-8"))
    example = json.loads(
        (ROOT / "contracts" / "examples" / example_name).read_text(encoding="utf-8")
    )
    schema = contract["components"]["schemas"][schema_name]
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(example)


def test_feature_and_error_examples_validate_against_runtime_schemas() -> None:
    feature_example = json.loads(
        (ROOT / "contracts" / "examples" / "decision-features.json").read_text(encoding="utf-8")
    )
    error_example = json.loads(
        (ROOT / "contracts" / "examples" / "error-dependency-unavailable.json").read_text(
            encoding="utf-8"
        )
    )
    DecisionFeatures.model_validate(feature_example)

    contract = json.loads((ROOT / "contracts" / "openapi.json").read_text(encoding="utf-8"))
    error_schema = contract["components"]["schemas"]["ApiErrorResponse"]
    Draft202012Validator(error_schema).validate(error_example)


def test_limited_null_mode_example_cannot_contain_delivery() -> None:
    example = json.loads(
        (ROOT / "contracts" / "examples" / "explanation-limited-null-mode.json").read_text(
            encoding="utf-8"
        )
    )
    assert example["projection"]["mode"] is None
    assert "delivery" not in example


def test_recommendations_must_reference_a_permitted_factor_or_reason() -> None:
    contract = json.loads((ROOT / "contracts" / "openapi.json").read_text(encoding="utf-8"))
    recommendation_schema = contract["components"]["schemas"]["ExplanationCompleted"]["properties"][
        "projection"
    ]["properties"]["recommendations"]["items"]
    validator = Draft202012Validator(recommendation_schema)
    validator.validate({"related_factor": "UTILIZATION"})
    validator.validate({"related_reason": "BANK_REASON_01"})
    with pytest.raises(ValidationError):
        validator.validate({})
    with pytest.raises(ValidationError):
        validator.validate({"related_factor": "UTILIZATION", "extra": "not permitted"})
