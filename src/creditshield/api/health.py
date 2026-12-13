"""Process liveness and dependency-aware readiness routes."""

import logging

from fastapi import APIRouter, Request

from creditshield.adapters.logging import log_event
from creditshield.api.errors import ApiProblem
from creditshield.api.middleware import current_request_id
from creditshield.api.schemas import HealthResponse

router = APIRouter(tags=["health"])


@router.get("/health/live", response_model=HealthResponse, operation_id="getLiveness")
async def liveness() -> HealthResponse:
    return HealthResponse(status="live")


@router.get("/health/ready", response_model=HealthResponse, operation_id="getReadiness")
async def readiness(request: Request) -> HealthResponse:
    database = request.app.state.database_health
    try:
        await database.check()
    except Exception as exc:
        log_event(
            logging.getLogger("creditshield.health"),
            "readiness_dependency_unavailable",
            request_id=current_request_id.get(),
            dependency="postgresql",
        )
        raise ApiProblem(
            status_code=503,
            code="DEPENDENCY_UNAVAILABLE",
            detail="A required dependency is unavailable.",
            retry_after=5,
        ) from exc
    return HealthResponse(status="ready")
