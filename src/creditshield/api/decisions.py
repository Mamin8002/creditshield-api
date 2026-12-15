"""HTTP routes for the decision-context registration contract."""

from __future__ import annotations

import math
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from creditshield.api.errors import ApiProblem
from creditshield.api.schemas import (
    Capabilities,
    CompletedProjection,
    DecisionContextCreateRequest,
    DecisionContextCreateResponse,
    DecisionCreatedResponse,
    DecisionFeatures,
    DecisionRevisionRequest,
    DecisionRevisionResponse,
    DeliveryEnvelope,
    ExplanationAcceptedResponse,
    ExplanationCompletedResponse,
    ExplanationFailedResponse,
    ExplanationLimitedWithModeResponse,
    ExplanationLimitedWithoutModeResponse,
    ExplanationPendingResponse,
    ExplanationSupersededResponse,
    FactProjection,
    LimitedProjectionWithMode,
    LimitedProjectionWithoutMode,
    ModelApplicability,
    OfficialReasonProjection,
    RecommendationProjection,
    RiskFactorProjection,
    ScenarioCreateRequest,
    ScenarioResponse,
)
from creditshield.application.decisions import (
    AuthenticationFailure,
    ContextAlreadyExists,
    DecisionAlreadyExists,
    IdempotencyMismatch,
    RevisionConflictError,
    register_authenticated_context,
)
from creditshield.application.decisions import register_decision as register_decision_usecase
from creditshield.application.decisions import revise_decision as revise_decision_usecase
from creditshield.application.delivery import (
    issue_delivery_envelope as issue_delivery_envelope_usecase,
)
from creditshield.application.explanations import create_unsupported_scenario
from creditshield.application.explanations import enqueue_explanation as enqueue_explanation_usecase
from creditshield.application.explanations import read_explanation as read_explanation_usecase
from creditshield.core.explanations import ClientProjection
from creditshield.domain.canonical_json import parse_json_preserving_numbers

router = APIRouter(prefix="/v1", tags=["decisions"])
service_bearer = HTTPBearer(scheme_name="ServiceBearer", auto_error=False)
service_bearer_dependency = Depends(service_bearer)


def _service_token(authorization: HTTPAuthorizationCredentials | None) -> str:
    if authorization is None:
        raise ApiProblem(
            status_code=401,
            code="UNAUTHENTICATED",
            detail="Valid service authentication is required.",
        )
    if authorization.scheme.lower() != "bearer" or not authorization.credentials:
        raise ApiProblem(
            status_code=401,
            code="UNAUTHENTICATED",
            detail="Valid service authentication is required.",
        )
    return authorization.credentials


@router.post(
    "/decision-contexts",
    response_model=DecisionContextCreateResponse,
    status_code=201,
    operation_id="registerDecisionContext",
    openapi_extra={
        "x-required-permission": "contexts:write",
        "x-creditshield-idempotency-target": None,
        "x-creditshield-idempotency-context-ref-source": "none",
    },
)
async def create_decision_context(
    body: DecisionContextCreateRequest,
    request: Request,
    response: Response,
    authorization: HTTPAuthorizationCredentials | None = service_bearer_dependency,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> DecisionContextCreateResponse:
    if not idempotency_key:
        raise ApiProblem(
            status_code=422,
            code="VALIDATION_ERROR",
            detail="Idempotency-Key is required.",
            fields=["Idempotency-Key"],
        )
    gateway = getattr(request.app.state, "context_registration_gateway", None)
    if gateway is None:
        raise ApiProblem(
            status_code=503,
            code="DEPENDENCY_UNAVAILABLE",
            detail="A required dependency is unavailable.",
            retry_after=5,
        )

    try:
        service_token = _service_token(authorization)
        related_decision_id = (
            UUID(body.related_decision_id) if body.related_decision_id is not None else None
        )
        result = await register_authenticated_context(
            gateway,
            service_token=service_token,
            subject_ref=body.subject_ref,
            subject_binding_ref=body.subject_binding_ref,
            idempotency_key=idempotency_key,
            payload=body.model_dump(mode="json"),
            related_decision_id=related_decision_id,
        )
    except AuthenticationFailure as exc:
        raise ApiProblem(
            status_code=401,
            code="UNAUTHENTICATED",
            detail="Valid service authentication is required.",
        ) from exc
    except IdempotencyMismatch as exc:
        raise ApiProblem(
            status_code=409,
            code="IDEMPOTENCY_CONFLICT",
            detail="Idempotency-Key was already used with a different request.",
        ) from exc
    except ContextAlreadyExists as exc:
        raise ApiProblem(
            status_code=409,
            code="CONTEXT_CONFLICT",
            detail="A context for this subject and operation is already registered.",
        ) from exc
    except PermissionError as exc:
        raise ApiProblem(
            status_code=403,
            code="PERMISSION_DENIED",
            detail="The requested operation is not permitted.",
        ) from exc
    except ValueError as exc:
        raise ApiProblem(
            status_code=422,
            code="VALIDATION_ERROR",
            detail="The request is incompatible with the active decision context.",
        ) from exc

    response.headers["API-Version"] = "1"
    return DecisionContextCreateResponse(
        id=str(result.context_id),
        schema_version="decision-context.v1",
        context_version=result.context_version,
        data_hash=result.data_hash,
        target_operation=result.operation,
        subject_binding_status="VERIFIED",
        registered_at=result.created_at,
    )


@router.post(
    "/decisions",
    response_model=DecisionCreatedResponse,
    status_code=201,
    operation_id="createDecision",
    openapi_extra={
        "x-required-permission": "decisions:write",
        "x-creditshield-idempotency-target": None,
        "x-creditshield-idempotency-context-ref-source": "Decision-Context-Id",
    },
)
async def create_decision(
    body: DecisionFeatures,
    request: Request,
    response: Response,
    authorization: HTTPAuthorizationCredentials | None = service_bearer_dependency,
    context_header: str | None = Header(default=None, alias="Decision-Context-Id"),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> DecisionCreatedResponse:
    if not context_header or not idempotency_key:
        raise ApiProblem(
            status_code=422,
            code="VALIDATION_ERROR",
            detail="Decision-Context-Id and Idempotency-Key are required.",
        )
    gateway = getattr(request.app.state, "decision_write_gateway", None)
    if gateway is None:
        raise ApiProblem(
            status_code=503,
            code="DEPENDENCY_UNAVAILABLE",
            detail="A required dependency is unavailable.",
            retry_after=5,
        )
    service_token = _service_token(authorization)
    try:
        context_id = UUID(context_header)
        raw_payload = parse_json_preserving_numbers(await request.body())
        if not isinstance(raw_payload, dict):
            raise ValueError("decision request must be a JSON object")
        feature_snapshot = raw_payload
        result = await register_decision_usecase(
            gateway,
            service_token=service_token,
            context_id=context_id,
            idempotency_key=idempotency_key,
            feature_snapshot=feature_snapshot,
        )
    except AuthenticationFailure as exc:
        raise ApiProblem(
            status_code=401,
            code="UNAUTHENTICATED",
            detail="Valid service authentication is required.",
        ) from exc
    except IdempotencyMismatch as exc:
        raise ApiProblem(
            status_code=409,
            code="IDEMPOTENCY_CONFLICT",
            detail="Idempotency-Key was already used with a different request.",
        ) from exc
    except DecisionAlreadyExists as exc:
        raise ApiProblem(
            status_code=409,
            code="DECISION_CONFLICT",
            detail="The external decision is already registered.",
        ) from exc
    except PermissionError as exc:
        raise ApiProblem(
            status_code=403,
            code="PERMISSION_DENIED",
            detail="The requested operation is not permitted.",
        ) from exc
    except (ValueError, TypeError) as exc:
        raise ApiProblem(
            status_code=422,
            code="VALIDATION_ERROR",
            detail="The decision does not match its trusted context.",
        ) from exc
    response.headers["API-Version"] = "1"
    return DecisionCreatedResponse(
        id=str(result.decision_id),
        revision_id=str(result.revision_id),
        revision_version=1,
        data_hash=result.data_hash,
        received_at=datetime.now(UTC),
    )


@router.post(
    "/decisions/{decision_id}/revisions",
    response_model=DecisionRevisionResponse,
    status_code=201,
    operation_id="createDecisionRevision",
    openapi_extra={
        "x-required-permission": "decisions:revise",
        "x-creditshield-idempotency-target": "decision_id",
        "x-creditshield-idempotency-context-ref-source": "Decision-Context-Id",
    },
)
async def create_decision_revision(
    decision_id: UUID,
    body: DecisionRevisionRequest,
    request: Request,
    response: Response,
    authorization: HTTPAuthorizationCredentials | None = service_bearer_dependency,
    context_header: str | None = Header(default=None, alias="Decision-Context-Id"),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> DecisionRevisionResponse:
    if not context_header or not idempotency_key:
        raise ApiProblem(
            status_code=422,
            code="VALIDATION_ERROR",
            detail="Decision-Context-Id and Idempotency-Key are required.",
        )
    gateway = getattr(request.app.state, "decision_write_gateway", None)
    if gateway is None:
        raise ApiProblem(
            status_code=503,
            code="DEPENDENCY_UNAVAILABLE",
            detail="A required dependency is unavailable.",
            retry_after=5,
        )
    service_token = _service_token(authorization)
    try:
        context_id = UUID(context_header)
        raw_payload = parse_json_preserving_numbers(await request.body())
        if not isinstance(raw_payload, dict) or not isinstance(raw_payload.get("features"), dict):
            raise ValueError("revision request must contain a feature object")
        feature_snapshot = raw_payload["features"]
        revision_body = {
            "previous_revision_id": body.previous_revision_id,
            "expected_version": body.expected_version,
            "reason_code": body.reason_code,
            "features": feature_snapshot,
        }
        result = await revise_decision_usecase(
            gateway,
            service_token=service_token,
            context_id=context_id,
            decision_id=decision_id,
            idempotency_key=idempotency_key,
            payload=revision_body,
            feature_snapshot=feature_snapshot,
            expected_version=body.expected_version,
            previous_revision_id=UUID(body.previous_revision_id),
            reason_code=body.reason_code,
        )
    except AuthenticationFailure as exc:
        raise ApiProblem(
            status_code=401,
            code="UNAUTHENTICATED",
            detail="Valid service authentication is required.",
        ) from exc
    except RevisionConflictError as exc:
        raise ApiProblem(
            status_code=409,
            code="REVISION_CONFLICT",
            detail="The decision has changed; reload its current revision.",
        ) from exc
    except IdempotencyMismatch as exc:
        raise ApiProblem(
            status_code=409,
            code="IDEMPOTENCY_CONFLICT",
            detail="Idempotency-Key was already used with a different request.",
        ) from exc
    except PermissionError as exc:
        raise ApiProblem(
            status_code=403,
            code="PERMISSION_DENIED",
            detail="The requested operation is not permitted.",
        ) from exc
    except (ValueError, TypeError) as exc:
        raise ApiProblem(
            status_code=422,
            code="VALIDATION_ERROR",
            detail="The revision does not match its trusted context.",
        ) from exc
    response.headers["API-Version"] = "1"
    return DecisionRevisionResponse(
        decision_id=str(result.decision_id),
        revision_id=str(result.revision_id),
        revision_version=result.revision_version,
        superseded_revision_id=str(result.previous_revision_id or body.previous_revision_id),
        data_hash=result.data_hash,
        received_at=datetime.now(UTC),
    )


@router.post(
    "/decisions/{decision_id}/explanations",
    response_model=ExplanationAcceptedResponse,
    status_code=202,
    operation_id="createExplanation",
    openapi_extra={
        "x-required-permission": "explanations:create",
        "x-creditshield-idempotency-target": "decision_id",
        "x-creditshield-idempotency-context-ref-source": "stored_context_for_target_revision",
    },
)
async def enqueue_explanation(
    decision_id: UUID,
    request: Request,
    response: Response,
    authorization: HTTPAuthorizationCredentials | None = service_bearer_dependency,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> ExplanationAcceptedResponse:
    if not idempotency_key:
        raise ApiProblem(
            status_code=422,
            code="VALIDATION_ERROR",
            detail="Idempotency-Key is required.",
        )
    gateway = getattr(request.app.state, "explanation_gateway", None)
    if gateway is None:
        raise ApiProblem(
            status_code=503,
            code="DEPENDENCY_UNAVAILABLE",
            detail="A required dependency is unavailable.",
            retry_after=5,
        )
    service_token = _service_token(authorization)
    try:
        explanation = await enqueue_explanation_usecase(
            gateway,
            service_token=service_token,
            decision_id=decision_id,
            idempotency_key=idempotency_key,
        )
    except AuthenticationFailure as exc:
        raise ApiProblem(
            status_code=401,
            code="UNAUTHENTICATED",
            detail="Valid service authentication is required.",
        ) from exc
    except IdempotencyMismatch as exc:
        raise ApiProblem(
            status_code=409,
            code="IDEMPOTENCY_CONFLICT",
            detail="Idempotency-Key was already used with a different request.",
        ) from exc
    except RevisionConflictError as exc:
        raise ApiProblem(
            status_code=409,
            code="EXPLANATION_CONFLICT",
            detail="The current explanation is not available for enqueue.",
        ) from exc
    except PermissionError as exc:
        raise ApiProblem(
            status_code=403,
            code="PERMISSION_DENIED",
            detail="The requested operation is not permitted.",
        ) from exc
    except RuntimeError as exc:
        raise ApiProblem(
            status_code=503,
            code="DEPENDENCY_UNAVAILABLE",
            detail="A current disclosure policy is unavailable.",
            retry_after=5,
        ) from exc
    response.headers["API-Version"] = "1"
    return ExplanationAcceptedResponse(
        id=str(explanation.explanation_id),
        decision_id=str(decision_id),
        revision_id=str(explanation.revision_id),
        revision_version=explanation.revision_version,
        status="QUEUED",
        accepted_at=explanation.created_at,
    )


@router.get(
    "/explanations/{explanation_id}",
    response_model=(
        ExplanationPendingResponse
        | ExplanationSupersededResponse
        | ExplanationFailedResponse
        | ExplanationCompletedResponse
        | ExplanationLimitedWithModeResponse
        | ExplanationLimitedWithoutModeResponse
    ),
    operation_id="getExplanation",
    openapi_extra={"x-required-permission": "explanations:read"},
)
async def get_explanation(
    explanation_id: UUID,
    request: Request,
    response: Response,
    authorization: HTTPAuthorizationCredentials | None = service_bearer_dependency,
) -> (
    ExplanationPendingResponse
    | ExplanationSupersededResponse
    | ExplanationFailedResponse
    | ExplanationCompletedResponse
    | ExplanationLimitedWithModeResponse
    | ExplanationLimitedWithoutModeResponse
):
    gateway = getattr(request.app.state, "explanation_gateway", None)
    if gateway is None:
        raise ApiProblem(
            status_code=503,
            code="DEPENDENCY_UNAVAILABLE",
            detail="A required dependency is unavailable.",
            retry_after=5,
        )
    service_token = _service_token(authorization)
    try:
        explanation = await read_explanation_usecase(
            gateway, service_token=service_token, explanation_id=explanation_id
        )
        response.headers["API-Version"] = "1"
        common_id = str(explanation.explanation_id)
        common_decision_id = str(explanation.decision_id)
        common_revision_id = str(explanation.revision_id)
        common_revision_version = explanation.revision_version
        if explanation.status in {"QUEUED", "RUNNING"}:
            return ExplanationPendingResponse(
                id=common_id,
                decision_id=common_decision_id,
                revision_id=common_revision_id,
                revision_version=common_revision_version,
                status=cast(Any, explanation.status),
                terminal=False,
                poll_after_ms=1000,
            )
        if explanation.status == "SUPERSEDED":
            return ExplanationSupersededResponse(
                id=common_id,
                decision_id=common_decision_id,
                revision_id=common_revision_id,
                revision_version=common_revision_version,
                status="SUPERSEDED",
                terminal=True,
            )
        if explanation.status == "FAILED":
            return ExplanationFailedResponse(
                id=common_id,
                decision_id=common_decision_id,
                revision_id=common_revision_id,
                revision_version=common_revision_version,
                status="FAILED",
                terminal=True,
                code="COMPUTATION_FAILED",
            )
        if (
            explanation.status not in {"COMPLETED", "LIMITED"}
            or explanation.projection_id is None
            or explanation.projection is None
        ):
            raise RuntimeError("explanation state is inconsistent")
        safe_projection = _map_client_projection(
            explanation.projection, projection_id=explanation.projection_id
        )
        delivery = None
        if safe_projection.mode is not None and (
            safe_projection.facts
            or safe_projection.official_reasons
            or safe_projection.risk_factors
        ):
            delivery_gateway = getattr(request.app.state, "delivery_workflow_gateway", None)
            if delivery_gateway is not None:
                issued = await issue_delivery_envelope_usecase(
                    delivery_gateway,
                    service_token=service_token,
                    explanation_id=explanation.explanation_id,
                    decision_id=explanation.decision_id,
                    revision_id=explanation.revision_id,
                    revision_version=explanation.revision_version,
                    result_version=explanation.result_version,
                    projection_id=explanation.projection_id,
                )
                if issued is not None:
                    delivery = DeliveryEnvelope(
                        delivery_id=issued.delivery_id,
                        delivery_token=issued.delivery_token,
                        revision_id=issued.revision_id,
                        result_version=issued.result_version,
                        projection_id=issued.projection_id,
                        rule_version=issued.rule_version,
                        issued_at=issued.issued_at,
                        expires_at=issued.expires_at,
                    )
        common: dict[str, Any] = {
            "id": common_id,
            "decision_id": common_decision_id,
            "revision_id": common_revision_id,
            "revision_version": common_revision_version,
            "result_version": explanation.result_version,
            "terminal": True,
            "projection": safe_projection,
        }
        if safe_projection.status == "COMPLETED":
            return ExplanationCompletedResponse.model_validate(
                {**common, "status": "COMPLETED", "delivery": delivery}
            )
        if safe_projection.status == "LIMITED":
            if safe_projection.mode is None:
                return ExplanationLimitedWithoutModeResponse.model_validate(
                    {**common, "status": "LIMITED"}
                )
            return ExplanationLimitedWithModeResponse.model_validate(
                {**common, "status": "LIMITED", "delivery": delivery}
            )
        raise RuntimeError("current Core projection status is inconsistent")
    except AuthenticationFailure as exc:
        raise ApiProblem(
            status_code=401,
            code="UNAUTHENTICATED",
            detail="Valid service authentication is required.",
        ) from exc
    except PermissionError as exc:
        raise ApiProblem(
            status_code=403,
            code="PERMISSION_DENIED",
            detail="The requested operation is not permitted.",
        ) from exc
    except (ValueError, RuntimeError) as exc:
        raise ApiProblem(
            status_code=503,
            code="DEPENDENCY_UNAVAILABLE",
            detail="A current disclosure policy is unavailable.",
            retry_after=5,
        ) from exc


def _map_client_projection(
    projection: ClientProjection, *, projection_id: UUID
) -> CompletedProjection | LimitedProjectionWithMode | LimitedProjectionWithoutMode:
    """Map only typed Core output into the closed HTTP response contract."""

    if projection.capabilities.bank_decision_simulation:
        raise ValueError("Core requested unsupported bank decision simulation")
    if projection.model_status == "AVAILABLE":
        raise ValueError("Core client projection is missing the required model version")
    official_reasons = [
        OfficialReasonProjection(
            code=item.code,
            title=item.title,
            explanation=item.explanation,
            evidence_refs=list(item.evidence_refs),
        )
        for item in projection.official_reasons
    ]
    facts = [
        FactProjection(field=cast(Any, item.field), value=_transport_number(item.value))
        for item in projection.facts
    ]
    risk_factors = [
        RiskFactorProjection(
            code=item.code,
            direction=cast(Any, item.direction),
            title=item.title,
            explanation=item.explanation,
            fact_refs=list(item.fact_refs),
        )
        for item in projection.risk_factors
    ]
    recommendations = [
        RecommendationProjection(
            code=item.code,
            title=item.title,
            explanation=item.explanation,
            related_factor=item.related_factor,
            related_reason=item.related_reason,
        )
        for item in projection.recommendations
    ]
    applicability = None
    if projection.model_status != "NOT_APPLICABLE":
        applicability = ModelApplicability(
            status=cast(
                Any,
                projection.model_applicability.value
                if projection.model_applicability.value != "UNAVAILABLE"
                else "NOT_EVALUATED",
            ),
            explanation="Оценка применимости модели рассчитана Core.",
        )
    values: dict[str, Any] = {
        "id": str(projection_id),
        "official_reasons": official_reasons,
        "official_reason_status": projection.official_reason_status,
        "risk_factors": risk_factors,
        "facts": facts,
        "model_status": projection.model_status,
        "model_version": None,
        "applicability": applicability,
        "summary": projection.summary,
        "recommendations": recommendations,
        "capabilities": Capabilities(
            risk_simulation=projection.capabilities.risk_simulation,
            bank_decision_simulation=False,
        ),
    }
    if projection.mode is None:
        if projection.status.value != "LIMITED":
            raise ValueError("Core mode=null projection must be LIMITED")
        return LimitedProjectionWithoutMode.model_validate(
            {**values, "status": "LIMITED", "mode": None}
        )
    if projection.status.value == "COMPLETED":
        return CompletedProjection.model_validate(
            {**values, "status": "COMPLETED", "mode": projection.mode.value}
        )
    return LimitedProjectionWithMode.model_validate(
        {**values, "status": "LIMITED", "mode": projection.mode.value}
    )


def _transport_number(value: str | int | Decimal) -> int | float:
    if isinstance(value, bool):
        raise ValueError("boolean fact values are not valid numeric transport values")
    if isinstance(value, int):
        return value
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("non-finite Decimal fact value")
        converted = float(value)
        if not math.isfinite(converted):
            raise ValueError("Decimal fact value exceeds JSON numeric range")
        if converted == 0.0 and value != 0:
            raise ValueError("Decimal fact value is below JSON numeric precision")
        return converted
    raise ValueError("non-numeric fact value cannot be represented by the API schema")


@router.post(
    "/explanations/{explanation_id}/scenarios",
    response_model=ScenarioResponse,
    status_code=200,
    operation_id="createScenario",
    openapi_extra={
        "x-required-permission": "scenarios:write",
        "x-creditshield-idempotency-target": "explanation_id",
        "x-creditshield-idempotency-context-ref-source": "stored_context_for_target_revision",
    },
)
async def create_scenario(
    explanation_id: UUID,
    body: ScenarioCreateRequest,
    request: Request,
    response: Response,
    authorization: HTTPAuthorizationCredentials | None = service_bearer_dependency,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> ScenarioResponse:
    if not idempotency_key:
        raise ApiProblem(
            status_code=422,
            code="VALIDATION_ERROR",
            detail="Idempotency-Key is required.",
        )
    gateway = getattr(request.app.state, "explanation_gateway", None)
    if gateway is None:
        raise ApiProblem(
            status_code=503,
            code="DEPENDENCY_UNAVAILABLE",
            detail="A required dependency is unavailable.",
            retry_after=5,
        )
    service_token = _service_token(authorization)
    patch_payload = body.changes.model_dump(mode="json", by_alias=True, exclude_unset=True)
    try:
        scenario = await create_unsupported_scenario(
            gateway,
            service_token=service_token,
            explanation_id=explanation_id,
            idempotency_key=idempotency_key,
            payload=body.model_dump(mode="json"),
            base_revision_id=UUID(body.base_revision_id),
            base_version=body.base_revision_version,
            changes=patch_payload,
        )
    except AuthenticationFailure as exc:
        raise ApiProblem(
            status_code=401,
            code="UNAUTHENTICATED",
            detail="Valid service authentication is required.",
        ) from exc
    except IdempotencyMismatch as exc:
        raise ApiProblem(
            status_code=409,
            code="IDEMPOTENCY_CONFLICT",
            detail="Idempotency-Key was already used with a different request.",
        ) from exc
    except RevisionConflictError as exc:
        raise ApiProblem(
            status_code=409,
            code="REVISION_CONFLICT",
            detail="The scenario base revision is no longer current.",
        ) from exc
    except PermissionError as exc:
        raise ApiProblem(
            status_code=403,
            code="PERMISSION_DENIED",
            detail="The requested operation is not permitted.",
        ) from exc
    except RuntimeError as exc:
        raise ApiProblem(
            status_code=503,
            code="DEPENDENCY_UNAVAILABLE",
            detail="A current disclosure policy is unavailable.",
            retry_after=5,
        ) from exc
    response.headers["API-Version"] = "1"
    return ScenarioResponse(
        id=str(scenario.scenario_id),
        decision_id=str(scenario.decision_id),
        revision_id=str(scenario.revision_id),
        base_revision_version=scenario.base_version,
        status="UNSUPPORTED",
        code="SCENARIO_UNSUPPORTED",
        explanation=scenario.explanation,
        changed_fields=[],
    )
