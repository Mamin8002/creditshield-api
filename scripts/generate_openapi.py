"""Build the published OpenAPI 3.1 contract from strict transport models."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from creditshield.api import schemas as api_schemas

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "contracts" / "openapi.json"
EXAMPLES = ROOT / "contracts" / "examples"
EVENT_SCHEMAS = ROOT / "contracts" / "events"

MODEL_NAMES = (
    "DecisionFeatures",
    "BankReasonReference",
    "AdditionalAmount",
    "TrustedDecisionMetadata",
    "DecisionContextCreateRequest",
    "DecisionContextCreateResponse",
    "DecisionCreatedResponse",
    "DecisionRevisionRequest",
    "DecisionRevisionResponse",
    "ExplanationAcceptedResponse",
    "OfficialReasonProjection",
    "RiskFactorProjection",
    "FactProjection",
    "RecommendationProjection",
    "Capabilities",
    "ModelApplicability",
    "ExplanationProjectionBase",
    "CompletedProjection",
    "LimitedProjectionWithMode",
    "LimitedProjectionWithoutMode",
    "DeliveryEnvelope",
    "ExplanationPendingResponse",
    "ExplanationSupersededResponse",
    "ExplanationFailedResponse",
    "ExplanationCompletedResponse",
    "ExplanationLimitedWithModeResponse",
    "ExplanationLimitedWithoutModeResponse",
    "DeliveryReceiptRequest",
    "DeliveryReceiptResponse",
    "FreeQuestionRequest",
    "TypedQuestionParameters",
    "TypedQuestionRequest",
    "QuestionResponse",
    "ScenarioChanges",
    "ScenarioCreateRequest",
    "ScenarioResponse",
    "DialogMessage",
    "DialogResponse",
    "ReviewCreateRequest",
    "ReviewEventRequest",
    "ReviewCreatedResponse",
    "ReviewHistoryEntry",
    "ReviewResponse",
    "ReviewEventAcceptedResponse",
    "ApiFieldError",
    "ApiErrorResponse",
    "HealthResponse",
    "ExplanationReadyEvent",
    "UsageRecordedEvent",
)

# These labels describe the exact state of the ASGI composition root. A route
# that intentionally returns a safe unavailable/limited branch is PARTIAL;
# mounting a route does not make its full normative workflow complete.
RUNTIME_STATUS = {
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


def _ref(name: str) -> dict[str, str]:
    return {"$ref": f"#/components/schemas/{name}"}


def _parameter_ref(name: str) -> dict[str, str]:
    return {"$ref": f"#/components/parameters/{name}"}


def _read_example(name: str) -> Any:
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


def _example(name: str, summary: str, file_name: str) -> dict[str, Any]:
    return {"summary": summary, "value": _read_example(file_name)}


def _media(
    schema: dict[str, Any], examples: dict[str, dict[str, Any]] | None = None
) -> dict[str, Any]:
    value: dict[str, Any] = {"schema": schema}
    if examples:
        value["examples"] = examples
    return {"application/json": value}


def _response(
    description: str,
    schema: dict[str, Any] | None = None,
    *,
    examples: dict[str, dict[str, Any]] | None = None,
    location: str | None = None,
    retry_after: bool = False,
    versioned: bool = True,
) -> dict[str, Any]:
    headers: dict[str, Any] = {
        "X-Request-ID": {
            "description": "Server-generated request correlation ID; matches error trace_id.",
            "schema": {"type": "string", "minLength": 1, "maxLength": 128},
        },
    }
    if versioned:
        headers["API-Version"] = {
            "description": "Major REST API version selected by the /v1 path prefix.",
            "schema": {"type": "string", "const": "1"},
        }
    result: dict[str, Any] = {
        "description": description,
        "headers": headers,
    }
    if schema is not None:
        result["content"] = _media(schema, examples)
    if location is not None:
        result["headers"]["Location"] = {
            "description": f"Canonical URI of the created resource (example: {location}).",
            "schema": {"type": "string", "format": "uri-reference", "minLength": 1},
        }
    if retry_after:
        result["headers"]["Retry-After"] = {
            "description": "Minimum number of seconds before retrying the request.",
            "schema": {"type": "integer", "minimum": 1},
        }
    return result


def _error_response(
    description: str,
    *,
    code: str,
    detail: str,
    retry_after: bool = False,
    example_file: str | None = None,
    versioned: bool = True,
) -> dict[str, Any]:
    example = (
        _example("error", "Safe machine-readable error", example_file)
        if example_file is not None
        else {
            "summary": "Safe machine-readable error",
            "value": {
                "code": code,
                "detail": detail,
                "trace_id": "trace_demo_0001",
                "field_errors": [],
            },
        }
    )
    return _response(
        description,
        _ref("ApiErrorResponse"),
        examples={"error": example},
        retry_after=retry_after,
        versioned=versioned,
    )


def _path_parameter(name: str, description: str) -> dict[str, Any]:
    return {
        "name": name,
        "in": "path",
        "required": True,
        "description": description,
        "schema": {"type": "string", "minLength": 1, "maxLength": 128},
    }


def _request_body(
    schema: dict[str, Any],
    description: str,
    examples: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "required": True,
        "description": description,
        "content": _media(schema, examples),
    }


def _operation_parameters(
    path_parameter: tuple[str, str] | None = None,
    *,
    idempotency: bool = False,
    context: bool = False,
) -> list[dict[str, Any]]:
    values: list[dict[str, Any]] = []
    if path_parameter is not None:
        values.append(_path_parameter(*path_parameter))
    if idempotency:
        values.append(_parameter_ref("IdempotencyKey"))
    if context:
        values.append(_parameter_ref("DecisionContextId"))
    return values


def _error_responses() -> dict[str, Any]:
    return {
        "400": _error_response(
            "Malformed JSON or invalid request encoding.",
            code="INVALID_REQUEST",
            detail="The request could not be parsed.",
        ),
        "401": _error_response(
            "Service authentication is missing or invalid.",
            code="UNAUTHENTICATED",
            detail="Valid service authentication is required.",
        ),
        "403": _error_response(
            "The authenticated integration lacks the required permission.",
            code="PERMISSION_DENIED",
            detail="The authenticated integration is not permitted to perform this operation.",
        ),
        "404": _error_response(
            "The resource does not exist or is not visible to this integration.",
            code="RESOURCE_NOT_FOUND",
            detail="The resource does not exist or is not available.",
        ),
        "409": _error_response(
            "An idempotency, binding, revision, receipt or state conflict occurred.",
            code="IDEMPOTENCY_CONFLICT",
            detail="The idempotency key is already associated with a different request.",
            example_file="error-idempotency-conflict.json",
        ),
        "422": _error_response(
            "The request is structurally valid but violates the feature or profile contract.",
            code="VALIDATION_ERROR",
            detail="Request validation failed.",
        ),
        "429": _error_response(
            "A configured request or concurrency limit was reached.",
            code="RATE_LIMITED",
            detail="A configured request or concurrency limit was reached.",
            retry_after=True,
        ),
        "500": _error_response(
            "An unexpected internal error occurred; no internal details are exposed.",
            code="INTERNAL_ERROR",
            detail="An internal error occurred.",
        ),
        "503": _error_response(
            "A required dependency is unavailable or the service is quarantined.",
            code="DEPENDENCY_UNAVAILABLE",
            detail="A required dependency is unavailable.",
            retry_after=True,
            example_file="error-dependency-unavailable.json",
        ),
    }


def _schema_for_model(model: type[BaseModel]) -> tuple[dict[str, Any], dict[str, Any]]:
    schema = model.model_json_schema(
        mode="validation",
        by_alias=True,
        ref_template="#/components/schemas/{model}",
    )
    definitions = schema.pop("$defs", {})
    return schema, definitions


def _remove_null(schema: dict[str, Any]) -> dict[str, Any]:
    if "anyOf" not in schema:
        return schema
    alternatives = [item for item in schema["anyOf"] if item.get("type") != "null"]
    if len(alternatives) == 1:
        return alternatives[0]
    return {"anyOf": alternatives}


def _components() -> dict[str, Any]:
    schemas: dict[str, Any] = {}
    for model_name in MODEL_NAMES:
        model = getattr(api_schemas, model_name)
        model_schema, definitions = _schema_for_model(model)
        for definition_name, definition in definitions.items():
            schemas.setdefault(definition_name, definition)
        schemas[model_name] = model_schema

    # JSON Schema cannot express model_validator rules. Encode the cross-field
    # invariants as schema constraints as well as Pydantic validators.
    context_schema = schemas["DecisionContextCreateRequest"]
    context_schema["allOf"] = [
        {
            "oneOf": [
                {
                    "properties": {"target_operation": {"const": "REGISTER_DECISION"}},
                    "not": {"required": ["related_decision_id"]},
                },
                {
                    "properties": {
                        "target_operation": {"const": "REVISE_DECISION"},
                        "related_decision_id": {"type": "string", "minLength": 1},
                    },
                    "required": ["related_decision_id"],
                },
            ]
        }
    ]

    recommendation_schema = schemas["RecommendationProjection"]
    recommendation_schema["oneOf"] = [
        {
            "required": ["related_factor"],
            "properties": {"related_factor": {"type": "string"}, "related_reason": False},
        },
        {
            "required": ["related_reason"],
            "properties": {"related_reason": {"type": "string"}, "related_factor": False},
        },
    ]

    dialog_pair = [
        {
            "if": {
                "required": ["dialog_id"],
                "properties": {"dialog_id": {"type": "string"}},
            },
            "then": {
                "required": ["expected_dialog_version"],
                "properties": {"expected_dialog_version": {"type": "integer"}},
            },
        },
        {
            "if": {
                "required": ["expected_dialog_version"],
                "properties": {"expected_dialog_version": {"type": "integer"}},
            },
            "then": {"required": ["dialog_id"], "properties": {"dialog_id": {"type": "string"}}},
        },
    ]
    schemas["FreeQuestionRequest"]["allOf"] = dialog_pair
    typed_parameter_properties = schemas["TypedQuestionParameters"]["properties"]
    calculation_code_schema = _remove_null(typed_parameter_properties["calculation_code"])
    field_schema = _remove_null(typed_parameter_properties["field"])
    schemas["TypedQuestionRequest"]["allOf"] = [
        *dialog_pair,
        {
            "oneOf": [
                {
                    "properties": {
                        "intent": {"const": "REASON"},
                        "parameters": {"maxProperties": 0},
                    }
                },
                {
                    "properties": {
                        "intent": {"const": "CALCULATION"},
                        "parameters": {
                            "required": ["calculation_code"],
                            "properties": {
                                "calculation_code": calculation_code_schema,
                                "field": False,
                            },
                        },
                    },
                    "required": ["parameters"],
                },
                {
                    "properties": {
                        "intent": {"const": "ACTIONS"},
                        "parameters": {"maxProperties": 0},
                    }
                },
                {
                    "properties": {
                        "intent": {"const": "DISPUTED_DATA"},
                        "parameters": {
                            "required": ["field"],
                            "properties": {
                                "calculation_code": False,
                                "field": field_schema,
                            },
                        },
                    },
                    "required": ["parameters"],
                },
            ]
        },
    ]

    scenario_schema = schemas["ScenarioChanges"]
    scenario_schema["minProperties"] = 1
    for field_name, field_schema in list(scenario_schema["properties"].items()):
        if field_name not in {"MonthlyIncome", "NumberOfDependents"}:
            scenario_schema["properties"][field_name] = _remove_null(field_schema)

    review_event = schemas["ReviewEventRequest"]
    review_event["allOf"] = [
        {
            "oneOf": [
                {
                    "properties": {
                        "event_type": {"const": "STATE_CHANGED"},
                        "target_state": {
                            "enum": [
                                "DELIVERED",
                                "IN_REVIEW",
                                "ADDITIONAL_INFO_REQUIRED",
                                "RESOLVED",
                                "REJECTED",
                                "CANCELLED",
                            ]
                        },
                    },
                    "required": ["target_state"],
                    "not": {
                        "anyOf": [
                            {"required": ["authoritative_state"]},
                            {"required": ["authoritative_state_version"]},
                        ]
                    },
                },
                {
                    "properties": {
                        "event_type": {"const": "RECONCILIATION_CONFIRMED"},
                        "authoritative_state": {
                            "enum": [
                                "CREATED",
                                "QUEUED",
                                "DELIVERED",
                                "IN_REVIEW",
                                "ADDITIONAL_INFO_REQUIRED",
                                "RESOLVED",
                                "REJECTED",
                                "CANCELLED",
                            ]
                        },
                        "authoritative_state_version": {"type": "integer", "minimum": 1},
                    },
                    "required": ["authoritative_state", "authoritative_state_version"],
                    "not": {"required": ["target_state"]},
                },
            ]
        }
    ]

    for model_name in ("ExplanationCompletedResponse", "ExplanationLimitedWithModeResponse"):
        schemas[model_name]["properties"]["delivery"] = _remove_null(
            schemas[model_name]["properties"]["delivery"]
        )
        schemas[model_name]["properties"]["delivery"]["description"] = (
            "Optional trusted-server delivery envelope. Omit it when delivery is not eligible."
        )

    projection_sources = [
        {
            "properties": {
                "official_reason_status": {"const": "CONFIRMED"},
                "official_reasons": {"minItems": 1},
            }
        },
        {
            "properties": {
                "official_reason_status": {"const": "UNAVAILABLE"},
                "official_reasons": {"maxItems": 0},
            }
        },
    ]
    projection_models = [
        {
            "properties": {
                "model_status": {"const": "AVAILABLE"},
                "model_version": {"type": "string", "minLength": 1},
                "applicability": {
                    "type": "object",
                    "properties": {"status": {"const": "APPLICABLE"}},
                    "required": ["status"],
                },
            },
            "required": ["model_version", "applicability"],
        },
        {
            "properties": {
                "model_status": {"const": "UNAVAILABLE"},
                "model_version": {"type": "null"},
                "risk_factors": {"maxItems": 0},
            }
        },
        {
            "properties": {
                "model_status": {"const": "NOT_APPLICABLE"},
                "model_version": {"type": "null"},
                "risk_factors": {"maxItems": 0},
                "applicability": {
                    "anyOf": [
                        {"type": "null"},
                        {
                            "type": "object",
                            "properties": {"status": {"const": "NOT_APPLICABLE"}},
                            "required": ["status"],
                        },
                    ]
                },
            }
        },
    ]
    for model_name in (
        "CompletedProjection",
        "LimitedProjectionWithMode",
        "LimitedProjectionWithoutMode",
    ):
        schemas[model_name].setdefault("allOf", []).extend(
            [{"oneOf": projection_sources}, {"oneOf": projection_models}]
        )

    mode_rules = {
        "VERIFIED": {
            "properties": {"official_reasons": {"minItems": 1}},
        },
        "INDEPENDENT": {
            "properties": {
                "official_reasons": {"maxItems": 0},
                "risk_factors": {"minItems": 1},
            },
        },
        "FACTS_ONLY": {
            "properties": {
                "official_reasons": {"maxItems": 0},
                "risk_factors": {"maxItems": 0},
                "facts": {"minItems": 1},
            },
        },
    }
    for model_name in ("CompletedProjection", "LimitedProjectionWithMode"):
        schemas[model_name]["allOf"].append(
            {
                "oneOf": [
                    {"properties": {"mode": {"const": mode}, **rule["properties"]}}
                    for mode, rule in mode_rules.items()
                ]
            }
        )
    schemas["LimitedProjectionWithoutMode"].setdefault("allOf", []).append(
        {
            "properties": {
                "status": {"const": "LIMITED"},
                "mode": {"type": "null"},
                "official_reason_status": {"const": "UNAVAILABLE"},
                "official_reasons": {"maxItems": 0},
                "risk_factors": {"maxItems": 0},
                "facts": {"maxItems": 0},
                "recommendations": {"maxItems": 0},
                "summary": {"const": "Объяснение сейчас недоступно."},
                "capabilities": {
                    "type": "object",
                    "properties": {"risk_simulation": {"const": False}},
                    "required": ["risk_simulation"],
                },
            }
        }
    )

    for schema_name in ("DeliveryEnvelope", "DeliveryReceiptRequest"):
        schemas[schema_name]["properties"]["delivery_token"]["writeOnly"] = False
        schemas[schema_name]["properties"]["delivery_token"]["x-sensitive"] = True
        schemas[schema_name]["properties"]["delivery_token"]["description"] = (
            "Opaque bank-server token. Never expose to the borrower, history, "
            "shared cache, logs, traces or metrics."
        )

    schemas["ExplanationLimited"] = {
        "oneOf": [
            _ref("ExplanationLimitedWithModeResponse"),
            _ref("ExplanationLimitedWithoutModeResponse"),
        ],
        "description": (
            "LIMITED with a non-null mode may carry delivery only when policy and typed-assertion "
            "eligibility allow it. mode=null is a separate branch without a delivery property."
        ),
    }
    schemas["ExplanationGetResponse"] = {
        "oneOf": [
            _ref("ExplanationPendingResponse"),
            _ref("ExplanationSupersededResponse"),
            _ref("ExplanationFailedResponse"),
            _ref("ExplanationCompletedResponse"),
            _ref("ExplanationLimited"),
        ],
        "description": (
            "Disjoint GET branches. REVIEW_REQUIRED is internal and "
            "does not create a public branch."
        ),
    }
    schemas["QuestionRequest"] = {
        "oneOf": [_ref("FreeQuestionRequest"), _ref("TypedQuestionRequest")],
        "description": "Exactly one free-text or typed-intent request shape is accepted.",
    }

    schemas["QuestionResponse"]["allOf"] = [
        {
            "oneOf": [
                {
                    "properties": {
                        "answer_status": {"const": "ANSWERED"},
                        "answer": {"type": "string", "minLength": 1},
                        "available_topics": {"maxItems": 0},
                    },
                    "required": ["answer"],
                },
                {
                    "properties": {
                        "answer_status": {"const": "TOPICS_SUGGESTED"},
                        "answer": {"type": "null"},
                        "available_topics": {"minItems": 1},
                    },
                    "required": ["answer"],
                },
                {
                    "properties": {
                        "answer_status": {"const": "UNAVAILABLE"},
                        "answer": {"type": "null"},
                        "available_topics": {"maxItems": 0},
                    },
                    "required": ["answer"],
                },
            ]
        }
    ]

    schemas["ScenarioResponse"]["allOf"] = [
        {
            "oneOf": [
                {
                    "properties": {
                        "status": {"const": "SUPPORTED"},
                        "code": {"type": "null"},
                    }
                },
                {
                    "properties": {
                        "status": {"const": "UNSUPPORTED"},
                        "code": {"const": "SCENARIO_UNSUPPORTED"},
                    },
                    "required": ["code"],
                },
            ]
        }
    ]

    parameters = {
        "IdempotencyKey": {
            "name": "Idempotency-Key",
            "in": "header",
            "required": True,
            "schema": {"type": "string", "minLength": 1, "maxLength": 128},
            "description": (
                "Transport retry key scoped to authenticated organization, stable integration, "
                "operation and target resource. Excluded from the semantic fingerprint. "
                "The fingerprint uses SHA-256 over canonical creditshield.rest.v1 operation data; "
                "current access is checked before replay/conflict, and new-operation preconditions "
                "are checked only after replay lookup."
            ),
            "x-creditshield-scope": [
                "authenticated_organization",
                "stable_integration_id",
                "openapi_operation_id",
                "target_resource_id_or_null",
            ],
            "x-creditshield-fingerprint": {
                "algorithm": "SHA-256",
                "schema_version": "creditshield.rest.v1",
                "canonicalization": "creditshield.canonical-json.v1",
                "formula": (
                    "H([op-v1, schema_version, operation, target, body, context_ref, "
                    "subject, profile_version, expected_dialog_version, semantic_params])"
                ),
                "excluded": [
                    "Idempotency-Key",
                    "Authorization",
                    "X-Request-ID",
                    "trace_id",
                    "delivery_token",
                ],
            },
            "x-creditshield-replay-order": [
                "current_access_and_object_binding",
                "idempotency_conflict_or_exact_replay",
                "new_operation_version_preconditions",
                "atomic_persist",
            ],
        },
        "DecisionContextId": {
            "name": "Decision-Context-Id",
            "in": "header",
            "required": True,
            "schema": {"type": "string", "minLength": 1, "maxLength": 128},
            "description": (
                "Immutable context ID issued for this integration and bound payload hash."
            ),
            "x-creditshield-context-ref": "[context_id, context_version]",
        },
    }
    return {
        "schemas": schemas,
        "parameters": parameters,
        "securitySchemes": {
            "ServiceBearer": {
                "type": "http",
                "scheme": "bearer",
                "bearerFormat": "opaque service credential",
                "description": (
                    "Bank/MFO server-to-server credential. Organization and stable integration "
                    "identity are derived from the verified credential, never from request JSON."
                ),
            }
        },
    }


def _body_examples(*pairs: tuple[str, str, str]) -> dict[str, dict[str, Any]]:
    return {key: _example(key, summary, file_name) for key, summary, file_name in pairs}


def _post(
    *,
    operation_id: str,
    tag: str,
    summary: str,
    path_parameter: tuple[str, str] | None = None,
    body_schema: dict[str, Any] | None = None,
    body_description: str = "",
    body_examples: dict[str, dict[str, Any]] | None = None,
    success_status: str,
    success_description: str,
    success_schema: dict[str, Any] | None = None,
    success_examples: dict[str, dict[str, Any]] | None = None,
    location: str | None = None,
    context: bool = False,
    permission: str,
    description: str,
) -> dict[str, Any]:
    operation: dict[str, Any] = {
        "operationId": operation_id,
        "tags": [tag],
        "summary": summary,
        "description": description,
        "x-creditshield-runtime-status": RUNTIME_STATUS.get(operation_id, "contract-only"),
        "x-required-permission": permission,
        "x-creditshield-idempotency-target": (
            path_parameter[0] if path_parameter is not None else None
        ),
        "x-creditshield-idempotency-context-ref-source": (
            "Decision-Context-Id"
            if context
            else "none"
            if operation_id == "registerDecisionContext"
            else "stored_context_for_target_revision"
        ),
        "security": [{"ServiceBearer": []}],
        "parameters": _operation_parameters(path_parameter, idempotency=True, context=context),
        "responses": {
            success_status: _response(
                success_description,
                success_schema,
                examples=success_examples,
                location=location,
            ),
            **_error_responses(),
        },
    }
    if body_schema is not None:
        operation["requestBody"] = _request_body(body_schema, body_description, body_examples)
    return operation


def _get(
    *,
    operation_id: str,
    tag: str,
    summary: str,
    path_parameter: tuple[str, str],
    permission: str,
    success_schema: dict[str, Any],
    success_description: str,
    success_examples: dict[str, dict[str, Any]] | None = None,
    description: str,
) -> dict[str, Any]:
    return {
        "operationId": operation_id,
        "tags": [tag],
        "summary": summary,
        "description": description,
        "x-creditshield-runtime-status": RUNTIME_STATUS.get(operation_id, "contract-only"),
        "x-required-permission": permission,
        "security": [{"ServiceBearer": []}],
        "parameters": [_path_parameter(*path_parameter)],
        "responses": {
            "200": _response(success_description, success_schema, examples=success_examples),
            **_error_responses(),
        },
    }


def _event_schema(model_name: str, destination: str) -> None:
    model = getattr(api_schemas, model_name)
    schema, _ = _schema_for_model(model)
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["$id"] = f"https://creditshield.example/schemas/{destination}"
    target = EVENT_SCHEMAS / destination
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def build_contract() -> dict[str, Any]:
    components = _components()
    paths: dict[str, Any] = {
        "/health/live": {
            "get": {
                "operationId": "getLiveness",
                "tags": ["health"],
                "summary": "Process liveness",
                "x-creditshield-runtime-status": "implemented",
                "security": [],
                "responses": {
                    "200": _response("Process is alive.", _ref("HealthResponse"), versioned=False)
                },
            }
        },
        "/health/ready": {
            "get": {
                "operationId": "getReadiness",
                "tags": ["health"],
                "summary": "Dependency readiness",
                "x-creditshield-runtime-status": "implemented",
                "security": [],
                "responses": {
                    "200": _response(
                        "Required dependencies are reachable.",
                        _ref("HealthResponse"),
                        versioned=False,
                    ),
                    "503": _error_response(
                        "Required dependency is unavailable.",
                        code="DEPENDENCY_UNAVAILABLE",
                        detail="A required dependency is unavailable.",
                        retry_after=True,
                        example_file="error-dependency-unavailable.json",
                        versioned=False,
                    ),
                },
            }
        },
    }

    paths["/v1/decision-contexts"] = {
        "post": _post(
            operation_id="registerDecisionContext",
            tag="decisions",
            summary="Register an immutable trusted decision context",
            body_schema=_ref("DecisionContextCreateRequest"),
            body_description=(
                "The authenticated service principal supplies a pseudonymous subject reference, "
                "profile and data_hash. Organization/integration are derived from the "
                "service credential."
            ),
            body_examples=_body_examples(
                (
                    "registerDecisionContext",
                    "Register context for a declined decision",
                    "decision-context-request.json",
                ),
                (
                    "registerRevisionContext",
                    "Register context for a correction",
                    "revision-context-request.json",
                ),
            ),
            success_status="201",
            success_description="Immutable trusted context registered.",
            success_schema=_ref("DecisionContextCreateResponse"),
            success_examples={
                "created": _example("created", "Context created", "decision-context-response.json")
            },
            permission="contexts:write",
            description=(
                "A context is immutable and bound to one organization, integration, "
                "subject, product, "
                "profile version, operation and data_hash. Exact replay returns the "
                "original context ID. "
                "No caller-supplied tenant_id or organization_id is accepted."
            ),
        )
    }
    paths["/v1/decisions"] = {
        "post": _post(
            operation_id="createDecision",
            tag="decisions",
            summary="Register an already-declined decision and immutable feature snapshot",
            body_schema=_ref("DecisionFeatures"),
            body_description=(
                "Exactly ten feature keys. Trusted metadata and context are outside "
                "this model vector."
            ),
            body_examples={
                "gmscSynthetic": _example(
                    "gmscSynthetic", "Synthetic feature vector", "decision-features.json"
                )
            },
            success_status="201",
            success_description="Decision and first immutable revision accepted.",
            success_schema=_ref("DecisionCreatedResponse"),
            success_examples={
                "created": _example(
                    "created", "Decision registered", "decision-created-response.json"
                )
            },
            context=True,
            permission="decisions:write",
            description=(
                "Registers a bank decision that has already been declined. "
                "CreditShield does not make "
                "or reproduce the bank's approval/decline decision. When "
                "external_decision_id is absent, "
                "identical feature vectors are never merged; commercial usage remains "
                "ineligible unless "
                "the bank profile defines an approved stable business identity."
            ),
        )
    }
    paths["/v1/decisions/{decision_id}/revisions"] = {
        "post": _post(
            operation_id="createDecisionRevision",
            tag="decisions",
            summary="Create a new immutable correction revision",
            path_parameter=("decision_id", "Stable CreditShield decision ID."),
            body_schema=_ref("DecisionRevisionRequest"),
            body_description=(
                "Correction reason, prior revision and optimistic version plus exact "
                "ten-field snapshot."
            ),
            body_examples={
                "correction": _example(
                    "correction", "Correct one source snapshot", "decision-revision-request.json"
                )
            },
            success_status="201",
            success_description=(
                "New revision created; previous revision becomes SUPERSEDED atomically."
            ),
            success_schema=_ref("DecisionRevisionResponse"),
            success_examples={
                "created": _example(
                    "created", "Revision created", "decision-revision-response.json"
                )
            },
            context=True,
            permission="decisions:revise",
            description=(
                "The new Decision-Context-Id must belong to the same bank, subject "
                "and decision and "
                "must be bound to the revision data_hash. Exactly one concurrent "
                "correction can win. "
                "The old snapshot remains immutable; late workers are fenced by "
                "revision/version checks."
            ),
        )
    }
    paths["/v1/decisions/{decision_id}/explanations"] = {
        "post": _post(
            operation_id="createExplanation",
            tag="explanations",
            summary="Queue an explanation for the current decision revision",
            path_parameter=("decision_id", "Stable CreditShield decision ID."),
            success_status="202",
            success_description="Asynchronous explanation job accepted.",
            success_schema=_ref("ExplanationAcceptedResponse"),
            success_examples={
                "queued": _example("queued", "Job accepted", "explanation-accepted-response.json")
            },
            location="/v1/explanations/exp_demo_01",
            permission="explanations:create",
            description=(
                "No request body is required; the canonical operation body is null. "
                "The server pins the "
                "current revision and resource versions at acceptance. The caller "
                "cannot select or force "
                "FACTS_ONLY/INDEPENDENT/VERIFIED; the mode is selected from current "
                "permissions and evidence."
            ),
        )
    }
    get_examples = {
        "queued": _example("queued", "Queued", "explanation-queued.json"),
        "running": _example("running", "Running", "explanation-running.json"),
        "superseded": _example("superseded", "Superseded revision", "explanation-superseded.json"),
        "failed": _example("failed", "Failed without projection", "explanation-failed.json"),
        "completed": _example(
            "completed",
            "Completed FACTS_ONLY projection with delivery",
            "explanation-completed-with-delivery.json",
        ),
        "limited": _example(
            "limited",
            "Limited projection with one permitted fact",
            "explanation-limited-facts-only.json",
        ),
        "limitedNullMode": _example(
            "limitedNullMode",
            "No permissible assertions; no delivery",
            "explanation-limited-null-mode.json",
        ),
    }
    paths["/v1/explanations/{explanation_id}"] = {
        "get": _get(
            operation_id="getExplanation",
            tag="explanations",
            summary="Read current status and freshly filtered permitted projection",
            path_parameter=("explanation_id", "Stable explanation resource ID."),
            permission="explanations:read",
            success_schema=_ref("ExplanationGetResponse"),
            success_description=(
                "Exactly one status branch; GET is read-only and never creates a usage unit."
            ),
            success_examples=get_examples,
            description=(
                "Before returning protected data, the server checks "
                "readiness/quarantine, current access, "
                "revision currentness and job phase, then rebuilds the projection "
                "under current disclosure "
                "permissions. Old revisions return SUPERSEDED with no projection or "
                "delivery. Historical "
                "dialog/review reads use current filtering. Internal REVIEW_REQUIRED "
                "is never serialized."
            ),
        )
    }
    paths["/v1/explanations/{explanation_id}/delivery-receipts"] = {
        "post": _post(
            operation_id="createDeliveryReceipt",
            tag="delivery",
            summary="Confirm client display of an issued explanation projection",
            path_parameter=("explanation_id", "Stable explanation resource ID."),
            body_schema=_ref("DeliveryReceiptRequest"),
            body_description=(
                "Exact delivery envelope fields plus event=CLIENT_DISPLAYED and displayed_at."
            ),
            body_examples={
                "receipt": _example(
                    "receipt", "Client display confirmation", "delivery-receipt-request.json"
                )
            },
            success_status="201",
            success_description=(
                "New valid display receipt accepted; any eligible usage event is "
                "committed atomically."
            ),
            success_schema=_ref("DeliveryReceiptResponse"),
            success_examples={
                "created": _example(
                    "created", "First accepted receipt", "delivery-receipt-response.json"
                )
            },
            permission="delivery:confirm",
            description=(
                "The receipt confirms CLIENT_DISPLAYED by the bank, not receipt by a "
                "bank server. A new "
                "receipt must pass token, subject, revision, projection, rule, expiry "
                "and current-permission "
                "checks. received_at >= expires_at is expired; displayed_at is "
                "checked separately against "
                "the configured clock-skew tolerance. Exact business repeats return "
                "200 and the original "
                "receipt ID, even after token expiry, subject to current access. An "
                "occupied Idempotency-Key "
                "with another fingerprint returns 409 before delivery_id repeat lookup."
            ),
        )
    }
    receipt_post = paths["/v1/explanations/{explanation_id}/delivery-receipts"]["post"]
    receipt_post["responses"]["200"] = _response(
        "Exact business retry accepted; return the original receipt ID "
        "without new usage or outbox events.",
        _ref("DeliveryReceiptResponse"),
        examples={
            "duplicate": _example(
                "duplicate", "Duplicate receipt", "delivery-receipt-duplicate-response.json"
            )
        },
    )
    paths["/v1/explanations/{explanation_id}/questions"] = {
        "post": _post(
            operation_id="askExplanationQuestion",
            tag="dialogs",
            summary="Create or continue a dialog within one explanation's permitted facts",
            path_parameter=("explanation_id", "Explanation resource that owns the conversation."),
            body_schema=_ref("QuestionRequest"),
            body_description="Exactly one free-text question or a typed question intent.",
            body_examples={
                "freeText": _example(
                    "freeText", "Free text question", "question-free-request.json"
                ),
                "typedCalculation": _example(
                    "typedCalculation", "Typed calculation intent", "question-typed-request.json"
                ),
            },
            success_status="201",
            success_description=(
                "First dialog message accepted; continuation of an existing dialog returns 200."
            ),
            success_schema=_ref("QuestionResponse"),
            success_examples={
                "answered": _example("answered", "Example typed response", "question-response.json")
            },
            permission="dialogs:write",
            description=(
                "If dialog_id is absent, a dialog is created. For continuation, dialog_id and "
                "expected_dialog_version are both required. Exact replay returns the "
                "original message ID "
                "without re-execution even if the dialog has advanced. Unknown "
                "free-text topics return "
                "TOPICS_SUGGESTED and an allowlisted topic list. Messages and "
                "scenarios do not create a "
                "second decision usage unit. New questions on a superseded revision return 409."
            ),
        )
    }
    question_post = paths["/v1/explanations/{explanation_id}/questions"]["post"]
    question_post["responses"]["200"] = _response(
        "Existing dialog continuation accepted; dialog version is incremented once.",
        _ref("QuestionResponse"),
        examples={
            "continued": _example("continued", "Dialog continuation", "question-response.json")
        },
    )
    paths["/v1/dialogs/{dialog_id}"] = {
        "get": _get(
            operation_id="getDialog",
            tag="dialogs",
            summary="Read a dialog with current disclosure filtering",
            path_parameter=("dialog_id", "Stable dialog resource ID."),
            permission="dialogs:read",
            success_schema=_ref("DialogResponse"),
            success_description=(
                "Dialog history; old revisions are marked historical and filtered "
                "using current rights."
            ),
            success_examples={
                "history": _example("history", "Dialog history", "dialog-response.json")
            },
            description=(
                "GET is read-only. For a superseded revision the allowed historical "
                "dialog can be read, "
                "but new questions cannot be appended. Revoked facts must not "
                "reappear in old assistant "
                "messages; user messages remain subject to the bank's retention policy."
            ),
        )
    }
    paths["/v1/explanations/{explanation_id}/scenarios"] = {
        "post": _post(
            operation_id="createScenario",
            tag="scenarios",
            summary="Recalculate an allowed what-if change without changing the source snapshot",
            path_parameter=("explanation_id", "Explanation resource and base revision."),
            body_schema=_ref("ScenarioCreateRequest"),
            body_description="Base revision/version plus a non-empty partial feature patch.",
            body_examples={
                "scenario": _example(
                    "scenario", "Change one permitted numeric input", "scenario-request.json"
                )
            },
            success_status="200",
            success_description="Scenario is either SUPPORTED or explicitly UNSUPPORTED.",
            success_schema=_ref("ScenarioResponse"),
            success_examples={
                "unsupported": _example(
                    "unsupported",
                    "Insufficient evidence for this scenario",
                    "scenario-unsupported-response.json",
                )
            },
            permission="scenarios:write",
            description=(
                "Only fields allowed by the pinned bank profile may be changed. The "
                "full scenario pipeline "
                "must be rerun; unsupported/dependent fields produce "
                "SCENARIO_UNSUPPORTED. The source "
                "snapshot is immutable. A superseded base revision returns 409. No "
                "output is a bank decision "
                "or a promise of approval."
            ),
        )
    }
    paths["/v1/explanations/{explanation_id}/reviews"] = {
        "post": _post(
            operation_id="createReview",
            tag="reviews",
            summary="Register a dispute about source data or an explanation",
            path_parameter=("explanation_id", "Explanation resource being disputed."),
            body_schema=_ref("ReviewCreateRequest"),
            body_description=(
                "Dispute category, reason code and optional disputed feature references/message."
            ),
            body_examples={
                "review": _example(
                    "review", "Register an incorrect-data review", "review-create-request.json"
                )
            },
            success_status="201",
            success_description=(
                "Review registered as CREATED; no claim of bank delivery or review is implied."
            ),
            success_schema=_ref("ReviewCreatedResponse"),
            success_examples={
                "created": _example("created", "Review registered", "review-created-response.json")
            },
            permission="reviews:create",
            description=(
                "Review creation does not change the bank decision or decision "
                "snapshot. The outbox first "
                "queues a request; DELIVERED requires bank confirmation; IN_REVIEW "
                "requires an authoritative "
                "bank event. New reviews against a superseded revision return 409."
            ),
        )
    }
    paths["/v1/reviews/{review_id}"] = {
        "get": _get(
            operation_id="getReview",
            tag="reviews",
            summary="Read the permitted review lifecycle and history",
            path_parameter=("review_id", "Stable review resource ID."),
            permission="reviews:read",
            success_schema=_ref("ReviewResponse"),
            success_description="Current externally confirmed review state and history.",
            success_examples={
                "created": _example("created", "Current review state", "review-response.json")
            },
            description=(
                "The status is the last accepted state, not evidence that the bank "
                "received or considered "
                "the request. Exact duplicate bank events are no-ops; event conflicts "
                "freeze transitions "
                "until authoritative reconciliation."
            ),
        )
    }
    paths["/v1/reviews/{review_id}/events"] = {
        "post": _post(
            operation_id="acceptReviewEvent",
            tag="reviews",
            summary="Accept a bank-authenticated review state event or reconciliation result",
            path_parameter=("review_id", "Stable review resource ID."),
            body_schema=_ref("ReviewEventRequest"),
            body_description=(
                "Bank business event identity, monotonic version, expected state "
                "version and timestamp."
            ),
            body_examples={
                "stateChanged": _example(
                    "stateChanged", "Bank confirms review has started", "review-event-request.json"
                )
            },
            success_status="200",
            success_description="Event accepted or exact duplicate ignored.",
            success_schema=_ref("ReviewEventAcceptedResponse"),
            success_examples={
                "accepted": _example(
                    "accepted", "Bank event accepted", "review-event-response.json"
                )
            },
            permission="reviews:events:write",
            description=(
                "Business event_id is distinct from Idempotency-Key. Same event_id "
                "and payload is a no-op; "
                "same event_id with changed payload returns 409 and freezes "
                "transitions. Competing state "
                "changes for the same expected version also return 409 and require "
                "bank reconciliation. "
                "Do not choose CANCELLED versus RESOLVED by delivery timestamp."
            ),
        )
    }

    _event_schema("ExplanationReadyEvent", "explanation-ready.v1.schema.json")
    _event_schema("UsageRecordedEvent", "usage-recorded.v1.schema.json")

    return {
        "openapi": "3.1.0",
        "info": {
            "title": "CreditShield Core + API",
            "version": "1.0.0",
            "description": (
                "REST API major version v1 and integration design contract. Runtime status "
                "is declared per operation: implemented routes persist trusted contexts, "
                "decisions/revisions, enqueue jobs, and support dialog/review create/read; "
                "partial routes deliberately return limited or unavailable results until "
                "typed evidence, delivery-token issuance, Qwen answering, scenario policy, "
                "and bank event authority are approved and integrated. The worker remains "
                "standby. No billing, bank approval model or bank adapter is implied."
            ),
            "x-contract-revision": "1",
        },
        "servers": [{"url": "http://localhost:8000", "description": "Local development only"}],
        "security": [{"ServiceBearer": []}],
        "tags": [
            {"name": "health"},
            {"name": "decisions"},
            {"name": "explanations"},
            {"name": "delivery"},
            {"name": "dialogs"},
            {"name": "scenarios"},
            {"name": "reviews"},
        ],
        "paths": paths,
        "components": components,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="fail if committed contract is stale")
    args = parser.parse_args()
    expected = json.dumps(build_contract(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if args.check:
        if not OUTPUT.exists() or OUTPUT.read_text(encoding="utf-8") != expected:
            raise SystemExit(
                "contracts/openapi.json is missing or stale; run the generator and review the diff"
            )
        print("OpenAPI contract is up to date")
        return 0
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(expected, encoding="utf-8")
    print(f"Wrote {OUTPUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
