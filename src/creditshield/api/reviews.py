"""HTTP endpoints for client-created reviews and bank review callbacks."""

from __future__ import annotations

from typing import Any, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from creditshield.api.errors import ApiProblem
from creditshield.api.schemas import (
    ApiErrorResponse,
    ReviewCreatedResponse,
    ReviewCreateRequest,
    ReviewEventRequest,
    ReviewHistoryEntry,
    ReviewResponse,
    ReviewState,
)
from creditshield.application.decisions import AuthenticationFailure, IdempotencyMismatch
from creditshield.application.resources import ResourceConflict
from creditshield.application.reviews import (
    ReviewAuthorityUnavailable,
    accept_review_event,
    create_review,
    read_review,
)

router = APIRouter(prefix="/v1", tags=["reviews"])
_bearer = HTTPBearer(scheme_name="ServiceBearer", auto_error=False)
_bearer_dependency = Depends(_bearer)


def _service_token(value: HTTPAuthorizationCredentials | None) -> str:
    if value is None or value.scheme.lower() != "bearer" or not value.credentials:
        raise ApiProblem(
            status_code=401,
            code="UNAUTHENTICATED",
            detail="Valid service authentication is required.",
        )
    return value.credentials


def _gateway(request: Request) -> Any:
    gateway = getattr(request.app.state, "review_workflow_gateway", None)
    if gateway is None:
        raise ApiProblem(
            status_code=503,
            code="DEPENDENCY_UNAVAILABLE",
            detail="A required dependency is unavailable.",
            retry_after=5,
        )
    return gateway


@router.post(
    "/explanations/{explanation_id}/reviews",
    response_model=ReviewCreatedResponse,
    status_code=201,
    operation_id="createReview",
    openapi_extra={
        "x-required-permission": "reviews:create",
        "x-creditshield-idempotency-target": "explanation_id",
        "x-creditshield-idempotency-context-ref-source": "stored_context_for_target_revision",
    },
)
async def create_review_route(
    explanation_id: UUID,
    body: ReviewCreateRequest,
    request: Request,
    response: Response,
    authorization: HTTPAuthorizationCredentials | None = _bearer_dependency,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> ReviewCreatedResponse:
    if not idempotency_key:
        raise ApiProblem(
            status_code=422, code="VALIDATION_ERROR", detail="Idempotency-Key is required."
        )
    try:
        result = await create_review(
            _gateway(request),
            service_token=_service_token(authorization),
            explanation_id=explanation_id,
            idempotency_key=idempotency_key,
            payload=body.model_dump(mode="json"),
        )
    except ResourceConflict as exc:
        raise ApiProblem(
            status_code=409,
            code="REVISION_CONFLICT",
            detail="The explanation revision is no longer current.",
        ) from exc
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
    except (IdempotencyMismatch, ValueError) as exc:
        raise ApiProblem(
            status_code=409,
            code="IDEMPOTENCY_CONFLICT",
            detail="The request conflicts with an existing operation.",
        ) from exc
    except RuntimeError as exc:
        raise ApiProblem(
            status_code=503,
            code="DEPENDENCY_UNAVAILABLE",
            detail="A current disclosure policy is unavailable.",
            retry_after=5,
        ) from exc
    response.headers["API-Version"] = "1"
    return ReviewCreatedResponse(
        id=str(result.review_id),
        decision_id=str(result.decision_id),
        revision_id=str(result.revision_id),
        state="CREATED",
        state_version=1,
        created_at=result.created_at,
    )


@router.get(
    "/reviews/{review_id}",
    response_model=ReviewResponse,
    operation_id="getReview",
    openapi_extra={"x-required-permission": "reviews:read"},
)
async def get_review_route(
    review_id: UUID,
    request: Request,
    response: Response,
    authorization: HTTPAuthorizationCredentials | None = _bearer_dependency,
) -> ReviewResponse:
    try:
        result = await read_review(
            _gateway(request), service_token=_service_token(authorization), review_id=review_id
        )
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
    except RuntimeError as exc:
        raise ApiProblem(
            status_code=503,
            code="DEPENDENCY_UNAVAILABLE",
            detail="A current disclosure policy is unavailable.",
            retry_after=5,
        ) from exc
    response.headers["API-Version"] = "1"
    return ReviewResponse(
        id=str(result.id),
        decision_id=str(result.decision_id),
        revision_id=str(result.revision_id),
        state=cast(ReviewState, result.state),
        state_version=result.state_version,
        created_at=result.created_at,
        updated_at=result.updated_at,
        history=[
            ReviewHistoryEntry(
                state=cast(ReviewState, state),
                state_version=version,
                occurred_at=occurred_at,
                source=cast(Any, source),
            )
            for state, version, occurred_at, source in result.history
        ],
    )


@router.post(
    "/reviews/{review_id}/events",
    response_model=ApiErrorResponse,
    status_code=503,
    operation_id="acceptReviewEvent",
    openapi_extra={
        "x-required-permission": "reviews:events:write",
        "x-creditshield-idempotency-target": "review_id",
        "x-creditshield-idempotency-context-ref-source": "stored_context_for_target_revision",
    },
)
async def accept_review_event_route(
    review_id: UUID,
    body: ReviewEventRequest,
    request: Request,
    authorization: HTTPAuthorizationCredentials | None = _bearer_dependency,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> None:
    if not idempotency_key:
        raise ApiProblem(
            status_code=422, code="VALIDATION_ERROR", detail="Idempotency-Key is required."
        )
    try:
        await accept_review_event(
            _gateway(request),
            service_token=_service_token(authorization),
            review_id=review_id,
            idempotency_key=idempotency_key,
            payload=body.model_dump(mode="json"),
        )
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
    except ReviewAuthorityUnavailable as exc:
        raise ApiProblem(
            status_code=503,
            code="DEPENDENCY_UNAVAILABLE",
            detail="The authoritative bank review callback contract is unavailable.",
            retry_after=5,
        ) from exc
    except RuntimeError as exc:
        raise ApiProblem(
            status_code=503,
            code="DEPENDENCY_UNAVAILABLE",
            detail="A current disclosure policy is unavailable.",
            retry_after=5,
        ) from exc
