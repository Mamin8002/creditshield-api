"""HTTP endpoint for questions attached to an existing explanation dialog."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from creditshield.api.errors import ApiProblem
from creditshield.api.schemas import (
    ApiErrorResponse,
    FreeQuestionRequest,
    QuestionResponse,
    TypedQuestionRequest,
)
from creditshield.application.decisions import AuthenticationFailure, IdempotencyMismatch
from creditshield.application.questions import (
    QuestionDialogExpired,
    QuestionQuotaExceeded,
    QuestionRevisionSuperseded,
    QuestionSessionUnavailable,
    QuestionVersionConflict,
    ask_question,
)

router = APIRouter(prefix="/v1", tags=["questions"])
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
    gateway = getattr(request.app.state, "question_workflow_gateway", None)
    if gateway is None:
        raise ApiProblem(
            status_code=503,
            code="DEPENDENCY_UNAVAILABLE",
            detail="A required dependency is unavailable.",
            retry_after=5,
        )
    return gateway


@router.post(
    "/explanations/{explanation_id}/questions",
    response_model=QuestionResponse,
    status_code=200,
    operation_id="askExplanationQuestion",
    responses={
        201: {"model": QuestionResponse, "description": "The first question creates a dialog."},
        409: {"model": ApiErrorResponse, "description": "Dialog state or message quota conflict."},
        410: {"model": ApiErrorResponse, "description": "The dialog has expired."},
    },
    openapi_extra={
        "x-required-permission": "dialogs:write",
        "x-creditshield-idempotency-target": "explanation_id",
        "x-creditshield-idempotency-context-ref-source": "stored_context_for_target_revision",
    },
)
async def ask_explanation_question(
    explanation_id: UUID,
    body: FreeQuestionRequest | TypedQuestionRequest,
    request: Request,
    response: Response,
    authorization: HTTPAuthorizationCredentials | None = _bearer_dependency,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> QuestionResponse:
    if not idempotency_key:
        raise ApiProblem(
            status_code=422, code="VALIDATION_ERROR", detail="Idempotency-Key is required."
        )
    try:
        result = await ask_question(
            _gateway(request),
            service_token=_service_token(authorization),
            explanation_id=explanation_id,
            idempotency_key=idempotency_key,
            payload=body.model_dump(mode="json", exclude_unset=True),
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
    except QuestionRevisionSuperseded as exc:
        raise ApiProblem(
            status_code=409,
            code="REVISION_SUPERSEDED",
            detail="The explanation belongs to a superseded decision revision.",
        ) from exc
    except (IdempotencyMismatch, QuestionVersionConflict) as exc:
        raise ApiProblem(
            status_code=409,
            code=(
                "IDEMPOTENCY_CONFLICT"
                if isinstance(exc, IdempotencyMismatch)
                else "REVISION_CONFLICT"
            ),
            detail="The question conflicts with the active dialog version.",
        ) from exc
    except QuestionDialogExpired as exc:
        raise ApiProblem(
            status_code=410,
            code="DIALOG_EXPIRED",
            detail="The dialog has expired and cannot accept further messages.",
        ) from exc
    except QuestionSessionUnavailable as exc:
        raise ApiProblem(
            status_code=409,
            code="DIALOG_UNAVAILABLE",
            detail="The requested dialog is no longer active for this explanation.",
        ) from exc
    except QuestionQuotaExceeded as exc:
        raise ApiProblem(
            status_code=409,
            code="DIALOG_QUOTA_EXCEEDED",
            detail="The dialog has reached its configured message limit; start a new dialog.",
        ) from exc
    except ValueError as exc:
        raise ApiProblem(
            status_code=422,
            code="VALIDATION_ERROR",
            detail="The question request is invalid.",
        ) from exc
    except RuntimeError as exc:
        raise ApiProblem(
            status_code=503,
            code="DEPENDENCY_UNAVAILABLE",
            detail="A safe answer or active dialog is currently unavailable.",
            retry_after=5,
        ) from exc
    response.headers["API-Version"] = "1"
    response.status_code = 201 if result.created_dialog else 200
    return QuestionResponse(
        dialog_id=str(result.dialog_id),
        message_id=str(result.message_id),
        dialog_version=result.dialog_version,
        decision_id=str(result.decision_id),
        revision_id=str(result.revision_id),
        answer_status=result.answer_status,
        intent_source=result.intent_source,
        answer=result.answer,
        available_topics=list(result.available_topics),
    )
