"""HTTP transport for dialogs, delivery receipts and review resources."""

from __future__ import annotations

from typing import Any, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from creditshield.api.errors import ApiProblem
from creditshield.api.schemas import (
    ApiErrorResponse,
    DeliveryReceiptRequest,
    DialogMessage,
    DialogResponse,
    FreeQuestionRequest,
    ReviewCreatedResponse,
    ReviewCreateRequest,
    ReviewEventRequest,
    ReviewHistoryEntry,
    ReviewResponse,
    ReviewState,
    TypedQuestionRequest,
)
from creditshield.application.decisions import AuthenticationFailure, RevisionConflictError
from creditshield.application.resources import (
    DialogExpired,
    ResourceConflict,
    open_review,
    read_dialog,
    read_review,
    record_delivery_receipt,
)
from creditshield.application.resources import accept_review_event as accept_review_event_usecase
from creditshield.application.resources import ask_question as ask_question_usecase

router = APIRouter(prefix="/v1", tags=["client resources"])
service_bearer = HTTPBearer(scheme_name="ServiceBearer", auto_error=False)
service_bearer_dependency = Depends(service_bearer)


def _service_token(value: HTTPAuthorizationCredentials | None) -> str:
    if value is None:
        raise ApiProblem(
            status_code=401,
            code="UNAUTHENTICATED",
            detail="Valid service authentication is required.",
        )
    if value.scheme.lower() != "bearer" or not value.credentials:
        raise ApiProblem(
            status_code=401,
            code="UNAUTHENTICATED",
            detail="Valid service authentication is required.",
        )
    return value.credentials


def _gateway(request: Request) -> Any:
    gateway = getattr(request.app.state, "resource_gateway", None)
    if gateway is None:
        raise ApiProblem(
            status_code=503,
            code="DEPENDENCY_UNAVAILABLE",
            detail="A required dependency is unavailable.",
            retry_after=5,
        )
    return gateway


@router.get(
    "/dialogs/{dialog_id}",
    response_model=DialogResponse,
    operation_id="getDialog",
    openapi_extra={"x-required-permission": "dialogs:read"},
)
async def get_dialog(
    dialog_id: UUID,
    request: Request,
    response: Response,
    authorization: HTTPAuthorizationCredentials | None = service_bearer_dependency,
) -> DialogResponse:
    try:
        result = await read_dialog(
            _gateway(request), service_token=_service_token(authorization), dialog_id=dialog_id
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
    except DialogExpired as exc:
        raise ApiProblem(
            status_code=410,
            code="DIALOG_EXPIRED",
            detail="The dialog has expired and cannot accept further messages.",
        ) from exc
    except ResourceConflict as exc:
        raise ApiProblem(
            status_code=409,
            code="DIALOG_UNAVAILABLE",
            detail="The dialog is no longer active.",
        ) from exc
    except (RuntimeError, ValueError) as exc:
        raise ApiProblem(
            status_code=503,
            code="DEPENDENCY_UNAVAILABLE",
            detail="A current disclosure policy is unavailable.",
            retry_after=5,
        ) from exc
    response.headers["API-Version"] = "1"
    return DialogResponse(
        id=str(result.id),
        explanation_id=str(result.explanation_id),
        decision_id=str(result.decision_id),
        revision_id=str(result.revision_id),
        revision_version=result.revision_version,
        historical=result.historical,
        version=result.version,
        messages=[
            DialogMessage(
                id=str(item.id),
                role=item.role,
                content=item.content,
                created_at=item.created_at,
            )
            for item in result.messages
        ],
    )


@router.post(
    "/explanations/{explanation_id}/delivery-receipts",
    response_model=ApiErrorResponse,
    operation_id="createDeliveryReceipt",
    status_code=409,
    openapi_extra={
        "x-required-permission": "delivery:confirm",
        "x-creditshield-idempotency-target": "explanation_id",
        "x-creditshield-idempotency-context-ref-source": "stored_context_for_target_revision",
    },
)
async def create_delivery_receipt(
    explanation_id: UUID,
    body: DeliveryReceiptRequest,
    request: Request,
    response: Response,
    authorization: HTTPAuthorizationCredentials | None = service_bearer_dependency,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> None:
    if not idempotency_key:
        raise ApiProblem(
            status_code=422, code="VALIDATION_ERROR", detail="Idempotency-Key is required."
        )
    try:
        await record_delivery_receipt(
            _gateway(request),
            service_token=_service_token(authorization),
            explanation_id=explanation_id,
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
    except RevisionConflictError as exc:
        raise ApiProblem(
            status_code=409,
            code="REVISION_CONFLICT",
            detail="The explanation revision is no longer current.",
        ) from exc
    except ValueError as exc:
        raise ApiProblem(
            status_code=409,
            code="DELIVERY_CONFLICT",
            detail="A current valid delivery token is unavailable.",
        ) from exc
    except RuntimeError as exc:
        raise ApiProblem(
            status_code=503,
            code="DEPENDENCY_UNAVAILABLE",
            detail="A current disclosure policy is unavailable.",
            retry_after=5,
        ) from exc


@router.post(
    "/explanations/{explanation_id}/questions",
    response_model=ApiErrorResponse,
    operation_id="askExplanationQuestion",
    status_code=503,
    openapi_extra={
        "x-required-permission": "dialogs:write",
        "x-creditshield-idempotency-target": "explanation_id",
        "x-creditshield-idempotency-context-ref-source": "stored_context_for_target_revision",
    },
)
async def ask_question(
    explanation_id: UUID,
    body: FreeQuestionRequest | TypedQuestionRequest,
    request: Request,
    authorization: HTTPAuthorizationCredentials | None = service_bearer_dependency,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> None:
    if not idempotency_key:
        raise ApiProblem(
            status_code=422, code="VALIDATION_ERROR", detail="Idempotency-Key is required."
        )
    try:
        await ask_question_usecase(
            _gateway(request),
            service_token=_service_token(authorization),
            explanation_id=explanation_id,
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
    except RevisionConflictError as exc:
        raise ApiProblem(
            status_code=409,
            code="REVISION_CONFLICT",
            detail="The explanation revision is no longer current.",
        ) from exc
    except RuntimeError as exc:
        raise ApiProblem(
            status_code=503,
            code="DEPENDENCY_UNAVAILABLE",
            detail="A safe answer is currently unavailable.",
            retry_after=5,
        ) from exc


@router.post(
    "/explanations/{explanation_id}/reviews",
    response_model=ReviewCreatedResponse,
    operation_id="createReview",
    status_code=201,
    openapi_extra={
        "x-required-permission": "reviews:create",
        "x-creditshield-idempotency-target": "explanation_id",
        "x-creditshield-idempotency-context-ref-source": "stored_context_for_target_revision",
    },
)
async def create_review(
    explanation_id: UUID,
    body: ReviewCreateRequest,
    request: Request,
    response: Response,
    authorization: HTTPAuthorizationCredentials | None = service_bearer_dependency,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> ReviewCreatedResponse:
    if not idempotency_key:
        raise ApiProblem(
            status_code=422, code="VALIDATION_ERROR", detail="Idempotency-Key is required."
        )
    try:
        result = await open_review(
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
    except ValueError as exc:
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
async def get_review(
    review_id: UUID,
    request: Request,
    response: Response,
    authorization: HTTPAuthorizationCredentials | None = service_bearer_dependency,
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
    operation_id="acceptReviewEvent",
    status_code=503,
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
    authorization: HTTPAuthorizationCredentials | None = service_bearer_dependency,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> None:
    if not idempotency_key:
        raise ApiProblem(
            status_code=422, code="VALIDATION_ERROR", detail="Idempotency-Key is required."
        )
    try:
        await accept_review_event_usecase(
            _gateway(request),
            service_token=_service_token(authorization),
            review_id=review_id,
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
    except RuntimeError as exc:
        raise ApiProblem(
            status_code=503,
            code="DEPENDENCY_UNAVAILABLE",
            detail="The authoritative bank transition contract is unavailable.",
            retry_after=5,
        ) from exc
