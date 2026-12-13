"""Generate the versioned static design contract from the transport schemas."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from creditshield.api.schemas import ApiErrorResponse, DecisionFeatures, HealthResponse

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "contracts" / "openapi.json"


def _ref(name: str) -> dict[str, str]:
    return {"$ref": f"#/components/schemas/{name}"}


def _response(description: str, schema: dict[str, Any] | None = None) -> dict[str, Any]:
    content = {"application/json": {"schema": schema}} if schema else {}
    return {"description": description, **({"content": content} if content else {})}


def _error_response(description: str) -> dict[str, Any]:
    return _response(description, _ref("ApiErrorResponse"))


def _object(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": properties,
        "required": required,
    }


def _status_schemas() -> dict[str, Any]:
    status_text = {"type": "string", "enum": ["QUEUED", "RUNNING"]}
    projection = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "id": {"type": "string"},
            "status": {"type": "string", "enum": ["COMPLETED", "LIMITED"]},
            "mode": {
                "type": ["string", "null"],
                "enum": ["VERIFIED", "INDEPENDENT", "FACTS_ONLY", None],
            },
            "official_reasons": {
                "type": "array",
                "items": {
                    "type": "object",
                    "description": "Bank-approved reason entries from the trusted bank catalog.",
                },
            },
            "official_reason_status": {
                "type": "string",
                "enum": ["CONFIRMED", "UNAVAILABLE"],
            },
            "risk_factors": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "code": {"type": "string"},
                        "direction": {"type": "string"},
                        "title": {"type": "string"},
                        "explanation": {"type": "string"},
                    },
                    "additionalProperties": False,
                    "required": ["code", "direction", "title", "explanation"],
                    "description": (
                        "A model factor; its evidence links may reference only permitted facts."
                    ),
                },
            },
            "facts": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "field": {"type": "string"},
                        "value": {},
                    },
                    "required": ["field", "value"],
                },
            },
            "model_status": {"type": "string"},
            "model_version": {"type": ["string", "null"]},
            "applicability": {
                "type": "object",
                "description": (
                    "Permitted model applicability metadata; "
                    "exact diagnostic details are not public."
                ),
            },
            "summary": {"type": "string"},
            "recommendations": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "related_factor": {"type": "string"},
                        "related_reason": {"type": "string"},
                    },
                    "anyOf": [
                        {"required": ["related_factor"]},
                        {"required": ["related_reason"]},
                    ],
                    "description": (
                        "Each item must reference a permitted related_factor or related_reason."
                    ),
                },
            },
            "capabilities": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "risk_simulation": {"type": "boolean"},
                    "bank_decision_simulation": {"type": "boolean"},
                },
                "required": ["risk_simulation", "bank_decision_simulation"],
            },
        },
        "required": [
            "id",
            "status",
            "mode",
            "official_reasons",
            "official_reason_status",
            "risk_factors",
            "facts",
            "model_status",
            "summary",
            "recommendations",
            "capabilities",
        ],
    }
    return {
        "ExplanationPending": {
            **_object(
                {
                    "id": {"type": "string"},
                    "status": status_text,
                    "terminal": {"const": False},
                    "poll_after_ms": {"type": "integer", "minimum": 1},
                },
                ["id", "status", "terminal", "poll_after_ms"],
            ),
            "description": "Non-terminal. Projection and delivery are deliberately absent.",
        },
        "ExplanationSuperseded": {
            **_object(
                {
                    "id": {"type": "string"},
                    "status": {"const": "SUPERSEDED"},
                    "terminal": {"const": True},
                },
                ["id", "status", "terminal"],
            ),
            "description": "Terminal stale revision. No projection or delivery.",
        },
        "ExplanationFailed": {
            **_object(
                {
                    "id": {"type": "string"},
                    "status": {"const": "FAILED"},
                    "terminal": {"const": True},
                    "code": {"const": "COMPUTATION_FAILED"},
                },
                ["id", "status", "terminal", "code"],
            ),
            "description": "Terminal computation failure. No projection or delivery.",
        },
        "ExplanationCompleted": {
            **_object(
                {
                    "id": {"type": "string"},
                    "status": {"const": "COMPLETED"},
                    "terminal": {"const": True},
                    "projection": {
                        **projection,
                        "properties": {
                            **projection["properties"],
                            "status": {"const": "COMPLETED"},
                            "mode": {
                                "type": "string",
                                "enum": ["VERIFIED", "INDEPENDENT", "FACTS_ONLY"],
                            },
                        },
                    },
                    "delivery": {
                        "type": "object",
                        "description": "Optional delivery envelope; never returned for null mode.",
                    },
                },
                ["id", "status", "terminal", "projection"],
            ),
            "description": "Completed projection; projection.status equals envelope status.",
        },
        "ExplanationLimited": {
            "oneOf": [
                _object(
                    {
                        "id": {"type": "string"},
                        "status": {"const": "LIMITED"},
                        "terminal": {"const": True},
                        "projection": {
                            **projection,
                            "properties": {
                                **projection["properties"],
                                "status": {"const": "LIMITED"},
                                "mode": {
                                    "type": "string",
                                    "enum": ["VERIFIED", "INDEPENDENT", "FACTS_ONLY"],
                                },
                            },
                        },
                        "delivery": {"type": "object"},
                    },
                    ["id", "status", "terminal", "projection"],
                ),
                _object(
                    {
                        "id": {"type": "string"},
                        "status": {"const": "LIMITED"},
                        "terminal": {"const": True},
                        "projection": {
                            **projection,
                            "properties": {
                                **projection["properties"],
                                "status": {"const": "LIMITED"},
                                "mode": {"type": "null"},
                            },
                        },
                    },
                    ["id", "status", "terminal", "projection"],
                ),
            ],
            "description": "Limited branch. If projection.mode is null, delivery is forbidden.",
        },
    }


def build_contract() -> dict[str, Any]:
    feature_schema = DecisionFeatures.model_json_schema(mode="validation", by_alias=True)
    error_schema = ApiErrorResponse.model_json_schema(mode="validation")
    health_schema = HealthResponse.model_json_schema(mode="validation")
    components = {
        "schemas": {
            "DecisionFeatures": feature_schema,
            "ApiErrorResponse": error_schema,
            "HealthResponse": health_schema,
            **_status_schemas(),
        },
        "parameters": {
            "IdempotencyKey": {
                "name": "Idempotency-Key",
                "in": "header",
                "required": True,
                "schema": {"type": "string", "minLength": 1, "maxLength": 128},
                "description": "Transport replay key; semantic fingerprint excludes this header.",
            },
            "DecisionContextId": {
                "name": "Decision-Context-Id",
                "in": "header",
                "required": True,
                "schema": {"type": "string", "minLength": 1, "maxLength": 128},
                "description": (
                    "Trusted context registration reference bound to the authenticated integration."
                ),
            },
        },
    }

    pending = {
        "202": _response(
            "Explanation accepted for asynchronous processing; includes resource ID and Location."
        ),
        "400": _error_response("Malformed request."),
        "401": _error_response("Authentication required."),
        "403": _error_response("Operation forbidden."),
        "404": _error_response("Resource not found or not visible to this integration."),
        "409": _error_response("Idempotency or revision conflict."),
        "422": _error_response("Request schema or profile validation failed."),
        "429": _error_response("Rate or concurrency limit reached."),
        "503": _error_response("Required dependency is unavailable."),
    }
    paths: dict[str, Any] = {
        "/health/live": {
            "get": {
                "operationId": "getLiveness",
                "tags": ["health"],
                "summary": "Process liveness",
                "responses": {"200": _response("Process is alive.", _ref("HealthResponse"))},
            }
        },
        "/health/ready": {
            "get": {
                "operationId": "getReadiness",
                "tags": ["health"],
                "summary": "Dependency readiness",
                "responses": {
                    "200": _response(
                        "Required dependencies are reachable.", _ref("HealthResponse")
                    ),
                    "503": _error_response("Required dependency is unavailable."),
                },
            }
        },
        "/v1/decision-contexts": {
            "post": {
                "operationId": "registerDecisionContext",
                "tags": ["decisions"],
                "summary": "Register an immutable trusted decision context",
                "description": (
                    "The exact context field contract awaits the signed bank profile. "
                    "This operation is not enabled in the current runtime."
                ),
                "x-creditshield-runtime-status": "contract-only",
                "requestBody": {
                    "required": True,
                    "content": {
                        "application/json": {
                            "schema": {
                                "type": "object",
                                "description": (
                                    "Schema is profile-owned and pending external approval."
                                ),
                            }
                        }
                    },
                },
                "responses": {
                    "201": _response("Trusted context created."),
                    **{k: v for k, v in pending.items() if k != "202"},
                },
            }
        },
        "/v1/decisions": {
            "post": {
                "operationId": "createDecision",
                "tags": ["decisions"],
                "summary": "Accept an already-completed bank decision and its feature snapshot",
                "description": (
                    "No CreditShield approval/decline model or new credit decision is created."
                ),
                "x-creditshield-runtime-status": "contract-only",
                "parameters": [
                    {"$ref": "#/components/parameters/IdempotencyKey"},
                    {"$ref": "#/components/parameters/DecisionContextId"},
                ],
                "requestBody": {
                    "required": True,
                    "content": {"application/json": {"schema": _ref("DecisionFeatures")}},
                },
                "responses": {
                    "201": _response("Immutable decision snapshot accepted."),
                    **{k: v for k, v in pending.items() if k != "202"},
                },
            }
        },
        "/v1/decisions/{decision_id}/explanations": {
            "post": {
                "operationId": "createExplanation",
                "tags": ["explanations"],
                "summary": "Queue an explanation for a decision revision",
                "x-creditshield-runtime-status": "contract-only",
                "parameters": [
                    {
                        "name": "decision_id",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "string"},
                    },
                    {"$ref": "#/components/parameters/IdempotencyKey"},
                ],
                "responses": pending,
            }
        },
        "/v1/explanations/{explanation_id}": {
            "get": {
                "operationId": "getExplanation",
                "tags": ["explanations"],
                "summary": "Read current permitted explanation projection",
                "x-creditshield-runtime-status": "contract-only",
                "parameters": [
                    {
                        "name": "explanation_id",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "string"},
                    }
                ],
                "responses": {
                    "200": _response(
                        "Current status or permitted projection.",
                        {
                            "oneOf": [
                                _ref(name)
                                for name in [
                                    "ExplanationPending",
                                    "ExplanationSuperseded",
                                    "ExplanationFailed",
                                    "ExplanationCompleted",
                                    "ExplanationLimited",
                                ]
                            ]
                        },
                    ),
                    **{k: v for k, v in pending.items() if k != "202"},
                },
            }
        },
        "/v1/decisions/{decision_id}/revisions": {
            "post": {
                "operationId": "createDecisionRevision",
                "tags": ["decisions"],
                "summary": "Create a new immutable decision snapshot revision",
                "x-creditshield-runtime-status": "contract-only",
                "parameters": [
                    {
                        "name": "decision_id",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "string"},
                    },
                    {"$ref": "#/components/parameters/IdempotencyKey"},
                    {"$ref": "#/components/parameters/DecisionContextId"},
                ],
                "requestBody": {
                    "required": True,
                    "content": {
                        "application/json": {
                            "schema": _object(
                                {
                                    "previous_revision_id": {"type": "string"},
                                    "expected_version": {"type": "integer", "minimum": 1},
                                    "reason_code": {"type": "string"},
                                    "features": _ref("DecisionFeatures"),
                                },
                                [
                                    "previous_revision_id",
                                    "expected_version",
                                    "reason_code",
                                    "features",
                                ],
                            )
                        }
                    },
                },
                "responses": {
                    "201": _response("New immutable revision created."),
                    **{k: v for k, v in pending.items() if k != "202"},
                },
            }
        },
    }

    contract_only_paths = {
        "/v1/explanations/{explanation_id}/delivery-receipts": (
            "createDeliveryReceipt",
            "Record an explicit bank-side display receipt.",
        ),
        "/v1/explanations/{explanation_id}/scenarios": (
            "createScenario",
            "Recalculate an allowed scenario without changing the source snapshot.",
        ),
        "/v1/explanations/{explanation_id}/questions": (
            "askExplanationQuestion",
            "Ask within the permitted facts of one explanation.",
        ),
        "/v1/explanations/{explanation_id}/reviews": (
            "createReview",
            "Register a dispute about source data or the explanation.",
        ),
    }
    for path, (operation_id, summary) in contract_only_paths.items():
        paths[path] = {
            "post": {
                "operationId": operation_id,
                "tags": ["delivery" if "receipt" in path else "explanations"],
                "summary": summary,
                "description": (
                    "Request body semantics are defined by the signed integration profile; "
                    "this route is not enabled in the current runtime."
                ),
                "x-creditshield-runtime-status": "contract-only",
                "parameters": [
                    {
                        "name": "explanation_id",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "string"},
                    },
                    {"$ref": "#/components/parameters/IdempotencyKey"},
                ],
                "requestBody": {
                    "required": True,
                    "content": {
                        "application/json": {
                            "schema": {
                                "type": "object",
                                "description": "Profile-defined payload; exact schema pending.",
                            }
                        }
                    },
                },
                "responses": {
                    "202": _response("Operation accepted."),
                    **{k: v for k, v in pending.items() if k != "202"},
                },
            }
        }
    paths["/v1/reviews/{review_id}"] = {
        "get": {
            "operationId": "getReview",
            "tags": ["reviews"],
            "summary": "Read permitted review status",
            "x-creditshield-runtime-status": "contract-only",
            "parameters": [
                {"name": "review_id", "in": "path", "required": True, "schema": {"type": "string"}}
            ],
            "responses": {
                "200": _response(
                    "Review status.",
                    {"type": "object", "description": "Public status fields are profile-owned."},
                ),
                **{k: v for k, v in pending.items() if k not in {"202", "409", "422"}},
            },
        }
    }

    return {
        "openapi": "3.1.0",
        "info": {
            "title": "CreditShield Core + API",
            "version": "0.1.0",
            "description": (
                "Versioned design contract. Only /health/live and /health/ready are enabled "
                "in the current runtime. Other operations are contract-only until their "
                "implementation phases."
            ),
        },
        "servers": [{"url": "http://localhost:8000", "description": "Local development only"}],
        "tags": [
            {"name": "health"},
            {"name": "decisions"},
            {"name": "explanations"},
            {"name": "delivery"},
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
