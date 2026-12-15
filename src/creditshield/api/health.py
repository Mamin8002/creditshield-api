"""Process liveness and dependency-aware readiness routes."""

import logging

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse, Response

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
    metrics = request.app.state.metrics
    failed_dependency = "postgresql"
    try:
        await database.check()
        metrics.observe_dependency("postgresql", "success")
        failed_dependency = "access"
        schema_check = getattr(database, "check_schema", None)
        if schema_check is None:
            raise RuntimeError("schema compatibility probe is not configured")
        await schema_check()
        metrics.observe_dependency("access", "success")
        failed_dependency = "audit"
        audit_check = getattr(database, "check_audit", None)
        if audit_check is None:
            raise RuntimeError("mandatory audit health probe is not configured")
        await audit_check()
        metrics.observe_dependency("audit", "success")
        failed_dependency = "policy"
        policy_health = getattr(request.app.state, "disclosure_policy_health", None)
        if policy_health is None:
            raise RuntimeError("disclosure policy health probe is not configured")
        await policy_health.check()
        metrics.observe_dependency("policy", "success")
        quarantine = getattr(request.app.state, "recovery_quarantine", None)
        if quarantine is None or quarantine.quarantined:
            failed_dependency = "restore"
            metrics.observe_dependency("restore", "unavailable")
            raise RuntimeError("restore reconciliation is pending")
    except Exception as exc:
        metrics.observe_dependency(failed_dependency, "unavailable")
        logging.getLogger("creditshield.health").warning(
            "readiness_dependency_unavailable",
            extra={
                "event": "readiness_dependency_unavailable",
                "request_id": current_request_id.get(),
                "dependency": failed_dependency,
            },
        )
        raise ApiProblem(
            status_code=503,
            code="DEPENDENCY_UNAVAILABLE",
            detail="A required dependency is unavailable.",
            retry_after=5,
        ) from exc
    return HealthResponse(status="ready")


@router.get("/metrics", include_in_schema=False)
async def prometheus_metrics(request: Request) -> Response:
    """Expose only bounded operational labels; no request/customer identifiers."""

    return PlainTextResponse(
        request.app.state.metrics.render(), media_type="text/plain; version=0.0.4; charset=utf-8"
    )
