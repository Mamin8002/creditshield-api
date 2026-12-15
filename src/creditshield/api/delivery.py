"""HTTP endpoint for bank-confirmed client display receipts."""

from __future__ import annotations

from typing import Any, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from creditshield.api.errors import ApiProblem
from creditshield.api.schemas import DeliveryReceiptRequest, DeliveryReceiptResponse
from creditshield.application.decisions import AuthenticationFailure, IdempotencyMismatch
from creditshield.application.delivery import DeliveryConflict, accept_delivery_receipt

router = APIRouter(prefix="/v1", tags=["delivery receipts"])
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
    gateway = getattr(request.app.state, "delivery_workflow_gateway", None)
    if gateway is None:
        raise ApiProblem(
            status_code=503,
            code="DEPENDENCY_UNAVAILABLE",
            detail="A required dependency is unavailable.",
            retry_after=5,
        )
    return gateway


@router.post(
    "/explanations/{explanation_id}/delivery-receipts",
    response_model=DeliveryReceiptResponse,
    status_code=201,
    responses={200: {"model": DeliveryReceiptResponse}},
    operation_id="createDeliveryReceipt",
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
    authorization: HTTPAuthorizationCredentials | None = _bearer_dependency,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> DeliveryReceiptResponse:
    if not idempotency_key:
        raise ApiProblem(
            status_code=422, code="VALIDATION_ERROR", detail="Idempotency-Key is required."
        )
    try:
        result = await accept_delivery_receipt(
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
    except (IdempotencyMismatch, DeliveryConflict) as exc:
        raise ApiProblem(
            status_code=409,
            code=(
                "IDEMPOTENCY_CONFLICT"
                if isinstance(exc, IdempotencyMismatch)
                else "DELIVERY_CONFLICT"
            ),
            detail="The receipt conflicts with an earlier operation or issued delivery.",
        ) from exc
    except ValueError as exc:
        raise ApiProblem(
            status_code=409,
            code="DELIVERY_CONFLICT",
            detail="The receipt cannot be reconciled with an issued delivery.",
        ) from exc
    except RuntimeError as exc:
        raise ApiProblem(
            status_code=503,
            code="DEPENDENCY_UNAVAILABLE",
            detail="A current disclosure policy is unavailable.",
            retry_after=5,
        ) from exc
    response.headers["API-Version"] = "1"
    if result.duplicate:
        response.status_code = 200
    return DeliveryReceiptResponse(
        receipt_id=str(result.receipt_id),
        delivery_id=result.delivery_id,
        accepted_at=result.accepted_at,
        duplicate=result.duplicate,
        metering_status=cast(Any, result.metering_status),
        usage_operation_id=(
            str(result.usage_operation_id) if result.usage_operation_id is not None else None
        ),
    )
