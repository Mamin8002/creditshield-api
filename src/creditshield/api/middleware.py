"""Request correlation and metadata-only access logging."""

import logging
import time
from contextvars import ContextVar, Token
from uuid import uuid4

from fastapi import FastAPI, Request
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from creditshield.application.ports import MetricsPort

current_request_id: ContextVar[str] = ContextVar("current_request_id", default="")


def register_request_middleware(
    app: FastAPI, *, service_name: str, environment: str, metrics: MetricsPort
) -> None:
    @app.middleware("http")
    async def correlate_request(request: Request, call_next: RequestResponseEndpoint) -> Response:
        # Ignore caller correlation values so borrower data cannot enter ordinary logs.
        request_id = uuid4().hex
        token: Token[str] = current_request_id.set(request_id)
        started = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            response.headers["X-Request-ID"] = request_id
            route_path = getattr(request.scope.get("route"), "path", "unmatched")
            route = {
                "/health/live": "health_live",
                "/health/ready": "health_ready",
                "/metrics": "metrics",
            }.get(route_path, "other")
            outcome = (
                "success" if status_code < 400 else "unavailable" if status_code >= 500 else "error"
            )
            if request.method in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
                metrics.observe_request(
                    request.method,
                    route,
                    outcome,
                    time.perf_counter() - started,
                )
            logging.getLogger("creditshield.http").info(
                "request_completed",
                extra={
                    "event": "request_completed",
                    "request_id": request_id,
                    "service_name": service_name,
                    "environment": environment,
                    "method": request.method,
                    "route": route,
                    "status_code": response.status_code,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 3),
                },
            )
            return response
        finally:
            current_request_id.reset(token)
